"""The five PaperOrchestra agents, re-implemented on free/open models.

1. OutlineAgent            -> outline.json (viz plan, lit-search plan, section plan)
2. PlottingAgent           -> figures/*.png + captions   (runs in parallel with 3)
3. LiteratureReviewAgent   -> references.bib + Introduction + Related Work
4. SectionWritingAgent     -> abstract, method, experiments, conclusion
5. ContentRefinementAgent  -> review-driven revision loop with accept/revert rule
"""
from __future__ import annotations

import json
import re
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from . import drawio, facts, guard, rag
from . import figures as figmod
from . import literature as lit
from .formats import Format, word_budget, writing_rules
from .llm import LLM, LLMError, strip_fences

ANTI_LEAK = ("Use ONLY the facts in the provided materials. Never invent numbers, datasets, "
             "results, authors or references. If information is missing, write around it.")
LATEX_RULES = (
    "Write valid LaTeX body text only (no preamble, no \\begin{document}, no markdown, no ``` fences). "
    "Escape special characters (\\%, \\&, \\_, \\#). Use \\citep{key} / \\citet{key} only with keys from "
    "the provided citation list. Use \\subsection for structure. Do not include a \\section{} heading.")

STYLE = (
    "Writing style: precise and plain, like a strong paper by careful authors. Every sentence should add a fact, a "
    "reason or a comparison. No hype words (novel, comprehensive, significant, remarkable, notably, crucial). Define "
    "each symbol once and keep the same symbol. State only what was measured as fact; if you explain a result and the "
    "log did not measure the cause, say it is a possible reason. Do not repeat what another section already says. "
    "Do not list missing details again and again: they belong once, in the limitations. The reader does not know our "
    "notes: never write 'the log', 'the material' or 'not recorded'; write 'we do not report'.")


_MPL_LOCK = threading.Lock()  # matplotlib is not thread-safe
_VISION_LOCK = threading.Lock()


class NoData(RuntimeError):
    """A figure would need numbers the author never measured. It is left out."""


@dataclass
class Ctx:
    idea: str
    exp_log: str
    template: str
    guidelines: str
    out: Path
    cfg: dict
    llms: dict[str, LLM]
    user_figs: Path | None = None
    log: callable = print
    state: dict = field(default_factory=dict)
    references: str = ""  # BibTeX, titles or links the author wants cited
    fmt: Format | None = None  # conference format; None when the user brings a template of their own

    @property
    def guard(self) -> bool:
        return self.cfg.get("guard", True)

    def save_json(self, name, obj):
        (self.out / name).write_text(json.dumps(obj, indent=2, ensure_ascii=False), encoding="utf-8")

    def materials(self, with_log=True) -> str:
        s = f"## IDEA SUMMARY\n{self.idea}\n"
        if with_log:
            s += f"\n## EXPERIMENTAL LOG\n{self.exp_log}\n"
            s += facts.gains_block(self.exp_log, self.idea, self.state.get("method_name", ""))
        s += f"\n## CONFERENCE GUIDELINES\n{self.guidelines}\n{writing_rules(self.fmt)}\n"
        return s

    def length(self, section: str, usual: str) -> str:
        """How long a section should be: what fits the page limit, or the usual length when there is no limit."""
        n = word_budget(self.fmt).get(section) if self.fmt else None
        return f"Aim for {round(n * 0.9, -1):.0f}-{n} words, never more: the page limit is strict." if n else usual


def load_index(ctx: Ctx):
    """Build the search index from rag_corpus.json (also used when a run is resumed)."""
    path = ctx.out / "rag_corpus.json"
    s = rag.settings(ctx.cfg)
    if not s["enabled"] or not path.exists():
        return None
    llm = ctx.llms.get("writer")
    embedder = rag.make_embedders(s["embeddings"], getattr(llm, "keys", None))
    ctx.state["rag"] = rag.Index(json.loads(path.read_text(encoding="utf-8")), embedder, ctx.log)
    return ctx.state["rag"]


def brief_block(ctx: Ctx) -> str:
    """The research notes as prompt text."""
    b = ctx.state.get("brief") or {}
    if not b:
        path = ctx.out / "research_brief.json"  # a resumed run
        b = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        ctx.state["brief"] = b
    if not b:
        return ""
    keep = {k: b.get(k) for k in ("closest_work", "gap", "positioning", "likely_objections")}
    return f"## RESEARCH NOTES (how this work sits among the closest papers)\n{json.dumps(keep, indent=1, ensure_ascii=False)}\n"


# ======================================================================== 1
MAX_FIGURES = 15  # only a guard against a runaway answer; the outline agent decides how many are needed


class OutlineAgent:
    def run(self, ctx: Ctx) -> dict:
        user_figs = sorted(p.name for p in ctx.user_figs.glob("*.png")) if ctx.user_figs else []
        limit = ctx.cfg.get("max_figures")  # None: the agent decides, which is the default
        how_many = (f"at most {limit}" if limit is not None else
                    "as many as this paper needs. Do not aim for a number: count the separate questions the results "
                    "answer and the parts of the method that are hard to follow in words")
        prompt = f"""{ctx.materials()}
## USER-PROVIDED FIGURES
{user_figs or 'None - all figures must be generated.'}

You are the Outline Agent of a paper-writing system. Produce a JSON plan with keys:
"title": a concise, informative paper title.
"method_name": the name of our method, spelled exactly as in the first column of the result tables ("" if there is none).
"visualization_plan": list of NEW figures to generate, {how_many}. Skip ones covered by user figures. Each item:
   {{"id": "snake_case_id", "kind": "plot" or "diagram", "description": "what to draw",
     "data": "exact numbers copied from the experimental log (for plots)", "aspect_ratio": "e.g. 16:9",
     "section": "method|experiments|introduction"}}
   A plot is allowed only when every single value in it is written in the experimental log: if the log gives a total for
   a group, do not plan a plot that needs one value for each member. A diagram shows one idea in 5-8 boxes, described
   without equations, settings or results. Include one method overview diagram. Add a
   flowchart (also kind "diagram") when training or inference has several steps or a decision. The main
   comparison plot must show every benchmark or condition in the log, not only the average. Each figure must answer a
   different question, and none may show a single number per method if a table already will.
"literature_plan": {{
   "macro_queries": 3-5 short search queries for the broad research context,
   "micro_clusters": [{{"name": "...", "queries": [2-3 short queries]}}] for 3-5 specific methodology clusters
      (closest prior methods, baselines, datasets, metrics),
   "seed_papers": up to 15 exact titles of well-known, real papers that should be cited (baselines, datasets, foundational work; for a model or dataset with versions, the paper of the exact version used: Llama 2 has its own paper)}}
"sections": {{"introduction"|"related_work"|"method"|"experiments"|"conclusion":
   {{"bullets": [content points], "citation_hints": [what kinds of works to cite here]}}}}
   Bullets must be specific: name the claim, the number that supports it and the comparison. For the method include the
   formal definition, what each part is for, and the parameter and compute cost in symbols. For the experiments include
   what each ablation tests and which claim it supports, and any result that goes against us.
{ANTI_LEAK}"""
        plan = ctx.llms["outline"].chat_json(prompt, system="You are an expert ML researcher and paper architect.",
                                          max_tokens=11000)
        plan.setdefault("title", "Untitled")
        plan.setdefault("visualization_plan", [])
        plan.setdefault("literature_plan", {})
        plan.setdefault("sections", {})
        figs = [f for f in plan["visualization_plan"] if isinstance(f, dict)]
        plan["visualization_plan"] = figs[:limit if limit is not None else MAX_FIGURES]
        ctx.save_json("outline.json", plan)
        return plan


# ======================================================================== 2
class PlottingAgent:
    """Draws every figure of the paper. Charts come from the numbers in the log (matplotlib); diagrams and flowcharts
    are made as real draw.io files. A vision model looks at each picture, and the agent redraws what it finds wrong.
    """

    def run(self, ctx: Ctx, plan: dict) -> list[dict]:
        fig_dir = ctx.out / "figures"
        fig_dir.mkdir(exist_ok=True)
        figures = []
        # user-provided figures are copied through and only captioned
        if ctx.user_figs:
            caps_file = ctx.user_figs / "captions.json"
            caps = json.loads(caps_file.read_text(encoding="utf-8")) if caps_file.exists() else {}
            for p in sorted(ctx.user_figs.glob("*.png")):
                shutil.copy(p, fig_dir / p.name)
                figures.append({"id": p.stem, "file": p.name, "section": "experiments",
                                "caption": caps.get(p.name) or caps.get(p.stem) or p.stem.replace("_", " ")})
        specs = plan.get("visualization_plan", [])
        with ThreadPoolExecutor(max_workers=ctx.cfg.get("plot_workers", 2)) as ex:
            for res in ex.map(lambda s: self._one(ctx, s, fig_dir), specs):
                if res:
                    figures.append(res)
        ctx.save_json("figures.json", figures)
        return figures

    def _one(self, ctx: Ctx, spec: dict, fig_dir: Path) -> dict | None:
        """The model only describes a figure as data. It never writes code that this computer would run."""
        try:
            return self._one_spec(ctx, spec, fig_dir)
        except NoData as e:
            ctx.log(f"   [plot] {spec.get('id')}: left out, {e}")
        except Exception as e:
            ctx.log(f"   [plot] {spec.get('id')}: left out, it could not be drawn ({str(e)[:100]})")
        return None

    def _ask_spec(self, ctx, spec, feedback="", prev=None):
        is_diag = spec.get("kind") == "diagram"
        schema = ('{"nodes": [{"id": "x", "label": "short text (<=5 words)", "group": "input|model|module|loss|output|data", '
                  '"shape": "box|decision|data|io|start|document"}], '
                  '"edges": [["from_id", "to_id", "optional short label"]], '
                  '"frames": [{"label": "name of a part", "nodes": ["ids inside it"]}], "direction": "LR|TB"}'
                  if is_diag else
                  '{"type": "grouped_bar|bar|line|scatter", "categories": ["x-axis groups"], '
                  '"series": {"method or setting name": [one number per category]}, "xlabel": "...", "ylabel": "...", '
                  '"highlight": "name of the proposed method series"}')
        rules = ("You are drawing in draw.io. Show how data moves through the method: inputs first, then the parts in "
                 "the order data passes through them, then outputs and losses. Use as few boxes as the idea needs, "
                 "usually 5 to 8. LR: at most 6 steps from left to right. TB: at most 8 steps. More become too small to "
                 "read in print. Join equal parts in one box ('8 low-rank experts'), and leave out settings, equations, "
                 "initialisation and results. "
                 "Labels say what the part is in 2 to 4 words, with its key setting if it has one (e.g. 'Top-2 router', "
                 "not 'router'). Use \"decision\" only for a real yes/no choice and label both arrows; \"data\" for "
                 "stored data or weights; \"start\" for the start and end of a procedure; \"box\" for the rest. "
                 "Use a frame for boxes that belong together, such as the trainable part. Arrows point forward; use one "
                 "backward arrow at most (e.g. a loss or a loop). Label an arrow only when needed, with one short word. "
                 "Use LR for an architecture and TB for a step-by-step procedure. Use only facts from the idea and log."
                 if is_diag else
                 "Use grouped_bar to compare methods across benchmarks/categories; use line only when the x-axis is "
                 "numeric or ordered (e.g. number of experts, training steps). Do NOT add aggregate series like "
                 "'Avg' unless it is a category. Copy numbers EXACTLY from the experimental log; never invent, estimate or split numbers. "
                 "Plain code compares every value with the log, and a chart with any other value is thrown away.")
        prompt = f"""Design a figure for a research paper.
FIGURE: {spec.get('description')}
DATA HINT: {spec.get('data', 'n/a')}
Return a JSON spec with this schema: {schema}
{rules}

IDEA SUMMARY:
{ctx.idea[:3000]}

EXPERIMENTAL LOG:
{ctx.exp_log[:6000]}"""
        if prev is not None:
            prompt += (f"\n\nCURRENT SPEC:\n{json.dumps(prev)}\n\n"
                       f"REVIEWER FEEDBACK ON THE RENDERED FIGURE:\n{feedback}\nReturn an improved spec.")
        return ctx.llms["plot"].chat_json(prompt, temperature=0.2)

    def _one_spec(self, ctx: Ctx, spec: dict, fig_dir: Path) -> dict | None:
        fid = re.sub(r"[^a-zA-Z0-9_]", "_", spec.get("id", "fig"))
        png = fig_dir / f"{fid}.png"
        kind = "diagram" if spec.get("kind") == "diagram" else "chart"
        fspec, err, best = None, "", None
        for _ in range(3):
            fspec = self._ask_spec(ctx, spec, feedback=err, prev=fspec if err else None)
            bad = self._check(ctx, kind, fspec)
            if best is None or len(bad) < len(best[1]):
                best = (fspec, bad)
            if not bad:
                break
            err = "; ".join(bad)
            ctx.log(f"   [plot] {fid}: sent back by the checks: {err[:150]}")
        fspec, bad = best
        if bad and kind == "chart":
            raise NoData("; ".join(bad)[:200])
        tool = self._draw(fspec, kind, png, spec)
        ctx.log(f"   [plot] {fid}: drawn with {tool}")
        critic = ctx.llms.get("vision")
        if critic is not None:
            top = None  # (score, spec) of the best picture so far
            for _ in range(ctx.cfg.get("plot_critique_rounds", 2) + 1):
                review = self._critique(ctx, critic, spec, png, fspec)
                if review is None:
                    break
                score = review.get("score") or 0
                if top is None or score > top[0]:
                    top = (score, fspec)
                if review.get("acceptable") or score >= 8:
                    break
                try:
                    new = self._ask_spec(ctx, spec, "; ".join(map(str, review.get("issues", []))), fspec)
                    if self._check(ctx, kind, new):
                        break
                    self._draw(new, kind, png, spec)
                    fspec = new
                except Exception:
                    break
            if top is not None:
                fspec = top[1]
            self._draw(fspec, kind, png, spec)
        (fig_dir / f"{fid}.spec.json").write_text(json.dumps(fspec, indent=2), encoding="utf-8")
        return {"id": fid, "file": png.name, "section": spec.get("section", "experiments"), "tool": tool,
                "caption": self._caption(ctx, spec, fspec), "description": spec.get("description")}

    @staticmethod
    def _draw(fspec, kind, png, spec) -> str:
        with _MPL_LOCK:
            return figmod.render(fspec, kind, png, spec.get("aspect_ratio"))

    @staticmethod
    def _check(ctx, kind, fspec) -> list[str]:
        """Plain-code checks before a figure is used: every value is in the log, and a diagram is readable in print."""
        try:
            if kind == "diagram":
                return drawio.problems(fspec)
            bad = facts.invented_values(fspec, ctx.idea + "\n" + ctx.exp_log)
            if not fspec.get("series"):
                return ["the spec has no series"]
            weak = facts.weak_chart(fspec)
            mixed = facts.misplaced_values(fspec, ctx.exp_log)
            if mixed:
                weak.append("these values are in the wrong place: " + "; ".join(mixed[:12]))
            return weak + ([f"these values are not in the log, so they may not be plotted: {', '.join(bad[:8])}. Use only "
                            "values written there. If a value is not given for each item, plot fewer items"] if bad else [])
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            return [f"the spec cannot be drawn ({str(e)[:80]}). Follow the schema exactly"]

    def _critique(self, ctx, critic, spec, png, fspec=None):
        try:
            with _MPL_LOCK:
                prev_png = figmod.preview(png)
            with _VISION_LOCK:  # free image models allow few calls a minute, so one figure at a time
                review = critic.chat_json(
                    f"You are a strict figure reviewer for a top ML venue. Intended figure: {spec.get('description')}. "
                    f"Data it should show: {json.dumps(fspec)[:1500]}. "
                    "Judge the whole image for correctness, readability, overlapping text, clutter and looks. You may also "
                    "be shown zoomed parts of it: they are cut on purpose, so do not report cut text or several panels. "
                    "House style, not a mistake: when all values are close together they are drawn as dots on a zoomed axis, "
                    "because a bar would have to start at zero. The caption is printed under the figure, so there is no title "
                    "in the picture. "
                    'Return JSON {"score": 1-10, "acceptable": true/false, "issues": ["..."]}.',
                    images=[prev_png], temperature=0.2, max_tokens=700, retries=5)
        except Exception as e:  # vision model unavailable -> keep figure
            ctx.log(f"   [plot] critic unavailable: {str(e)[:100]}")
            return None
        ctx.log(f"   [plot] {png.stem}: critic score {review.get('score')} {'OK' if review.get('acceptable') else '; '.join(map(str, review.get('issues') or []))[:160]}")
        return review

    def _caption(self, ctx, spec, data) -> str:
        if spec.get("kind") == "diagram":
            rule = ("It is a diagram: say in order what happens to the data and which parts are new. At most 60 words, full "
                    "sentences, no results and no numbers of accuracy, because the picture does not show them. ")
        else:
            own, gaps = str(data.get("highlight") or ctx.state.get("method_name") or ""), facts.chart_gaps(data)
            mine = [f"{k}: {v:+.3g}" for k, v in gaps.items() if own and k.startswith(own + " over ")]
            rule = ("State the main takeaway, and only what is true for every item shown (say 'most' if one fails). "
                    + ("If you give a gap, copy it from this list, never subtract yourself, and write 'percentage points' when the values are percent: " + "; ".join(mine[:40]) + ". "
                       if mine else "Do not calculate gaps between values. "))
        ask = (
            f"Write a concise, informative LaTeX figure caption (1-3 sentences, no \\caption command, no label). Start with what "
            f"it shows, and do not name the kind of picture (no 'bar chart', no 'the figure presents'). It is for a "
            f"figure described as: {spec.get('description')}. Data shown: {json.dumps(data)[:1500]}. "
            f"{rule}"
            "Escape % as \\%. Output only the caption text.")

        def write(extra=""):
            return ctx.llms["writer"].chat(ask + extra, temperature=0.4, max_tokens=2000, think=False).strip().strip('"')
        cap = write()
        if spec.get("kind") == "diagram":
            return cap
        if bad := facts.wrong_caption_gaps(cap, data):
            ctx.log(f"   [plot] caption of {spec.get('id')}: not in the chart: {'; '.join(bad)}; asking again")
            cap = write(f"\nA first try said {'; '.join(bad)}. No two values in this data are that far apart. Leave such gaps out.")
        if facts.wrong_caption_gaps(cap, data):
            cap = facts.without_wrong_gaps(cap, data) or f"{str(spec.get('description') or 'Results').strip().rstrip('.')}."
        return cap


# ======================================================================== 3
class LiteratureReviewAgent:
    def run(self, ctx: Ctx, plan: dict) -> dict:
        lp = plan.get("literature_plan", {})
        queries = list(lp.get("macro_queries", []))
        for c in lp.get("micro_clusters", []):
            queries += c.get("queries", [])
        seeds = lp.get("seed_papers", [])
        cutoff = ctx.cfg.get("cutoff_date")
        per_q = ctx.cfg.get("papers_per_query", 8)
        ctx.log(f"   [lit] {len(queries)} queries, {len(seeds)} seed titles")

        found: dict[str, dict] = {}
        with ThreadPoolExecutor(max_workers=ctx.cfg.get("lit_workers", 4)) as ex:
            q_res = list(ex.map(lambda q: lit.search(q, per_q), queries))
            s_res = list(ex.map(lit.verify_title, seeds))
            own_refs = lit.parse_references(ctx.references)[:60]
            u_res = list(ex.map(lit.find_reference, own_refs))
            # the latest preprints rarely rank high in a normal search, but reviewers know them
            fresh = list(ex.map(lambda q: lit.arxiv_search(q, 5, newest=True), lp.get("macro_queries", [])[:3]))
        q_res += fresh
        if own_refs:
            known = [p for p in u_res if p and lit.passes_filters(p, cutoff)]
            missing = [r.get("title") or r.get("doi") or r.get("arxiv") for r, p in zip(own_refs, u_res, strict=True)
                       if p not in known]
            ctx.save_json("your_references.json", {"given": len(own_refs), "used": len(known), "not_found": missing})
            ctx.log(f"   [lit] your references: {len(known)} of {len(own_refs)} found and checked"
                    + (f"; not found: {'; '.join(map(str, missing))[:200]}" if missing else ""))
        seed_keys = set()
        for p in [p for p in u_res if p]:
            p["from_author"] = True
        for p in [p for p in u_res if p] + [p for r in q_res for p in r] + [p for p in s_res if p]:
            if lit.passes_filters(p, cutoff):
                found.setdefault(lit.dedup_key(p), p)
        for p in s_res:
            if p and lit.passes_filters(p, cutoff):
                seed_keys.add(lit.dedup_key(p))
        cands = list(found.values())
        if ctx.guard:
            guard.clean_papers(cands, ctx.log)
        stats = {"queries": len(queries), "seed_titles": len(seeds),
                 "candidates_raw": sum(len(r) for r in q_res) + sum(1 for p in s_res if p),
                 "seeds_verified": sum(1 for p in s_res if p), "verified": len(cands)}
        ctx.log(f"   [lit] {len(cands)} verified candidates after cutoff/dedup")

        selected = self._select(ctx, cands, seed_keys, ctx.cfg.get("max_citations", 35))
        used: set[str] = set()
        for p in selected:
            p["bibkey"] = lit.make_bibkey(p, used)
        (ctx.out / "references.bib").write_text("\n".join(lit.to_bibtex(p) for p in selected), encoding="utf-8")
        ctx.save_json("citations.json", selected)
        ctx.log(f"   [lit] citation registry: {len(selected)} papers -> references.bib")

        if rag.settings(ctx.cfg)["enabled"] and selected:
            chunks, rstats = rag.build_corpus(selected, ctx.cfg, ctx.out / "fulltext", ctx.log)
            rag.save_corpus(chunks, ctx.out / "rag_corpus.json")
            stats.update(rstats)
            ctx.log(f"   [rag] {rstats['chunks']} chunks from {rstats['papers_indexed']} papers "
                    f"({rstats['papers_fulltext']} full text)")
        load_index(ctx)
        brief = ctx.state["brief"] = self._brief(ctx, plan, selected)

        intro = self._write(ctx, plan, selected, "introduction")
        related = self._write(ctx, plan, selected, "related_work", intro)
        stats["selected"] = len(selected)
        return {"papers": selected, "introduction": intro, "related_work": related, "stats": stats,
                "brief": brief}

    def _brief(self, ctx, plan, papers) -> dict:
        """Study the closest papers before writing: what each one does, and exactly how our method differs."""
        close = sorted(papers, key=lambda p: (-(p.get("relevance") or 0), -(p.get("citations") or 0)))[:14]
        index, notes = ctx.state.get("rag"), []
        for p in close:
            passages = [h["text"] for h in index.search(f"{p['title']} method limitation", 6, 6)
                        if h["key"] == p["bibkey"]][:2] if index is not None else []
            notes.append(f"[{p['bibkey']}] {p['title']} ({p.get('year')})\nAbstract: {p['abstract'][:900]}"
                         + "".join(f"\nPassage: {' '.join(t.split()[:150])}" for t in passages))
        try:
            res = ctx.llms["outline"].chat_json(f"""{ctx.materials()}
## CLOSEST PAPERS
{guard.fence(chr(10).join(notes), "summaries of published papers", ctx.guard)}

Study these papers as a researcher who has to defend this work against a sceptical reviewer. Return JSON:
{{"closest_work": [{{"key": "bibkey from above", "what_it_does": "one sentence, only what the text shows",
   "difference": "the exact technical difference from our method, one sentence"}}],   (5-8 papers, closest first)
 "gap": "what these papers leave open that our experiments address, two sentences",
 "positioning": "an honest claim of what is new here, and what is borrowed from earlier work, two or three sentences",
 "likely_objections": ["the strongest objections a reviewer will raise, and the answer our own data supports"]}}
{ANTI_LEAK}""", temperature=0.3, max_tokens=9000)
        except Exception as e:
            ctx.log(f"   [lit] research notes skipped: {str(e)[:80]}")
            return {}
        keys = {p["bibkey"] for p in papers}
        res["closest_work"] = [w for w in res.get("closest_work") or [] if isinstance(w, dict) and w.get("key") in keys]
        ctx.save_json("research_brief.json", res)
        ctx.log(f"   [lit] research notes: compared with {len(res['closest_work'])} closest papers")
        return res

    def _select(self, ctx, cands, seed_keys, k):
        if len(cands) <= k:
            return cands
        seeds = [c for c in cands if lit.dedup_key(c) in seed_keys]
        rest = [c for c in cands if lit.dedup_key(c) not in seed_keys]
        grades: dict[int, int] = {}
        batch = 25

        def grade(start):
            chunk = rest[start:start + batch]
            listing = "\n".join(f"[{i}] {p['title']} ({p.get('year')}): {p['abstract'][:260]}"
                                for i, p in enumerate(chunk))
            try:
                res = ctx.llms["literature"].chat_json(
                    f"{ctx.materials(with_log=False)[:4000]}\n\nCandidate papers:\n{guard.fence(listing, 'papers found by a search', ctx.guard)}\n\n"
                    "Grade how useful each candidate is for this paper. 3 = solves the same problem or uses the same "
                    "mechanism, so readers will expect a comparison. 2 = a baseline, dataset, or building block we rely "
                    "on. 1 = same broad field only. 0 = unrelated. Be strict with 3. "
                    'Return JSON {"grades": {"index": grade}} with only the candidates graded 2 or 3.', temperature=0.0)
                got = res.get("grades") or {i: 2 for i in res.get("relevant", [])}
                for i, g in got.items():
                    if str(i).isdigit() and int(i) < len(chunk) and str(g).isdigit() and int(g) >= 2:
                        grades[start + int(i)] = min(3, int(g))
            except Exception as e:
                ctx.log(f"   [lit] relevance batch failed: {str(e)[:80]}")
        with ThreadPoolExecutor(max_workers=ctx.cfg.get("lit_workers", 4)) as ex:
            list(ex.map(grade, range(0, len(rest), batch)))
        keep_idx = set(grades)
        for i, g in grades.items():
            rest[i]["relevance"] = g
        for p in seeds:
            p["relevance"] = 2
        # closest work first, then the works we build on; citation count only breaks ties
        close = sorted((rest[i] for i in keep_idx if grades[i] == 3), key=lambda p: -(p.get("citations") or 0))
        useful = sorted((rest[i] for i in keep_idx if grades[i] == 2), key=lambda p: -(p.get("citations") or 0))
        # papers the author brought are always cited first; then the closest work and the works we build on
        mine = [c for c in cands if c.get("from_author")]
        order = [c for c in close[:k // 2] + seeds + close[k // 2:] + useful if not c.get("from_author")]
        chosen = mine + order[:max(k - len(mine), 0)]
        floor = min(k, ctx.cfg.get("min_citations", 20))
        if len(chosen) < floor:  # small models can be over-strict: top up by lexical relevance to the idea
            vocab = {w for w in re.findall(r"[a-z][a-z0-9-]{3,}", (ctx.idea + " " + ctx.exp_log).lower())}

            def relevance(p):
                words = set(re.findall(r"[a-z][a-z0-9-]{3,}", (p["title"] + " " + p["abstract"][:600]).lower()))
                title_hits = len(vocab & set(re.findall(r"[a-z][a-z0-9-]{3,}", p["title"].lower())))
                return (2 * title_hits + len(vocab & words) / 10, (p.get("citations") or 0) ** 0.25)
            extra = sorted((rest[i] for i in range(len(rest)) if i not in keep_idx), key=relevance, reverse=True)
            chosen += extra[:floor - len(chosen)]
        return chosen

    def _write(self, ctx, plan, papers, section, intro=""):
        sec_plan = plan.get("sections", {}).get(section, {})
        cites = "\n".join(f"{p['bibkey']}: {p['title']} ({p.get('year')}) -- {p['abstract'][:300]}" for p in papers)
        need = int(len(papers) * ctx.cfg.get("citation_coverage", 0.9))
        what = ("the Introduction: motivate the problem, identify the gap, summarise the approach and end with an "
                "itemized list of contributions. Use plain paragraphs (no subsections); related work is a separate "
                "section, so don't add one here"
                if section == "introduction" else
                "the Related Work section: organise into 3-5 thematic \\paragraph{} blocks, critically compare prior "
                "work and position this paper's novelty (not a list of summaries). No introduction or conclusion "
                "subsections")
        prompt = f"""{ctx.materials(with_log=False)}
## SECTION PLAN
{json.dumps(sec_plan, indent=1)}
## VERIFIED CITATION LIST (key: title (year) -- abstract)
{guard.fence(cites, "titles and summaries of published papers", ctx.guard)}
{brief_block(ctx)}{f"## INTRODUCTION (already written; do not repeat it){chr(10)}{intro}{chr(10)}" if intro else ""}{rag.evidence_block(ctx.state.get("rag"), plan.get("title", "") + " " + " ".join(map(str, sec_plan.get("bullets", []))), ctx.cfg)}
Write {what}. Ground every claim about prior work in the citation list. Say how our work differs from the
closest papers in technical terms, and be open about what is borrowed. Between the Introduction and Related Work
together, at least {need} distinct keys should be cited, so cite generously but meaningfully: a key
belongs next to the specific claim it supports, never in a long list at the end of a sentence (at most 3 together).
{ctx.length(section, "")}
{STYLE}
{LATEX_RULES}
{ANTI_LEAK}"""
        text = strip_fences(ctx.llms["writer"].chat(prompt, max_tokens=ctx.cfg.get("section_max_tokens", 4096)))
        return text


# ======================================================================== 4
class SectionWritingAgent:
    @staticmethod
    def _evidence(ctx, plan, sec):
        if sec == "conclusion":
            return ""
        bullets = plan.get("sections", {}).get(sec, {}).get("bullets", [])
        return rag.evidence_block(ctx.state.get("rag"), f"{plan.get('title', '')} {sec} {' '.join(map(str, bullets))}",
                                  ctx.cfg)

    def run(self, ctx: Ctx, plan: dict, figures: list[dict], litres: dict) -> dict:
        papers = litres["papers"]
        cites = "\n".join(f"{p['bibkey']}: {p['title']} ({p.get('year')})" for p in papers)
        sections = {"introduction": litres["introduction"], "related_work": litres["related_work"]}

        def fig_block(f):
            return (f"\\begin{{figure}}[t]\n\\centering\n\\includegraphics[width=\\linewidth]{{figures/{f['file']}}}\n"
                    f"\\caption{{{f['caption']}}}\n\\label{{fig:{f['id']}}}\n\\end{{figure}}")

        # each finished section is saved at once, so a stopped run goes on from there
        saved = ctx.out / "sections.json"
        kept = json.loads(saved.read_text(encoding="utf-8")) if ctx.state.get("resume") and saved.exists() else {}
        for sec in ["method", "experiments", "conclusion"]:
            if kept.get(sec):
                sections[sec] = kept[sec]
                ctx.log(f"   (resume) loaded section {sec}")
                continue
            early = {"method", "introduction"}
            figs = ([f for f in figures if f.get("section") in early] if sec == "method" else
                    [f for f in figures if f.get("section") not in early] if sec == "experiments" else [])
            fig_txt = "\n\n".join(f"Figure fig:{f['id']} (use exactly this block):\n{fig_block(f)}" for f in figs) or "None"
            extra = ("Build LaTeX tables (booktabs: \\toprule/\\midrule/\\bottomrule) with the exact numbers from the "
                     "experimental log; bold the best result. Cover, in this order: the questions the experiments answer; "
                     "setup, baselines and metrics; main results; ablations, each tied to the design choice it tests; "
                     "cost; what the routing or internal behaviour shows. For each result say how large the gap is, "
                     "which comparison is fair, and where the method gains least. "
                     + ctx.length(sec, "Aim for 1000-1400 words plus tables.") if sec == "experiments" else
                     "Present the method formally: notation, the forward computation, how training works, the loss, "
                     "initialisation, and the parameter and compute cost in symbols. Say which parts are standard and "
                     "which are new. Do not state facts about the base model that are not in the materials unless you "
                     "are certain. " + ctx.length(sec, "Aim for 900-1200 words.") if sec == "method" else
                     "Summarise the findings, then one \\paragraph{Limitations.} that is specific and honest (say what was "
                     "not recorded or not tested, once), then the next step it suggests. It must not "
                     "contradict any earlier section. " + ctx.length(sec, "Aim for 250-350 words."))
            done = "\n\n".join(f"### {k}\n{sections[k]}" for k in ("introduction", "method", "experiments")
                               if k in sections and k != sec)
            prompt = f"""{ctx.materials()}
## PAPER TITLE
{plan.get('title')}
## SECTION PLAN for {sec}
{json.dumps(plan.get('sections', {}).get(sec, {}), indent=1)}
## SECTIONS ALREADY WRITTEN (agree with them exactly: same symbols, same numbers, same definitions)
{done}
{brief_block(ctx) if sec == "method" else ""}## FIGURES to include in this section (reference with \\ref{{fig:ID}})
{fig_txt}
## CITATION LIST
{cites}
{self._evidence(ctx, plan, sec)}
Write the {sec.upper()} section. {extra}
{STYLE}
{LATEX_RULES}
{ANTI_LEAK}"""
            sections[sec] = self._write(ctx, sec, prompt)
            ctx.log(f"   [write] {sec}: {count_words(sections[sec])} words")
            # make sure figures that belong here actually appear
            for f in figs:
                if f"figures/{f['file']}" not in sections[sec]:
                    sections[sec] += "\n\n" + fig_block(f)
            kept[sec] = sections[sec]
            ctx.save_json("sections.json", kept)

        body = "\n\n".join(f"### {s}\n{sections[s]}" for s in ["introduction", "method", "experiments", "conclusion"])
        abstract = strip_fences(ctx.llms["writer"].chat(
            f"## PAPER\n{body}\n\nWrite the abstract (150-220 words, one paragraph, no citations, "
            f"plain LaTeX text, no \\begin{{abstract}}): the problem, the idea in one sentence, how it was tested, the "
            f"main result with its number and the comparison, the cost, and what it means.\n{STYLE}\n{ANTI_LEAK}",
            max_tokens=4000))
        return {"abstract": abstract, "sections": sections}

    @staticmethod
    def _write(ctx, sec, prompt) -> str:
        """One section. If it comes back far too short, ask once more and keep the longer text."""
        limit = ctx.cfg.get("section_max_tokens", 4096)
        text = strip_fences(ctx.llms["writer"].chat(prompt, max_tokens=limit))
        want = (word_budget(ctx.fmt).get(sec) if ctx.fmt else None) or {"method": 900, "experiments": 1000, "conclusion": 250}[sec]
        have = count_words(text)
        if have >= 0.65 * want:
            return text
        ctx.log(f"   [write] {sec}: only {have} of about {want} words, asking for the missing detail")
        try:
            longer = strip_fences(ctx.llms["writer"].chat(
                f"{prompt}\n\n## YOUR FIRST VERSION ({have} words, too short)\n{text}\n\nWrite the section again with about {want} "
                "words. Keep what is good and add the detail an expert reader misses: reasons for each choice, definitions, "
                "and what each result means. Add no new facts or numbers, and do not repeat yourself.", max_tokens=limit))
        except LLMError as e:
            ctx.log(f"   [write] {sec}: keeping the short version ({str(e)[:80]})")
            return text
        return longer if count_words(longer) > have else text


def count_words(latex_text: str) -> int:
    """Words a reader sees: no commands, no tables, no figures."""
    t = re.sub(r"\\begin\{(figure|table)\*?\}.*?\\end\{\1\*?\}", " ", latex_text, flags=re.S)
    t = re.sub(r"\\(?:[Cc]ite[a-z]*|ref|label|cref)\*?(?:\[[^\]]*\]){0,2}\{[^}]*\}|\\[a-zA-Z]+", " ", t)
    return len(re.findall(r"[A-Za-z0-9][\w'.-]*", t))


FLOAT_RE = re.compile(r"\\begin\{(figure|table)(\*?)\}.*?\\end\{\1\2\}", re.S)


def keep_floats(old: str, new: str) -> tuple[str, list[str]]:
    """Put back the figures and tables of `old` that a rewrite left out: behind the paragraph that mentions them, or else at
    the end. Returns the text and the names of what came back."""
    back = []
    for m in FLOAT_RE.finditer(old):
        block = m.group()
        names = re.findall(r"\\label\{([^}]*)\}", block) or re.findall(r"\\includegraphics(?:\[[^\]]*\])?\{([^}]*)\}", block)
        if not names or any(f"{{{n}}}" in x.group() for n in names for x in FLOAT_RE.finditer(new)):
            continue
        at, inside = None, [x.span() for x in FLOAT_RE.finditer(new)]
        for ref in re.finditer(r"\\(?:c?ref|autoref|Cref)\{([^}]*)\}", new):
            if set(names) & {r.strip() for r in ref.group(1).split(",")} and not any(a <= ref.start() < b for a, b in inside):
                at = new.find("\n\n", ref.end())
                break
        at = len(new.rstrip()) if at in (None, -1) or any(a < at < b for a, b in inside) else at
        new = f"{new[:at].rstrip()}\n\n{block}\n\n{new[at:].lstrip()}".rstrip() + "\n"
        back.append(names[0])
    return new, back


def shorten(ctx: Ctx, draft: dict, cut: int) -> None:
    """Take about `cut` words out of the sections that are longest for the chosen format. Changes the draft."""
    budget = word_budget(ctx.fmt) if ctx.fmt else {}
    size = {k: count_words(v) for k, v in draft["sections"].items() if v.strip()}
    over = {k: max(n - 0.85 * budget.get(k, 0), 0) for k, n in size.items()}
    total = sum(over.values()) or 1

    def one(sec):
        text, take = draft["sections"][sec], min(round(cut * over[sec] / total), round(size[sec] * 0.4))
        if take < 25:
            return
        out = strip_fences(ctx.llms["refiner"].chat(
            f"""## {sec.upper()} (LaTeX)
{text}

This section is too long for the page limit. Make it about {size[sec] - take} words long (now {size[sec]}). Cut what is
repeated, obvious or least important, and join short sentences. Keep every result, equation, figure, table, \\label and
the claims the rest of the paper needs. Do not add anything. Return the complete shorter section.
{LATEX_RULES}""", temperature=0.2, max_tokens=ctx.cfg.get("section_max_tokens", 4096)))
        keep = re.findall(r"\\(?:label|includegraphics(?:\[[^\]]*\])?)\{[^}]*\}", text)
        n = count_words(out)
        if all(k in out for k in keep) and 0.45 * size[sec] < n < size[sec]:
            draft["sections"][sec] = out
            ctx.log(f"   [pages] {sec}: {size[sec]} -> {n} words")
        else:
            ctx.log(f"   [pages] {sec}: the shorter version lost a figure, table or label, so it was not used")
    with ThreadPoolExecutor(max_workers=ctx.cfg.get("refine_workers", 2)) as ex:
        list(ex.map(one, size))


# ======================================================================== 5
REVIEW_AXES = ["soundness", "presentation", "contribution", "clarity", "related_work"]


class Reviewer:
    """AgentReview-style simulated reviewer (free model)."""

    def review(self, ctx: Ctx, tex: str) -> dict:
        axes = ", ".join(f'"{a}": 1-5' for a in REVIEW_AXES)
        reviews = []
        models = set()
        paper = tex.split(r"\begin{document}")[-1]
        hidden = []
        if ctx.guard:
            paper, hidden = guard.paper_for_review(paper)
        paper = paper[:ctx.cfg.get("review_max_chars", 90000)]
        for i in range(ctx.cfg.get("n_reviewers", 1)):
            r = ctx.llms["reviewer"].chat_json(
                f"""You are reviewer #{i + 1} for {ctx.fmt.name if ctx.fmt else 'a top-tier ML conference'}. Review this paper
critically, as for a real conference. Focus on substance: claims vs evidence, clarity, positioning against related
work, experimental rigour, and writing quality.
Today is {time.strftime('%Y-%m-%d')}, so papers from this year and last year are normal references. Every reference was
looked up in a scholarly index (Semantic Scholar, OpenAlex, Crossref or arXiv) and exists. Judge whether the text uses them well.
Report each problem once, quote the words you object to, and check that the problem is really in the text.
## CONFERENCE GUIDELINES
{ctx.guidelines[:2000]}
## PAPER (LaTeX)
{guard.fence(paper, "the paper under review", ctx.guard)}

Return JSON: {{"summary": "...", "strengths": ["..."],
 "weaknesses": [{{"section": "introduction|related_work|method|experiments|conclusion|abstract", "issue": "...", "suggestion": "..."}}],
 "scores": {{{axes}}}, "overall": 1-10, "decision": "accept|reject"}}""",
                system="You are an expert, demanding but fair peer reviewer.", temperature=ctx.cfg.get("review_temperature", 0.3),
                max_tokens=11000)
            reviews.append(r)
            models.add(ctx.llms["reviewer"].last_spec)
        overall = sum(float(r.get("overall", 0) or 0) for r in reviews) / len(reviews)
        scores = {a: sum(float((r.get("scores") or {}).get(a, 0) or 0) for r in reviews) / len(reviews) for a in REVIEW_AXES}
        weaknesses = [w for r in reviews for w in (r.get("weaknesses") or []) if isinstance(w, dict)]
        return {"overall": round(overall, 2), "scores": scores, "weaknesses": weaknesses, "raw": reviews, "hidden_text": hidden,
                "models": sorted(models)}


def better_of(llm: LLM, log: str, first: str, second: str) -> str:
    """'first' or 'second': which of two papers about the same experiments is the better one."""
    ans = llm.chat_json(f"""Two papers were written about the same experiments. Which one is the better paper to submit?
Look at: claims that the results support, correct numbers and formulas, how well it explains what is new, use of related work,
clear writing. Length alone is not quality.
## RESULTS LOG OF THE AUTHOR (the truth)
{log[:9000]}
## PAPER ONE
{guard.fence(first[:45000], "paper one")}
## PAPER TWO
{guard.fence(second[:45000], "paper two")}

Return JSON: {{"reason": "two sentences", "better": "one" or "two"}}""",
                        system="You are an expert, demanding but fair peer reviewer.", temperature=0.3, max_tokens=6000)
    return "second" if re.search("two", str(ans.get("better")), re.I) else "first"


class ContentRefinementAgent:
    """Revise sections to address reviewer weaknesses.

    Acceptance rule from the paper: keep a revision if the overall score rises, or if it ties and the net sub-axis
    change is non-negative; otherwise revert to the previous version and stop. Also stops at max iterations.
    Added here: one score is noisy, so when the total ties and the small scores fell, the reviewer reads both versions side
    by side, once in each order. The new one is kept only if it wins both times.
    """

    @staticmethod
    def wins_side_by_side(ctx: Ctx, old_tex: str, new_tex: str) -> bool:
        old, new = (guard.paper_for_review(t.split(r"\begin{document}")[-1])[0] for t in (old_tex, new_tex))
        try:
            return (better_of(ctx.llms["reviewer"], ctx.exp_log, old, new) == "second"
                    and better_of(ctx.llms["reviewer"], ctx.exp_log, new, old) == "first")
        except Exception as e:
            ctx.log(f"   no side-by-side answer ({str(e)[:80]}); the scores decide")
            return False

    def revise(self, ctx: Ctx, draft: dict, review: dict, valid_keys: list[str]) -> dict:
        by_sec: dict[str, list] = {}
        for w in review["weaknesses"]:
            sec = (w.get("section") or "").lower().replace(" ", "_")
            if sec not in draft["sections"] and sec != "abstract":
                sec = "experiments" if "exp" in sec else "method"
            by_sec.setdefault(sec, []).append(w)
        new = {"abstract": draft["abstract"], "sections": dict(draft["sections"])}
        whole = {"abstract": draft["abstract"], **draft["sections"]}

        def one(item):
            sec, ws = item
            others = "\n\n".join(f"### {k}\n{v}" for k, v in whole.items() if k != sec)
            issues = "\n".join(f"- {w.get('issue')} -> {w.get('suggestion', '')}" for w in ws)
            current = draft["abstract"] if sec == "abstract" else draft["sections"].get(sec, "")
            out = strip_fences(ctx.llms["refiner"].chat(
                f"""{ctx.materials()}
## THE REST OF THE PAPER (stay consistent with it; do not rewrite it)
{others}
## CURRENT {sec.upper()} (LaTeX)
{current}
## REVIEWER WEAKNESSES FOR THIS SECTION
{issues}
## ALLOWED CITATION KEYS
{', '.join(valid_keys)}
{brief_block(ctx) if sec in ("introduction", "related_work", "method") else ""}{rag.evidence_block(ctx.state.get("rag"), issues, ctx.cfg)}
Revise the {sec} to address the weaknesses. Keep everything that is good, keep all figures/tables/labels, and keep
about the same length: replace weak text instead of adding more. If a weakness asks for new experiments or data that are not in the experimental log, do NOT
invent them; make the claim smaller so that it is true without them, in a few words. A missing experiment is named once in the
whole paper, in the limitations of the conclusion, and not here unless this is that section. Stay confident about what was
measured: do not add excuses, do not repeat a warning that stands elsewhere, and do not answer the reviewer. If a weakness is
simply mistaken, make the text clearer so that a reader would not make the same mistake.
Return the complete revised {sec}.
{STYLE}
{LATEX_RULES}
{ANTI_LEAK}""", max_tokens=ctx.cfg.get("section_max_tokens", 4096)))
            if len(out) > 0.5 * len(current):  # guard against truncated rewrites
                out, back = keep_floats(current, out)
                if back:
                    ctx.log(f"   [refine] {sec}: the rewrite left out {', '.join(back)}, put back")
                if sec == "abstract":
                    new["abstract"] = out
                else:
                    new["sections"][sec] = out
            ctx.log(f"   [refine] revised {sec} ({len(ws)} issues)")

        with ThreadPoolExecutor(max_workers=ctx.cfg.get("refine_workers", 2)) as ex:
            list(ex.map(one, by_sec.items()))
        return new

    @staticmethod
    def accept(old: dict, new: dict) -> bool:
        if new["overall"] > old["overall"]:
            return True
        if new["overall"] == old["overall"]:
            return sum(new["scores"][a] - old["scores"][a] for a in REVIEW_AXES) >= 0
        return False
