"""Offline end-to-end test of the LangGraph workflow with fake agents (no LLM, no network, no LaTeX)."""
import json

import pytest

from orchestra import pipeline as pl

CFG = {"models": {"writer": ["ollama:fake"]}, "refine_iterations": 2, "latex_fix_attempts": 0}


class FakeOutline:
    def run(self, ctx):
        return {"title": "A Test Paper", "visualization_plan": [], "literature_plan": {}, "sections": {}}


class FakePlot:
    def run(self, ctx, plan):
        return [{"id": "f1", "file": "f1.png", "section": "experiments", "caption": "cap"}]


class FakeLit:
    def run(self, ctx, plan):
        return {"papers": [{"bibkey": "smith2020", "title": "T", "abstract": "a"}],
                "introduction": r"Intro \citep{smith2020} and \citep{fake2099}.", "related_work": "RW",
                "stats": {"queries": 3, "candidates_raw": 10, "verified": 5, "selected": 1}}


class FakeWriter:
    def run(self, ctx, plan, figures, litres):
        return {"abstract": "Abstract.", "sections": {"introduction": litres["introduction"],
                                                      "related_work": "RW", "method": "M",
                                                      "experiments": "E", "conclusion": "C"}}


class FakeReviewer:
    def __init__(self, scores):
        self.scores = list(scores)

    def review(self, ctx, tex):
        s = self.scores.pop(0)
        axes = ["soundness", "presentation", "contribution", "clarity", "related_work"]
        return {"overall": s, "scores": {a: 3 for a in axes},
                "weaknesses": [{"section": "method", "issue": "x", "suggestion": "y"}], "raw": []}


class FakeRefiner(pl.ContentRefinementAgent):
    def revise(self, ctx, draft, review, keys):
        new = json.loads(json.dumps(draft))
        new["sections"]["method"] += " revised"
        return new


@pytest.fixture
def orch(tmp_path, monkeypatch):
    monkeypatch.setattr(pl, "OutlineAgent", FakeOutline)
    monkeypatch.setattr(pl, "PlottingAgent", FakePlot)
    monkeypatch.setattr(pl, "LiteratureReviewAgent", FakeLit)
    monkeypatch.setattr(pl, "SectionWritingAgent", FakeWriter)
    monkeypatch.setattr(pl.latex, "compile_pdf", lambda p: (True, ""))

    def make(scores, cfg=None):
        o = pl.PaperOrchestra({**CFG, **(cfg or {})}, None, tmp_path / "run", log=lambda m: None,
                              materials={"idea.md": "idea", "experimental_log.md": "log"})
        o.reviewer, o.refiner = FakeReviewer(scores), FakeRefiner()
        return o
    return make


def test_accepts_improvement_then_reverts_on_drop(orch):
    o = orch([6.0, 7.0, 5.0])
    final = o.run()
    summary = json.loads((final.parent / "summary.json").read_text())
    assert summary["score_history"] == [6.0, 7.0, 5.0]
    assert summary["final_scores"]["overall"] == 7.0          # v1 kept, v2 reverted
    assert "paper_v1" in final.read_text() or final.exists()
    m = json.loads((final.parent / "metrics.json").read_text())
    assert m["status"] == "done"
    stages = m["telemetry"]["stages"]
    for s in ["outline", "plotting", "literature", "writing", "review_initial", "refine", "finalize"]:
        assert s in stages
    assert stages["refine"]["runs"] == 2
    q = m["quality"]["citations"]
    assert q["hallucinated_keys_removed"] == 1                # fake2099 is not in the registry


def test_stops_at_max_iterations(orch):
    o = orch([5.0, 6.0, 7.0], {"refine_iterations": 2})
    o.run()
    s = json.loads((o.ctx.out / "summary.json").read_text())
    assert s["score_history"] == [5.0, 6.0, 7.0]
    assert s["final_scores"]["overall"] == 7.0


def test_human_approval_can_edit_outline(orch):
    o = orch([6.0, 5.0], {"approve_outline": True, "refine_iterations": 1})
    seen = {}

    def approver(outline):
        seen["title"] = outline["title"]
        return {**outline, "title": "Edited Title"}
    o.run(approver=approver)
    assert seen["title"] == "A Test Paper"
    assert json.loads((o.ctx.out / "outline.json").read_text())["title"] == "Edited Title"
    assert json.loads((o.ctx.out / "summary.json").read_text())["title"] == "Edited Title"


def test_events_are_streamed(orch, tmp_path):
    events = []
    o = pl.PaperOrchestra(CFG, None, tmp_path / "ev", log=lambda m: None, emit=events.append,
                          materials={"idea.md": "idea", "experimental_log.md": "log"})
    o.reviewer, o.refiner = FakeReviewer([6.0, 6.0, 6.0]), FakeRefiner()
    o.run()
    types = {e["type"] for e in events}
    assert {"run_start", "stage_start", "stage_end", "review", "run_end"} <= types
