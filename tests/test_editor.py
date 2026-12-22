"""The editor may only make edits that plain code can prove are safe."""
import json
from pathlib import Path

import pytest

from orchestra import literature as lit
from orchestra import llm as llm_mod
from orchestra.editor import apply_edits, check_labels, check_numbers
from orchestra.llm import LLM, LLMError, costs_money, extract_json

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


def test_default_configs_use_no_paid_or_closed_models():
    root = Path(__file__).resolve().parent.parent
    for name in ("config.json", "config.local.json"):
        cfg = json.loads((root / name).read_text(encoding="utf-8"))
        specs = [s for chain in cfg["models"].values() for s in chain]
        assert specs and not any(costs_money(s) or s.startswith("gemini:") for s in specs)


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
