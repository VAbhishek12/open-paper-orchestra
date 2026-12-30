"""The editor may only make edits that plain code can prove are safe."""
import json
from pathlib import Path

import pytest

from orchestra import literature as lit
from orchestra import llm as llm_mod
from orchestra.editor import apply_edits, check_labels, check_numbers
from orchestra.llm import LLM, LLMError, _wait_for, costs_money, extract_json

SOURCE = "RouteLoRA reaches 75.6 and DoRA 74.3 with K=8."
DRAFT = {"abstract": "We reach 75.6 percent accuracy on average.",
         "sections": {"method": r"The router is counted in the budget \citep{hu2022}. We use $K=8$ experts.",
                      "experiments": r"The gap is 1.3 points, see Table~\ref{tab:main}. We also measured 99.1 somewhere."}}


def edit(find, replace, section="method"):
    return apply_edits(DRAFT, [{"section": section, "find": find, "replace": replace}], {"hu2022"}, SOURCE)


def test_good_edit_is_applied_and_the_input_is_not_changed():
    new, ok, bad = edit("The router is counted in the budget", "The router parameters are part of the budget")
    assert len(ok) == 1 and not bad
    assert new["sections"]["method"].startswith("The router parameters")
    assert DRAFT["sections"]["method"].startswith("The router is counted")


@pytest.mark.parametrize("find,replace,why", [
    ("We use $K=8$ experts.", "We use $K=8$ experts and gain 4.2 points.", "number"),
    ("The router is counted in the budget", r"The router is counted \citep{fake2030}", "citation"),
    ("this text is not in the paper", "x", "not found"),
    ("We use $K=8$ experts.", "We use {$K=8$ experts.", "braces"),
])
def test_unsafe_edits_are_refused(find, replace, why):
    new, ok, bad = edit(find, replace)
    assert not ok and why in bad[0]["why"]
    assert new["sections"] == DRAFT["sections"]


def test_number_check_separates_known_calculated_and_unknown():
    n = check_numbers(DRAFT, SOURCE)
    assert n["found"] == 1 and n["derived"] == 1  # 75.6 is given, 1.3 = 75.6 - 74.3
    assert n["unknown"] == {"99.1": ["experiments"]}


def test_label_check_finds_dangling_references():
    assert check_labels(DRAFT) == [r"\ref{tab:main} points to a label that does not exist"]


# ------------------------------------------------------------------ model client
@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr(llm_mod.time, "sleep", lambda s: None)
    llm_mod._resting.clear()
    yield
    llm_mod._resting.clear()


def test_cut_off_answer_is_asked_again_with_more_room(monkeypatch):
    llm, budgets = LLM(["groq:m"], keys={"GROQ_API_KEY": "x"}), []

    def post(spec, messages, temp, budget, json_mode, think=True):
        budgets.append((budget, think))
        return ("Half a sen", {"finish_reason": "length"}) if len(budgets) == 1 else ("All of it.", {"finish_reason": "stop"})
    monkeypatch.setattr(llm, "_post", post)
    assert llm.chat("hi", max_tokens=800) == "All of it."
    assert budgets == [(800, True), (4000, False)]  # more room, and no thinking the second time


def test_a_short_internet_outage_does_not_end_the_run(monkeypatch):
    """The connection drops for longer than all retries together. The same model must finish the job afterwards."""
    from orchestra import net
    llm, state = LLM(["groq:a", "groq:b"], keys={"GROQ_API_KEY": "x"}), {"checks": 0, "seen": []}

    def online():
        state["checks"] += 1
        return state["checks"] > 20

    def post(spec, *a, **k):
        state["seen"].append(spec)
        if state["checks"] <= 20:
            raise llm_mod.requests.ConnectionError("getaddrinfo failed")
        return "Done.", {"finish_reason": "stop"}
    monkeypatch.setattr(net, "online", online)
    monkeypatch.setattr(net, "_gave_up", 0.0)
    monkeypatch.setattr(llm, "_post", post)
    assert llm.chat("hi") == "Done."
    assert state["seen"] == ["groq:a", "groq:a"]


def test_no_internet_at_all_still_ends_with_a_clear_error(monkeypatch):
    from orchestra import net
    llm = LLM(["groq:a"], keys={"GROQ_API_KEY": "x"})
    monkeypatch.setattr(net, "online", lambda: False)
    monkeypatch.setattr(net, "_gave_up", 0.0)

    def post(*a, **k):
        raise llm_mod.requests.ConnectionError("getaddrinfo failed")
    monkeypatch.setattr(llm, "_post", post)
    with pytest.raises(llm_mod.LLMError):
        llm.chat("hi")


def test_an_overloaded_model_is_left_at_once(monkeypatch):
    llm, seen = LLM(["groq:slow", "groq:ok"], keys={"GROQ_API_KEY": "x"}), []

    def post(spec, *a, **k):
        seen.append(spec)
        if spec == "groq:slow":
            raise llm_mod.LLMError("retryable 504: ")
        return "Done.", {"finish_reason": "stop"}
    monkeypatch.setattr(llm, "_post", post)
    assert llm.chat("hi") == "Done." and seen == ["groq:slow", "groq:ok"]


def test_silent_models_are_left_out_at_the_start(monkeypatch):
    def post(self, spec, *a, **k):
        if spec == "groq:dead":
            raise llm_mod.LLMError("retryable 503: ")
        if spec == "groq:busy":
            raise llm_mod.LLMError("retryable 429: ")
        return "OK", {}
    monkeypatch.setattr(LLM, "_post", post)
    monkeypatch.setattr(llm_mod.net, "online", lambda *a, **k: True)
    llm = LLM(["groq:dead", "groq:busy", "groq:fine"], keys={"GROQ_API_KEY": "x"})
    assert llm_mod.rest_silent_models({"writer": llm}) == ["groq:dead"]
    assert "groq:dead" in llm_mod._resting and "groq:busy" not in llm_mod._resting


def test_a_model_that_must_think_is_asked_again_with_thinking(monkeypatch):
    from types import SimpleNamespace
    bodies = []

    def post(url, headers, body, timeout):
        bodies.append(dict(body))
        if "reasoning" in body:
            return SimpleNamespace(status_code=400, text="Reasoning is mandatory for this endpoint")
        answer = {"choices": [{"message": {"content": "OK"}, "finish_reason": "stop"}]}
        return SimpleNamespace(status_code=200, text="", json=lambda: answer)
    monkeypatch.setattr(llm_mod, "_post_json", post)
    llm = LLM(["openrouter:x/y:free"], keys={"OPENROUTER_API_KEY": "x"})
    assert llm.chat("hi", think=False) == "OK" and len(bodies) == 2
    assert llm.chat("hi", think=False) == "OK" and len(bodies) == 3  # remembered


def test_retired_model_is_not_tried_again(monkeypatch):
    llm, seen = LLM(["groq:gone", "groq:ok"], keys={"GROQ_API_KEY": "x"}), []

    def post(spec, *a):
        seen.append(spec)
        if spec == "groq:gone":
            raise LLMError("fatal 410: retired")
        return "hello", {}
    monkeypatch.setattr(llm, "_post", post)
    llm.chat("a")
    llm.chat("b")
    assert seen == ["groq:gone", "groq:ok", "groq:ok"] and llm.last_spec == "groq:ok"


def test_paid_models_are_refused(monkeypatch):
    monkeypatch.delenv("ALLOW_PAID_MODELS", raising=False)
    assert costs_money("openrouter:some/model") and not costs_money("openrouter:some/model:free")
    with pytest.raises(LLMError, match="paid model"):
        LLM(["openrouter:some/model"], keys={"OPENROUTER_API_KEY": "x"}).chat("hi")


def test_default_models_are_free_open_and_work_on_a_host():
    """No paid model, no closed model, and nothing that needs a program on the user's own computer."""
    cfg = json.loads((Path(__file__).resolve().parent.parent / "config.json").read_text(encoding="utf-8"))
    specs = [s for chain in cfg["models"].values() for s in chain] + cfg["rag"]["embeddings"]
    assert specs and not any(costs_money(s) or s.startswith(("gemini:", "ollama:", "lmstudio:")) for s in specs)


# -------------------------------------------------------------------- literature
def test_merge_joins_copies_of_one_paper():
    a = {"title": "LoRA: Low-Rank Adaptation", "doi": "10.1/x", "arxiv": None, "abstract": "", "citations": 5}
    b = {"title": "LoRA: Low-rank adaptation", "doi": None, "arxiv": "2106.09685", "abstract": "text", "citations": 90}
    out = lit.merge([a, b, {"title": "Other", "doi": None, "arxiv": None, "abstract": "", "citations": 0}])
    assert len(out) == 2
    assert out[0]["doi"] == "10.1/x" and out[0]["arxiv"] == "2106.09685" and out[0]["citations"] == 90


@pytest.mark.parametrize("raw,want", [
    (r'{"a": "loss \\sum_i f_i"}', r"loss \sum_i f_i"),      # correct JSON stays as it is
    (r'{"a": "loss \sum_i f_i"}', r"loss \sum_i f_i"),        # one backslash: not valid JSON
    (r'{"a": "\textbf{x} and \frac{1}{2}"}', r"\textbf{x} and \frac{1}{2}"),  # valid JSON, but wrong text
])
def test_json_with_latex_inside(raw, want):
    assert extract_json(raw) == {"a": want}


def test_wait_as_long_as_the_server_asks():
    assert _wait_for("Rate limit reached. Please try again in 21.5s.", 4) == 22.5
    assert _wait_for("busy", 4) == 4
    assert _wait_for("try again in 12m3s", 4) == 4  # far too long: keep the short wait, then use the next model
