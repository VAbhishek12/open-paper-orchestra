"""Checks around figures, numbers, formats and the paper indexes. Nothing here uses the network."""
import os
import re

import pytest

from orchestra import drawio, facts, formats
from orchestra import literature as lit
from orchestra.latex import assemble, compile_pdf, find_engine

LOG = """RouteLoRA average 75.6, DoRA 74.3, LoRA 71.6. Without the loss, two experts together get 81% of the tokens."""


# ------------------------------------------------------------ made-up numbers
def test_a_chart_may_only_show_values_from_the_log():
    assert facts.invented_values({"series": {"avg": [75.6, 74.3, 71.6]}}, LOG) == []
    bad = facts.invented_values({"series": {"share": [41, 40]}}, LOG)  # the log only says 81 for both together
    assert bad == ["41 (share)", "40 (share)"]


# ------------------------------------------------------------------- diagrams
def nodes(n):
    return [{"id": f"n{i}", "label": f"Step {i}"} for i in range(n)]


def test_a_simple_diagram_passes_and_a_crowded_one_is_sent_back():
    ok = {"nodes": nodes(4), "edges": [["n0", "n1"], ["n1", "n2"], ["n2", "n3"]]}
    assert drawio.problems(ok) == []
    crowded = {"nodes": nodes(13), "edges": [[f"n{i}", f"n{i + 1}"] for i in range(12)]}
    assert any("too many" in p for p in drawio.problems(crowded))
    long = {"nodes": [*nodes(2), {"id": "x", "label": "A label that explains far too much in one box"}],
            "edges": [["n0", "n1"], ["n1", "x"]]}
    assert any("too long" in p for p in drawio.problems(long))


def test_the_drawing_is_real_drawio_xml():
    import xml.etree.ElementTree as ET
    xml = drawio.to_xml({"nodes": [{"id": "a", "label": "A < B & C"}, {"id": "b", "label": "Out"}], "edges": [["a", "b"]]})
    root = ET.fromstring(xml)
    assert root.tag == "mxfile" and any("A" in (c.get("value") or "") for c in root.iter("mxCell"))


# -------------------------------------------------------------- paper indexes
class Answer:
    def __init__(self, code, body=None, text=""):
        self.status_code, self.ok, self.text, self._body = code, code == 200, text, body

    def json(self):
        return self._body


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(lit.time, "sleep", lambda s: None)
    lit._closed.clear()
    yield
    lit._closed.clear()


def test_an_index_that_is_used_up_for_today_is_not_asked_again(monkeypatch):
    calls = []
    monkeypatch.setattr(lit.requests, "get", lambda url, **k: calls.append(url) or Answer(429, text="Insufficient budget"))
    assert lit.openalex_search("a") == [] and lit.openalex_search("b") == []
    assert len(calls) == 1


def test_crossref_records_are_read(monkeypatch):
    item = {"DOI": "10.1109/x.1", "type": "proceedings-article", "title": ["Routing &amp; LoRA"], "container-title": ["CVPR"],
            "author": [{"given": "Ada", "family": "Lovelace"}], "issued": {"date-parts": [[2026, 6]]},
            "abstract": "<jats:p>We route tokens.</jats:p>", "is-referenced-by-count": 3}
    monkeypatch.setattr(lit.requests, "get", lambda url, **k: Answer(200, {"message": {"items": [item, {"type": "component"}]}}))
    p, = lit.crossref_search("routing")
    assert (p["title"], p["date"], p["authors"]) == ("Routing & LoRA", "2026-06-01", ["Ada Lovelace"])
    assert p["abstract"] == "We route tokens."


def test_verified_paper_gets_its_summary_from_another_index(monkeypatch):
    base = {"authors": ["A B"], "year": 2024, "doi": None, "arxiv": None, "citations": 0}
    monkeypatch.setattr(lit, "s2_search", lambda q, n: [])
    monkeypatch.setattr(lit, "openalex_search", lambda q, n: [{**base, "title": "Good Paper on Routing", "doi": "10.1/x"}])
    full = {**base, "title": "Good paper on routing", "abstract": "w " * 60}
    monkeypatch.setattr(lit, "arxiv_search", lambda q, n, field="all": [full])
    monkeypatch.setattr(lit, "crossref_search", lambda q, n: [])
    p = lit.verify_title("Good Paper on Routing")
    assert p["doi"] == "10.1/x" and len(p["abstract"]) > 50


# -------------------------------------------------------------------- formats
def test_every_format_is_complete():
    for f in formats.FORMATS.values():
        for mark in ("<<TITLE>>", "<<ABSTRACT>>", "<<BODY>>"):
            assert mark in f.template, f.id
    with pytest.raises(ValueError):
        formats.get("no-such-venue")


@pytest.mark.skipif(not find_engine(), reason="no LaTeX on this machine")
@pytest.mark.parametrize("fid", list(formats.FORMATS) if os.environ.get("ALL_FORMATS") else ["cvpr", "ieee"])
def test_a_paper_builds_in_the_format(fid, tmp_path):
    fmt = formats.get(fid)
    formats.copy_files(fmt, tmp_path)
    tex = assemble(fmt.template, "A Test", "Short.", {"introduction": "\\section{Introduction}\nHello \\cite{a2020b}."})
    (tmp_path / "main.tex").write_text(tex, encoding="utf-8")
    (tmp_path / "references.bib").write_text("@article{a2020b, title={B}, author={A, C}, journal={D}, year={2020}}")
    ok, err = compile_pdf(tmp_path / "main.tex")
    assert ok, err


def test_charts_with_mixed_units_or_almost_no_data_are_refused():
    mixed = {"categories": ["Training throughput (x)", "Latency overhead (%)"],
             "series": {"Ours": [0.91, 6.0]}, "ylabel": "Value"}
    assert len(facts.weak_chart(mixed)) == 3
    good = {"categories": ["BoolQ", "PIQA"], "series": {"LoRA": [69.8, 80.0], "Ours": [72.9, 83.8]}, "ylabel": "Accuracy (%)"}
    assert facts.weak_chart(good) == []
    models = {"categories": ["LoRA", "Ours (top-2)", "Ours (top-1)"],
              "series": {"Avg": [71.6, 75.6, 74.8]}, "ylabel": "Accuracy (%)"}
    assert facts.weak_chart(models) == []


def test_a_section_that_is_far_too_short_is_asked_for_again():
    from types import SimpleNamespace

    from orchestra.agents import SectionWritingAgent
    answers = ["word " * 100, "word " * 850]
    ctx = SimpleNamespace(llms={"writer": SimpleNamespace(chat=lambda *a, **k: answers.pop(0))}, cfg={}, log=lambda m: None,
                          fmt=formats.get("iclr"))
    assert len(SectionWritingAgent._write(ctx, "method", "p").split()) == 850 and not answers


def test_finished_sections_are_kept_when_a_run_stops(tmp_path):
    import json
    from types import SimpleNamespace

    import pytest

    from orchestra.agents import Ctx, SectionWritingAgent
    from orchestra.llm import LLMError
    asked = []

    def chat(prompt, **_):
        asked.append(next((s for s in ("METHOD", "EXPERIMENTS", "CONCLUSION") if f"Write the {s} section" in prompt), "ABSTRACT"))
        if asked == ["METHOD", "EXPERIMENTS"]:
            raise LLMError("the computer was closed")
        return "word " * 1200

    def run(resume):
        ctx = Ctx(idea="i", exp_log="l", template="", guidelines="", out=tmp_path, cfg={}, log=lambda m: None,
                  llms={"writer": SimpleNamespace(chat=chat)})
        ctx.state["resume"] = resume
        return SectionWritingAgent().run(ctx, {"title": "T"}, [], {"papers": [], "introduction": "a", "related_work": "b"})
    with pytest.raises(LLMError):
        run(False)
    assert list(json.loads((tmp_path / "sections.json").read_text())) == ["method"]
    assert run(True)["sections"]["method"].startswith("word")
    assert asked == ["METHOD", "EXPERIMENTS", "EXPERIMENTS", "CONCLUSION", "ABSTRACT"]


def test_times_font_has_its_encoding():
    """Without T1 the free LaTeX engine drops bold and small capitals without any warning."""
    for f in formats.FORMATS.values():
        style = "".join(p.read_text(encoding="utf-8", errors="ignore") for p in f.folder.glob("*.sty"))
        tex = (f.folder / "template.tex").read_text(encoding="utf-8")
        if re.search(r"\\(?:usepackage|RequirePackage)(?:\[.*\])?\{[^}]*\btimes\b", tex + style):
            assert "[T1]{fontenc}" in tex, f.folder.name


def test_a_caption_may_only_give_gaps_that_are_in_its_chart():
    """A real caption gave the lead from another model's table: 4 points, while its own chart shows 78.9 and 76.2."""
    chart = {"categories": ["LoRA", "DoRA", "RouteLoRA"], "series": {"Average accuracy": [76.2, 77.5, 78.9]}}
    cap = r"Accuracy on Mistral-7B. RouteLoRA is best at 78.9\%, ahead of LoRA by 4 percentage points and DoRA by 1.4 points."
    assert facts.wrong_caption_gaps(cap, chart) == ["4 percentage points"]
    assert facts.without_wrong_gaps(cap, chart) == "Accuracy on Mistral-7B."
    assert not facts.wrong_caption_gaps(r"It leads by 2.7 and 1.4 percentage points, about 3 points over LoRA.", chart)
    many = {"categories": ["A", "B"], "series": {"Ours": [80, 90], "LoRA": [79, 86]}}
    assert not facts.wrong_caption_gaps("Ours leads by 2.5 points on average and by 4 points on B.", many)
    assert facts.wrong_caption_gaps("Ours leads by 3 points on A.", {**many, "categories": ["A", "B"]}) == []  # 2.5 rounds to 3


def test_a_wrong_caption_is_written_again_and_then_cut():
    from types import SimpleNamespace

    from orchestra.agents import PlottingAgent
    said, logs = [], []

    def chat(prompt, **_):
        said.append(prompt)
        return "Accuracy on Mistral. It leads LoRA by 4 points."
    ctx = SimpleNamespace(llms={"writer": SimpleNamespace(chat=chat)}, state={}, log=logs.append)
    data = {"categories": ["LoRA", "Ours"], "series": {"Acc": [76.2, 78.9]}, "highlight": "Ours"}
    assert PlottingAgent()._caption(ctx, {"id": "x", "description": "Accuracy"}, data) == "Accuracy on Mistral."
    assert len(said) == 2 and "Ours over LoRA, Acc: +2.7" in said[0] and "4 points" in logs[0]


def test_results_written_in_a_sentence_have_gaps_too():
    """The second model's results stood in one line, not in a table. The check then called the right gap (+1.4) wrong."""
    log = "## Main\n| Method | Avg |\n|---|---|\n| LoRA | 71.6 |\n| DoRA | 74.3 |\n| Ours | 75.6 |\n" \
        "## Mistral-7B average accuracy\n- LoRA 76.2, DoRA 77.5, Ours 78.9.\n- Without the loss: 73.9 (2 of 8 get 81%).\n"
    g = facts.gains(log, "")
    assert g["DoRA"] == {"Avg": 1.3, "Mistral-7B average accuracy": 1.4}
    assert facts.wrong_gains(r"On Mistral-7B it is +1.4 over DoRA.", g) == []
    right = (r"Ours averages 78.9\%, versus 77.5\% for DoRA and 76.2\% for LoRA, a gain of 1.4 points over DoRA and "
             "2.7 points over LoRA.")
    assert facts.wrong_gains(right, g) == []
    wrong = facts.wrong_gains(right.replace("1.4", "1.3"), g)
    assert len(wrong) == 1 and "DoRA has 77.5" in wrong[0]
    assert "Mistral-7B average accuracy +1.4" in facts.gains_block(log, "")
    chart = {"categories": ["LoRA", "DoRA", "Ours"], "series": {"Acc": [76.2, 77.5, 78.9]}, "highlight": "Ours"}
    assert facts.wrong_caption_gaps("It beats LoRA by +2.7 and DoRA by +1.3.", chart) == ["by +1.3"]
    assert facts.wrong_caption_gaps("It beats DoRA by 1.4 points and is faster by 2.0x.", chart) == []
    two = {"DoRA": {"BoolQ": 1.1, "GSM8K": 3.4, "Avg": 1.3}}
    assert facts.wrong_gains("Best on BoolQ and GSM8K, with an average lead of 1.3 points over DoRA.", two) == []
    assert facts.wrong_gains("Best on BoolQ, and on GSM8K it is 1.3 points over DoRA.", two)
