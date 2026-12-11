"""The five PaperOrchestra agents, re-implemented on free/open models.

1. OutlineAgent            -> outline.json (viz plan, lit-search plan, section plan)
2. PlottingAgent           -> figures/*.png + captions   (runs in parallel with 3)
3. LiteratureReviewAgent   -> references.bib + Introduction + Related Work
4. SectionWritingAgent     -> abstract, method, experiments, conclusion
5. ContentRefinementAgent  -> review-driven revision loop with accept/revert rule
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from . import figures as figmod
from . import literature as lit
from . import rag
from .llm import LLM, strip_fences

ANTI_LEAK = ("Use ONLY the facts in the provided materials. Never invent numbers, datasets, "
             "results, authors or references. If information is missing, write around it.")
LATEX_RULES = (
    "Write valid LaTeX body text only (no preamble, no \\begin{document}, no markdown, no ``` fences). "
    "Escape special characters (\\%, \\&, \\_, \\#). Use \\citep{key} / \\citet{key} only with keys from "
    "the provided citation list. Use \\subsection for structure. Do not include a \\section{} heading.")


_MPL_LOCK = threading.Lock()  # matplotlib is not thread-safe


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

    def save_json(self, name, obj):
        (self.out / name).write_text(json.dumps(obj, indent=2, ensure_ascii=False), encoding="utf-8")

    def materials(self, with_log=True) -> str:
        s = f"## IDEA SUMMARY\n{self.idea}\n"
        if with_log:
            s += f"\n## EXPERIMENTAL LOG\n{self.exp_log}\n"
        s += f"\n## CONFERENCE GUIDELINES\n{self.guidelines}\n"
        return s


def load_index(ctx: Ctx):
    """Build the search index from rag_corpus.json (also used when a run is resumed)."""
    path = ctx.out / "rag_corpus.json"
    s = rag.settings(ctx.cfg)
    if not s["enabled"] or not path.exists():
        return None
    llm = ctx.llms.get("writer")
    embedder = rag.make_embedder(s["embeddings"], getattr(llm, "keys", None))
    ctx.state["rag"] = rag.Index(json.loads(path.read_text(encoding="utf-8")), embedder, ctx.log)
    return ctx.state["rag"]


# ======================================================================== 1
class OutlineAgent:
    def run(self, ctx: Ctx) -> dict:
        user_figs = sorted(p.name for p in ctx.user_figs.glob("*.png")) if ctx.user_figs else []
        n_figs = ctx.cfg.get("max_figures", 4)
        prompt = f"""{ctx.materials()}
## USER-PROVIDED FIGURES
{user_figs or 'None - all figures must be generated.'}

You are the Outline Agent of a paper-writing system. Produce a JSON plan with keys:
"title": a concise, informative paper title.
"visualization_plan": list of up to {n_figs} NEW figures to generate (skip ones covered by user figures). Each item:
   {{"id": "snake_case_id", "kind": "plot" or "diagram", "description": "what to draw",
     "data": "exact numbers copied from the experimental log (for plots)", "aspect_ratio": "e.g. 16:9",
     "section": "method|experiments|introduction"}}
   Plots must only use numbers present in the experimental log. Include one method overview diagram.
"literature_plan": {{
   "macro_queries": 3-5 short search queries for the broad research context,
   "micro_clusters": [{{"name": "...", "queries": [2-3 short queries]}}] for 3-5 specific methodology clusters
      (closest prior methods, baselines, datasets, metrics),
   "seed_papers": up to 15 exact titles of well-known, real papers that should be cited (baselines, datasets, foundational work)}}
"sections": {{"introduction"|"related_work"|"method"|"experiments"|"conclusion":
   {{"bullets": [content points], "citation_hints": [what kinds of works to cite here]}}}}
{ANTI_LEAK}"""
        plan = ctx.llms["outline"].chat_json(prompt, system="You are an expert ML researcher and paper architect.")
        plan.setdefault("title", "Untitled")
        plan.setdefault("visualization_plan", [])
        plan.setdefault("literature_plan", {})
        plan.setdefault("sections", {})
        plan["visualization_plan"] = plan["visualization_plan"][:n_figs]
        ctx.save_json("outline.json", plan)
        return plan


# ======================================================================== 2
class PlottingAgent:
    """matplotlib code generation + execution + VLM critique loop.

    Free substitute for PaperBanana: an LLM writes plotting code, we run it,
    and a vision model critiques the rendered PNG; repeat until it's good.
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

    def _exec(self, code: str, path: Path, fig_dir: Path) -> str | None:
        path.write_text(code, encoding="utf-8")
        env = {**os.environ, "MPLBACKEND": "Agg"}
        try:
            # -P: don't put the script dir on sys.path (keeps user site-packages, unlike -I)
            p = subprocess.run([sys.executable, "-P", path.name], cwd=fig_dir, capture_output=True,
                               text=True, timeout=120, env=env, errors="replace")
        except subprocess.TimeoutExpired:
            return "Timed out after 120s"
        return None if p.returncode == 0 else (p.stderr or p.stdout)[-2000:]

    def _one(self, ctx: Ctx, spec: dict, fig_dir: Path) -> dict | None:
        """Spec-based path (robust); falls back to free-form code generation."""
        if spec.get("kind") == "custom":
            return self._one_code(ctx, spec, fig_dir)
        try:
            return self._one_spec(ctx, spec, fig_dir)
        except Exception as e:
            ctx.log(f"   [plot] {spec.get('id')}: spec rendering failed ({str(e)[:80]}); trying free-form code")
            return self._one_code(ctx, spec, fig_dir)

    def _ask_spec(self, ctx, spec, feedback="", prev=None):
        is_diag = spec.get("kind") == "diagram"
        schema = ('{"nodes": [{"id": "x", "label": "short text (<=5 words)", "group": "input|model|module|loss|output"}], '
                  '"edges": [["from_id", "to_id", "optional short label"]], "direction": "LR"}'
                  if is_diag else
                  '{"type": "grouped_bar|bar|line|scatter", "categories": ["x-axis groups"], '
                  '"series": {"method or setting name": [one number per category]}, "xlabel": "...", "ylabel": "...", '
                  '"highlight": "name of the proposed method series"}')
        rules = ("Use 4-9 nodes showing the method's forward data flow from left to right: inputs first, then "
                 "components in the order data passes through them, then outputs and losses last. Edges should "
                 "point forward (no cycles); at most one feedback edge (e.g. gradient/loss). Labels must be short "
                 "and descriptive (e.g. 'Top-2 router', not 'router')."
                 if is_diag else
                 "Use grouped_bar to compare methods across benchmarks/categories; use line only when the x-axis is "
                 "numeric or ordered (e.g. number of experts, training steps). Do NOT add aggregate series like "
                 "'Avg' unless it is a category. Copy numbers EXACTLY from the experimental log; never invent numbers.")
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
        fspec, err = None, ""
        for attempt in range(3):
            fspec = self._ask_spec(ctx, spec, feedback=err, prev=fspec if err else None)
            try:
                with _MPL_LOCK:
                    figmod.render(fspec, kind, png, spec.get("aspect_ratio"))
                break
            except Exception as e:
                err = f"Rendering failed: {e}. Follow the schema exactly."
                ctx.log(f"   [plot] {fid}: bad spec (attempt {attempt + 1}): {str(e)[:80]}")
        else:
            raise RuntimeError("could not get a renderable spec")
        critic = ctx.llms.get("vision")
        if critic is not None:
            for _ in range(ctx.cfg.get("plot_critique_rounds", 2)):
                review = self._critique(ctx, critic, spec, png)
                if review is None or review.get("acceptable") or (review.get("score") or 0) >= 8:
                    break
                try:
                    new = self._ask_spec(ctx, spec, "; ".join(map(str, review.get("issues", []))), fspec)
                    with _MPL_LOCK:
                        figmod.render(new, kind, png, spec.get("aspect_ratio"))
                    fspec = new
                except Exception:
                    with _MPL_LOCK:
                        figmod.render(fspec, kind, png, spec.get("aspect_ratio"))
                    break
        (fig_dir / f"{fid}.spec.json").write_text(json.dumps(fspec, indent=2), encoding="utf-8")
        return {"id": fid, "file": png.name, "section": spec.get("section", "experiments"),
                "caption": self._caption(ctx, spec, fspec), "description": spec.get("description")}

    def _critique(self, ctx, critic, spec, png):
        try:
            with _MPL_LOCK:
                prev_png = figmod.preview(png)
            review = critic.chat_json(
                f"You are a strict figure reviewer for a top ML venue. Intended figure: {spec.get('description')}. "
                "Judge the image for correctness, readability, overlapping text, clutter and aesthetics. "
                'Return JSON {"score": 1-10, "acceptable": true/false, "issues": ["..."]}.',
                images=[prev_png], temperature=0.2)
        except Exception as e:  # vision model unavailable -> keep figure
            ctx.log(f"   [plot] critic unavailable: {str(e)[:100]}")
            return None
        ctx.log(f"   [plot] {png.stem}: critic score {review.get('score')} {'OK' if review.get('acceptable') else ''}")
        return review

    def _caption(self, ctx, spec, data) -> str:
        cap = ctx.llms["writer"].chat(
            f"Write a concise, informative LaTeX figure caption (1-3 sentences, no \\caption command, no label) for a "
            f"figure described as: {spec.get('description')}. Data shown: {json.dumps(data)[:1500]}. "
            "State the main takeaway. Escape % as \\%. Output only the caption text.", temperature=0.4)
        return cap.strip().strip('"')

    def _one_code(self, ctx: Ctx, spec: dict, fig_dir: Path) -> dict | None:
        fid = re.sub(r"[^a-zA-Z0-9_]", "_", spec.get("id", "fig"))
        png = f"{fid}.png"
        script = fig_dir / f"{fid}.py"
        coder, critic = ctx.llms["plot"], ctx.llms.get("vision")
        base = f"""Write a complete, standalone Python script using only matplotlib and numpy that draws:
KIND: {spec.get('kind')}
DESCRIPTION: {spec.get('description')}
DATA: {spec.get('data', 'n/a')}
ASPECT RATIO: {spec.get('aspect_ratio', '16:9')}
Requirements: publication quality (readable fonts >= 10pt, colorblind-safe colors, labelled axes with units,
legend if needed, no title text inside the figure, tight layout). For a "diagram", draw boxes and arrows with
matplotlib patches/annotate to show the pipeline. Save with plt.savefig("{png}", dpi=200, bbox_inches="tight") and never call plt.show().
Use only numbers given in DATA or the experimental log below. Output only the code.

EXPERIMENTAL LOG (for reference):
{ctx.exp_log[:6000]}"""
        code, err = "", None
        prompt = base
        for attempt in range(4):
            code = strip_fences(coder.chat(prompt, temperature=0.3))
            err = self._exec(code, script, fig_dir)
            if err is None and (fig_dir / png).exists():
                break
            ctx.log(f"   [plot] {fid}: execution failed (attempt {attempt + 1}), fixing")
            prompt = base + f"\n\nYour previous script:\n{code}\n\nfailed with:\n{err}\nFix it and output the full script."
        else:
            ctx.log(f"   [plot] {fid}: giving up")
            return None

        # ---- VLM critique / redraw loop
        critique = ""
        if critic is not None:
            for _ in range(ctx.cfg.get("plot_critique_rounds", 2)):
                try:
                    review = critic.chat_json(
                        f"You are a strict figure reviewer for a top ML venue. Intended figure: {spec.get('description')}. "
                        "Judge the image for correctness, readability, overlapping text, clutter and aesthetics. "
                        'Return JSON {"score": 1-10, "acceptable": true/false, "issues": ["..."]}.',
                        images=[figmod.preview(fig_dir / png)], temperature=0.2)
                except Exception as e:  # vision model unavailable -> keep figure
                    ctx.log(f"   [plot] critic unavailable: {str(e)[:100]}")
                    break
                critique = "; ".join(review.get("issues", []))
                ctx.log(f"   [plot] {fid}: critic score {review.get('score')} {'OK' if review.get('acceptable') else ''}")
                if review.get("acceptable") or (review.get("score") or 0) >= 8:
                    break
                fix = strip_fences(coder.chat(
                    base + f"\n\nCurrent script:\n{code}\n\nA reviewer looked at the rendered figure and found:\n"
                    f"{critique}\nImprove the script to fix every issue. Output the full script.", temperature=0.3))
                if self._exec(fix, script, fig_dir) is None:
                    code = fix
                else:
                    self._exec(code, script, fig_dir)  # restore last good render
                    break

        caption = ctx.llms["writer"].chat(
            f"Write a concise, informative LaTeX figure caption (1-3 sentences, no \\caption command, no label) for a "
            f"figure described as: {spec.get('description')}. Data shown: {spec.get('data', 'n/a')}. "
            "State the main takeaway. Escape % as \\%. Output only the caption text.", temperature=0.4)
        return {"id": fid, "file": png, "section": spec.get("section", "experiments"),
                "caption": caption.strip().strip('"'), "description": spec.get("description")}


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
        seed_keys = set()
        for p in [p for r in q_res for p in r] + [p for p in s_res if p]:
            if lit.passes_filters(p, cutoff):
                found.setdefault(lit.dedup_key(p), p)
        for p in s_res:
            if p and lit.passes_filters(p, cutoff):
                seed_keys.add(lit.dedup_key(p))
        cands = list(found.values())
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

        intro = self._write(ctx, plan, selected, "introduction")
        related = self._write(ctx, plan, selected, "related_work")
        stats["selected"] = len(selected)
        return {"papers": selected, "introduction": intro, "related_work": related, "stats": stats}

    def _select(self, ctx, cands, seed_keys, k):
        if len(cands) <= k:
            return cands
        seeds = [c for c in cands if lit.dedup_key(c) in seed_keys]
        rest = [c for c in cands if lit.dedup_key(c) not in seed_keys]
        keep_idx: set[int] = set()
        batch = 25
        for start in range(0, len(rest), batch):
            chunk = rest[start:start + batch]
            listing = "\n".join(f"[{i}] {p['title']} ({p.get('year')}): {p['abstract'][:200]}"
                                for i, p in enumerate(chunk))
            try:
                res = ctx.llms["literature"].chat_json(
                    f"{ctx.materials(with_log=False)[:4000]}\n\nCandidate papers:\n{listing}\n\n"
                    'Which candidates are genuinely relevant and worth citing in this paper? '
                    'Return JSON {"relevant": [indices]}.', temperature=0.0)
                keep_idx |= {start + int(i) for i in res.get("relevant", []) if str(i).isdigit() and int(i) < len(chunk)}
            except Exception as e:
                ctx.log(f"   [lit] relevance batch failed: {str(e)[:80]}")
        ranked = sorted((rest[i] for i in keep_idx), key=lambda p: -(p.get("citations") or 0))
        chosen = (seeds + ranked)[:k]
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

    def _write(self, ctx, plan, papers, section):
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
{cites}
{rag.evidence_block(ctx.state.get("rag"), plan.get("title", "") + " " + " ".join(map(str, sec_plan.get("bullets", []))), ctx.cfg)}
Write {what}. Ground every claim about prior work in the citation list. Between the Introduction and Related Work
together, at least {need} distinct keys should be cited, so cite generously but meaningfully.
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

        for sec in ["method", "experiments", "conclusion"]:
            early = {"method", "introduction"}
            figs = ([f for f in figures if f.get("section") in early] if sec == "method" else
                    [f for f in figures if f.get("section") not in early] if sec == "experiments" else [])
            fig_txt = "\n\n".join(f"Figure fig:{f['id']} (use exactly this block):\n{fig_block(f)}" for f in figs) or "None"
            extra = ("Build LaTeX tables (booktabs: \\toprule/\\midrule/\\bottomrule) with the exact numbers from the "
                     "experimental log; bold the best result. Describe setup, baselines, datasets, metrics, main results "
                     "and ablations, and analyse them." if sec == "experiments" else
                     "Present the method formally with equations where appropriate." if sec == "method" else
                     "Summarise contributions and findings, state limitations and future work. Keep it short.")
            prompt = f"""{ctx.materials(with_log=(sec != 'conclusion'))}
## PAPER TITLE
{plan.get('title')}
## SECTION PLAN for {sec}
{json.dumps(plan.get('sections', {}).get(sec, {}), indent=1)}
## INTRODUCTION (already written, for consistency)
{sections['introduction'][:3000]}
## FIGURES to include in this section (reference with \\ref{{fig:ID}})
{fig_txt}
## CITATION LIST
{cites}
{self._evidence(ctx, plan, sec)}
Write the {sec.upper()} section. {extra}
{LATEX_RULES}
{ANTI_LEAK}"""
            sections[sec] = strip_fences(ctx.llms["writer"].chat(prompt, max_tokens=ctx.cfg.get("section_max_tokens", 4096)))
            ctx.log(f"   [write] {sec}: {len(sections[sec])} chars")
            # make sure figures that belong here actually appear
            for f in figs:
                if f"figures/{f['file']}" not in sections[sec]:
                    sections[sec] += "\n\n" + fig_block(f)

        body = "\n\n".join(sections[s] for s in ["introduction", "method", "experiments", "conclusion"])
        abstract = strip_fences(ctx.llms["writer"].chat(
            f"## PAPER\n{body[:12000]}\n\nWrite the abstract (150-250 words, one paragraph, no citations, "
            f"plain LaTeX text, no \\begin{{abstract}}). Include the key quantitative result.\n{ANTI_LEAK}",
            max_tokens=800))
        return {"abstract": abstract, "sections": sections}


# ======================================================================== 5
REVIEW_AXES = ["soundness", "presentation", "contribution", "clarity", "related_work"]


class Reviewer:
    """AgentReview-style simulated reviewer (free model)."""

    def review(self, ctx: Ctx, tex: str) -> dict:
        axes = ", ".join(f'"{a}": 1-5' for a in REVIEW_AXES)
        reviews = []
        for i in range(ctx.cfg.get("n_reviewers", 1)):
            r = ctx.llms["reviewer"].chat_json(
                f"""You are reviewer #{i + 1} for {ctx.cfg.get('venue', 'a top-tier ML conference')}. Review this paper
critically, as for a real conference. Focus on substance: claims vs evidence, clarity, positioning against related
work, experimental rigour, and writing quality.
## CONFERENCE GUIDELINES
{ctx.guidelines[:2000]}
## PAPER (LaTeX)
{tex[:ctx.cfg.get('review_max_chars', 45000)]}

Return JSON: {{"summary": "...", "strengths": ["..."],
 "weaknesses": [{{"section": "introduction|related_work|method|experiments|conclusion|abstract", "issue": "...", "suggestion": "..."}}],
 "scores": {{{axes}}}, "overall": 1-10, "decision": "accept|reject"}}""",
                system="You are an expert, demanding but fair peer reviewer.", temperature=ctx.cfg.get("review_temperature", 0.3))
            reviews.append(r)
        overall = sum(float(r.get("overall", 0) or 0) for r in reviews) / len(reviews)
        scores = {a: sum(float((r.get("scores") or {}).get(a, 0) or 0) for r in reviews) / len(reviews) for a in REVIEW_AXES}
        weaknesses = [w for r in reviews for w in (r.get("weaknesses") or []) if isinstance(w, dict)]
        return {"overall": round(overall, 2), "scores": scores, "weaknesses": weaknesses, "raw": reviews}


class ContentRefinementAgent:
    """Revise sections to address reviewer weaknesses.

    Acceptance rule from the paper: keep a revision if the overall score rises,
    or if it ties and the net sub-axis change is non-negative; otherwise revert
    to the previous version and stop. Also stops at max iterations.
    """

    def revise(self, ctx: Ctx, draft: dict, review: dict, valid_keys: list[str]) -> dict:
        by_sec: dict[str, list] = {}
        for w in review["weaknesses"]:
            sec = (w.get("section") or "").lower().replace(" ", "_")
            if sec not in draft["sections"] and sec != "abstract":
                sec = "experiments" if "exp" in sec else "method"
            by_sec.setdefault(sec, []).append(w)
        new = {"abstract": draft["abstract"], "sections": dict(draft["sections"])}
        for sec, ws in by_sec.items():
            issues = "\n".join(f"- {w.get('issue')} -> {w.get('suggestion', '')}" for w in ws)
            current = draft["abstract"] if sec == "abstract" else draft["sections"].get(sec, "")
            out = strip_fences(ctx.llms["refiner"].chat(
                f"""{ctx.materials()}
## CURRENT {sec.upper()} (LaTeX)
{current}
## REVIEWER WEAKNESSES FOR THIS SECTION
{issues}
## ALLOWED CITATION KEYS
{', '.join(valid_keys)}
{rag.evidence_block(ctx.state.get("rag"), issues, ctx.cfg)}
Revise the {sec} to address the weaknesses. Keep everything that is good, keep all figures/tables/labels, do not
shorten substantially. If a weakness asks for new experiments or data that are not in the experimental log, do NOT
invent them; instead clarify, scope the claim, or mention it as a limitation.
Return the complete revised {sec}.
{LATEX_RULES}
{ANTI_LEAK}""", max_tokens=ctx.cfg.get("section_max_tokens", 4096)))
            if len(out) > 0.5 * len(current):  # guard against truncated rewrites
                if sec == "abstract":
                    new["abstract"] = out
                else:
                    new["sections"][sec] = out
            ctx.log(f"   [refine] revised {sec} ({len(ws)} issues)")
        return new

    @staticmethod
    def accept(old: dict, new: dict) -> bool:
        if new["overall"] > old["overall"]:
            return True
        if new["overall"] == old["overall"]:
            return sum(new["scores"][a] - old["scores"][a] for a in REVIEW_AXES) >= 0
        return False
