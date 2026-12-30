"""PaperOrchestra: runs the five agents as a LangGraph workflow.

Outline -> (Plotting || Literature) -> Section Writing -> Content Refinement loop.
Every step is cached to the output folder (so `resume=True` skips finished work),
timed and token-counted by `Tracker`, and streamed as events to an optional callback.
"""
from __future__ import annotations

import json
import re
import shutil
import threading
import time
import uuid
from pathlib import Path
from typing import Callable

from langgraph.types import Command

from . import formats, guard, latex
from .agents import (
    LATEX_RULES,
    ContentRefinementAgent,
    Ctx,
    LiteratureReviewAgent,
    OutlineAgent,
    PlottingAgent,
    Reviewer,
    SectionWritingAgent,
    load_index,
    shorten,
)
from .editor import Editor, correct_tables, save_report
from .graph import build_graph
from .llm import LLM, rest_silent_models, strip_fences
from .metrics import Tracker, quality_metrics

ROLES = ["outline", "literature", "plot", "vision", "writer", "editor", "reviewer", "refiner"]


def build_llms(cfg: dict, log, tracker: Tracker | None = None, keys: dict | None = None) -> dict[str, LLM]:
    models = cfg["models"]
    llms = {}
    for role in ROLES:
        chain = models.get(role)
        if not chain:
            continue  # e.g. no vision model -> skip figure critique
        llms[role] = LLM(chain, temperature=cfg.get("temperature", 0.7),
                         max_tokens=cfg.get("max_tokens", 4096), log=log,
                         role=role, tracker=tracker, keys=keys,
                         think=role not in cfg.get("answer_directly", []))
    for must in ["outline", "literature", "plot", "reviewer", "refiner", "editor"]:
        if must not in llms:
            llms[must] = llms["writer"]
    return llms


class PaperOrchestra:
    def __init__(self, cfg: dict, inputs: Path | None, out: Path, log=print,
                 emit: Callable[[dict], None] | None = None, keys: dict | None = None,
                 materials: dict | None = None):
        """`inputs` is a folder; alternatively pass `materials` with idea/experimental_log/guidelines
        text (used by the web app)."""
        self.cfg, self.log = cfg, log
        out.mkdir(parents=True, exist_ok=True)
        self.tracker = Tracker(emit=emit)
        self._local = threading.local()  # plotting and literature run in parallel threads
        inputs = Path(inputs) if inputs else None
        materials = materials or {}

        def rd(n):
            if materials.get(n):
                return materials[n]
            return (inputs / n).read_text(encoding="utf-8") if inputs and (inputs / n).exists() else ""
        tpl_dir = inputs / "template" if inputs else None
        fmt = None
        template = rd("template.tex") or ((tpl_dir / "template.tex").read_text(encoding="utf-8")
                                          if tpl_dir and (tpl_dir / "template.tex").exists() else "")
        if not template:
            fmt = formats.get(cfg.get("format"))
            template = fmt.template
            formats.copy_files(fmt, out)
        for d in (inputs, tpl_dir):  # style files shipped with the template
            if d and d.exists():
                for f in d.iterdir():
                    if f.suffix in (".sty", ".cls", ".bst"):
                        shutil.copy(f, out / f.name)
        figs = inputs / "figures" if inputs else None

        def logger(msg):
            log(msg)
            self.tracker.event("log", message=msg, stage=self.current_stage)

        self.ctx = Ctx(idea=rd("idea.md"), exp_log=rd("experimental_log.md"), template=template,
                       guidelines=rd("guidelines.md") or "None given.", fmt=fmt,
                       references=rd("references.bib") or rd("references.txt"),
                       out=out, cfg=cfg, llms=build_llms(cfg, logger, self.tracker, keys),
                       user_figs=figs if figs and figs.exists() and any(figs.glob("*.png")) else None,
                       log=logger)
        if not self.ctx.idea.strip() or not self.ctx.exp_log.strip():
            raise ValueError("inputs need idea.md and experimental_log.md")
        (out / "inputs").mkdir(exist_ok=True)  # kept with the run, so every number can be traced back later
        for name, text in (("idea.md", self.ctx.idea), ("experimental_log.md", self.ctx.exp_log)):
            (out / "inputs" / name).write_text(text, encoding="utf-8")
        self.resume = False
        self.reviewer, self.refiner, self.editor = Reviewer(), ContentRefinementAgent(), Editor()

    @property
    def current_stage(self) -> str:
        return getattr(self._local, "stage", "")

    @current_stage.setter
    def current_stage(self, value: str) -> None:
        self._local.stage = value

    # ------------------------------------------------------------- helpers
    def _cached(self, name, fn):
        p = self.ctx.out / name
        if self.resume and p.exists():
            self.ctx.log(f"   (resume) loaded {name}")
            return json.loads(p.read_text(encoding="utf-8"))
        res = fn()
        self.ctx.save_json(name, res)
        return res

    def _render(self, draft: dict, plan: dict, papers: list, figures: list, name: str):
        keys = {p["bibkey"] for p in papers}
        figs = {f["file"] for f in figures}
        fmt = self.ctx.fmt

        def ready(text):
            text = latex.sanitize(text, keys, figs)
            if self.ctx.guard:
                text = guard.drop_links(text, "\n".join((self.ctx.idea, self.ctx.exp_log, self.ctx.guidelines)))
                if guard.leaks(text):
                    raise RuntimeError("the text of the paper holds one of this server's keys, so it is not saved")
            if fmt is None:
                return text
            return formats.fit_floats(text if fmt.natbib else formats.plain_cites(text, papers), fmt,
                                      self.ctx.out / "figures")
        secs = {k: ready(v) for k, v in draft["sections"].items()}
        abstract = ready(draft["abstract"])
        tex = latex.assemble(self.ctx.template, plan.get("title", "Untitled"), abstract, secs)
        path = self.ctx.out / f"{name}.tex"
        path.write_text(tex, encoding="utf-8")
        return path, tex

    def _compile_with_fixes(self, draft, plan, papers, figures, name) -> tuple[Path, bool]:
        """Compile; on failure ask the writer to fix the offending section."""
        attempts = self.cfg.get("latex_fix_attempts", 3)
        for attempt in range(attempts + 1):
            self.tracker.incr("table_values_corrected", len(correct_tables(self.ctx, draft)))
            path, tex = self._render(draft, plan, papers, figures, name)
            ok, err = latex.compile_pdf(path)
            self.tracker.incr("latex_compiles")
            if ok:
                return path, True
            self.tracker.incr("latex_failures")
            if err.startswith("No LaTeX engine"):
                self.ctx.log("   [latex] no LaTeX engine installed; keeping the .tex only")
                return path, False
            if attempt == attempts:
                break
            sec = self._locate(err, tex, draft)
            self.tracker.incr("latex_llm_fixes")
            self.ctx.log(f"   [latex] compile error in '{sec}', asking model to fix (attempt {attempt + 1})")
            cur = draft["abstract"] if sec == "abstract" else draft["sections"][sec]
            fixed = strip_fences(self.ctx.llms["writer"].chat(
                f"This LaTeX fragment fails to compile.\n## ERROR\n{err}\n## FRAGMENT\n{cur}\n\n"
                f"Return the full corrected fragment, changing only what is needed. {LATEX_RULES}",
                temperature=0.1, max_tokens=self.cfg.get("section_max_tokens", 4096)))
            if sec == "abstract":
                draft["abstract"] = fixed
            else:
                draft["sections"][sec] = fixed
        self.ctx.log("   [latex] could not produce a PDF; the .tex is still saved")
        return path, False

    def _build(self, draft, plan, papers, figures, name) -> tuple[Path, bool]:
        """Compile, then make the paper fit the page limit of the chosen format."""
        path, ok = self._compile_with_fixes(draft, plan, papers, figures, name)
        fmt = self.ctx.fmt
        if not ok or fmt is None or not fmt.pages:
            return path, ok
        for attempt in range(self.cfg.get("page_fit_rounds", 2) + 1):
            used = formats.main_pages(path.with_suffix(".pdf"), fmt)
            self.tracker.event("pages", version=name, used=used, limit=fmt.pages)
            if used is None or used <= fmt.pages:
                self.ctx.log(f"   [pages] {used} of {fmt.pages} allowed ({fmt.name})")
                break
            if attempt == self.cfg.get("page_fit_rounds", 2):
                self.ctx.log(f"   [pages] still {used} pages, {fmt.name} allows {fmt.pages}. Please shorten it in the editor")
                break
            self.ctx.log(f"   [pages] {used} pages, {fmt.name} allows {fmt.pages}: shortening")
            before = {"abstract": draft["abstract"], "sections": dict(draft["sections"])}
            shorten(self.ctx, draft, round((used - fmt.pages + 0.12) * fmt.words_per_page))
            path, ok = self._compile_with_fixes(draft, plan, papers, figures, name)
            if not ok:
                draft.update(before)
                return self._compile_with_fixes(draft, plan, papers, figures, name)
        return path, ok

    @staticmethod
    def _locate(err: str, tex: str, draft: dict) -> str:
        m = re.search(r"l\.(\d+)", err)
        if m:
            lines = tex.splitlines()
            n = int(m.group(1)) - 1
            for i in range(min(n, len(lines) - 1), -1, -1):  # nearest heading above the error
                if lines[i].startswith(r"\begin{abstract}"):
                    return "abstract"
                h = re.match(r"\\section\*?\{([^}]*)\}", lines[i])
                if h:
                    title = h.group(1).lower()
                    for key, t in latex.SECTION_TITLES.items():
                        if t.lower() in title or title in t.lower():
                            return key
                    for key, v in draft["sections"].items():
                        if lines[min(n, len(lines) - 1)].strip()[:40] in v:
                            return key
        return "experiments"

    def _review(self, tex_path: Path, version: str) -> dict:
        rdir = self.ctx.out / "reviews"
        rdir.mkdir(exist_ok=True)
        cached = rdir / f"review_{version}.json"
        if self.resume and cached.exists():
            return json.loads(cached.read_text(encoding="utf-8"))
        review = self.reviewer.review(self.ctx, tex_path.read_text(encoding="utf-8"))
        cached.write_text(json.dumps(review, indent=2), encoding="utf-8")
        self.tracker.event("review", version=version, overall=review["overall"], scores=review["scores"])
        return review

    def _edit(self, draft: dict, papers: list, version: str) -> dict:
        """Check the draft as one document before anyone reviews it."""
        if not self.cfg.get("editor_pass", True):
            return draft
        draft = self.editor.run(self.ctx, draft, papers)
        rep = self.ctx.state.get("edit_report") or {}
        self.tracker.incr("edits_applied", len(rep.get("applied", [])))
        self.tracker.incr("edits_refused", len(rep.get("rejected", [])))
        self.tracker.event("edits", version=version, applied=len(rep.get("applied", [])),
                           refused=len(rep.get("rejected", [])))
        save_report(self.ctx, version)
        return draft

    # ------------------------------------------------------- graph steps
    def step_outline(self, state):
        self.ctx.log("[1/5] Outline Agent")
        plan = self._cached("outline.json", lambda: OutlineAgent().run(self.ctx))
        self.ctx.state["method_name"] = str(plan.get("method_name") or "")
        self.ctx.log(f"   title: {plan.get('title')}")
        self.tracker.event("outline", title=plan.get("title"),
                           figures=len(plan.get("visualization_plan", [])))
        return {"plan": plan}

    def step_plotting(self, state):
        self.ctx.log("[2/5] Plotting Agent (parallel with Literature)")
        figures = self._cached("figures.json", lambda: PlottingAgent().run(self.ctx, state["plan"]))
        self.tracker.event("figures", files=[f["file"] for f in figures])
        return {"figures": figures}

    def step_literature(self, state):
        self.ctx.log("[3/5] Literature Review Agent (parallel with Plotting)")
        litres = self._cached("literature.json", lambda: LiteratureReviewAgent().run(self.ctx, state["plan"]))
        if "rag" not in self.ctx.state:
            load_index(self.ctx)
        self.tracker.event("citations", count=len(litres["papers"]), stats=litres.get("stats", {}))
        return {"litres": litres}

    def step_writing(self, state):
        self.ctx.log("[4/5] Section Writing Agent")
        plan, figures, litres = state["plan"], state["figures"], state["litres"]
        self.ctx.state.setdefault("brief", litres.get("brief") or {})
        draft = self._cached("draft_v0.json", lambda: self._edit(
            SectionWritingAgent().run(self.ctx, plan, figures, litres), litres["papers"], "v0"))
        path, ok = self._build(draft, plan, litres["papers"], figures, "paper_v0")
        self.ctx.save_json("draft_v0.json", draft)
        self.tracker.event("compiled", version="v0", ok=ok)
        return {"best": draft, "best_tex": str(path), "iteration": 0}

    def step_review_initial(self, state):
        self.ctx.log("[5/5] Content Refinement Agent (simulated peer review)")
        review = self._review(Path(state["best_tex"]), "v0")
        self.ctx.log(f"   v0 overall={review['overall']} scores={review['scores']}")
        return {"best_review": review, "history": [review["overall"]]}

    def step_refine(self, state):
        it = state.get("iteration", 0) + 1
        litres = state["litres"]
        keys = [p["bibkey"] for p in litres["papers"]]
        cand = self._cached(f"draft_v{it}.json",
                            lambda: self._edit(
                                self.refiner.revise(self.ctx, state["best"], state["best_review"], keys),
                                litres["papers"], f"v{it}"))
        cpath, ok = self._build(cand, state["plan"], litres["papers"], state["figures"], f"paper_v{it}")
        self.ctx.save_json(f"draft_v{it}.json", cand)
        self.tracker.event("compiled", version=f"v{it}", ok=ok)
        if not ok:
            self.ctx.log(f"   v{it} does not compile; reverting and halting")
            return {"iteration": it, "stop_reason": f"v{it} did not compile"}
        return {"iteration": it, "candidate": cand, "candidate_tex": str(cpath)}

    def step_review_candidate(self, state):
        it = state["iteration"]
        new = self._review(Path(state["candidate_tex"]), f"v{it}")
        old = state["best_review"]
        if new.get("models") != old.get("models"):
            # A backup model answered this time. Scores from two different reviewers cannot be compared, so the
            # earlier version is scored again by the same model.
            self.ctx.log("   the reviewer model changed; scoring the earlier version again with the same model")
            again = self.reviewer.review(self.ctx, Path(state["best_tex"]).read_text(encoding="utf-8"))
            if again.get("models") == new.get("models"):
                old = again
        self.ctx.log(f"   v{it} overall={new['overall']} (prev {old['overall']})")
        keep = self.refiner.accept(old, new)
        if not keep and new["overall"] == old["overall"]:
            keep = self.refiner.wins_side_by_side(self.ctx, *(Path(state[k]).read_text(encoding="utf-8")
                                                             for k in ("best_tex", "candidate_tex")))
            self.ctx.log(f"   same total score; read side by side, the {'new' if keep else 'earlier'} version is kept")
        if keep:
            self.ctx.log(f"   accepted v{it}")
            self.tracker.event("decision", version=f"v{it}", accepted=True)
            return {"best": state["candidate"], "best_review": new, "best_tex": state["candidate_tex"],
                    "history": [new["overall"]]}
        self.ctx.log(f"   rejected v{it}; reverting to previous version and halting")
        self.tracker.event("decision", version=f"v{it}", accepted=False)
        return {"history": [new["overall"]], "stop_reason": f"v{it} scored lower; reverted"}

    def step_finalize(self, state):
        out = self.ctx.out
        final_tex = out / "paper_final.tex"
        shutil.copy(state["best_tex"], final_tex)
        self.ctx.save_json("draft_final.json", state["best"])
        ok, _ = latex.compile_pdf(final_tex)
        index = self.ctx.state.get("rag")
        if index is not None:
            self.ctx.save_json("rag_queries.json", {"mode": index.mode, "queries": index.queries})
        self._summary = {"title": state["plan"].get("title"), "final": final_tex.name, "pdf": ok,
                         "score_history": state.get("history", []), "final_scores": state["best_review"],
                         "stop_reason": state.get("stop_reason") or "max iterations or no weaknesses",
                         "llm_calls": {r: l.calls for r, l in self.ctx.llms.items()}}
        return {"final_tex": str(final_tex), "pdf": ok}

    # ---------------------------------------------------------------- run
    def run(self, resume: bool = False, approver: Callable[[dict], dict] | None = None) -> Path:
        """Run the graph. If cfg['approve_outline'] is set, the graph pauses after the outline;
        `approver(outline) -> outline` is called (blocking) and the graph resumes with its answer."""
        self.resume = resume
        self.ctx.state["resume"] = resume
        t0 = time.time()
        self.tracker.event("run_start", resume=resume)
        if self.cfg.get("check_models"):
            rest_silent_models(self.ctx.llms, self.ctx.log)
        graph = build_graph(self)
        config = {"configurable": {"thread_id": uuid.uuid4().hex}, "recursion_limit": 60}
        try:
            result = graph.invoke({"history": []}, config)
            while result.get("__interrupt__"):
                payload = result["__interrupt__"][0].value
                answer = approver(payload["outline"]) if approver else payload["outline"]
                result = graph.invoke(Command(resume=answer), config)
        except Exception as e:
            self.tracker.event("run_error", error=str(e)[:500])
            self._write_metrics(t0, status="error", error=str(e))
            raise
        summary = getattr(self, "_summary", {})
        summary["minutes"] = round((time.time() - t0) / 60, 1)
        self.ctx.save_json("summary.json", summary)
        self._write_metrics(t0, status="done")
        self.ctx.log(f"Done in {summary['minutes']} min. Final: {result['final_tex']}"
                     + (" (+PDF)" if result.get("pdf") else " (PDF failed)"))
        self.tracker.event("run_end", pdf=result.get("pdf"), minutes=summary["minutes"])
        return Path(result["final_tex"])

    def _write_metrics(self, t0: float, status: str, error: str | None = None) -> None:
        out = self.ctx.out
        safe_cfg = {k: v for k, v in self.cfg.items() if not k.startswith("_")}
        metrics = {"status": status, "error": error, "created": time.strftime("%Y-%m-%d %H:%M:%S"),
                   "telemetry": self.tracker.summary(), "config": safe_cfg}
        try:
            metrics["quality"] = quality_metrics(out)
        except Exception as e:  # never lose telemetry because of a quality-metric bug
            metrics["quality"] = {"error": str(e)}
        self.ctx.save_json("metrics.json", metrics)
        self.tracker.save_trace(out / "trace.jsonl")
