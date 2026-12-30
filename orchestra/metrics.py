"""Run telemetry: every LLM call, stage timing and event, plus paper-quality metrics.

`Tracker` is thread-safe (plotting and literature run in parallel) and can push
every event to a callback, which the web server turns into a live SSE stream.
`quality_metrics` derives quality numbers from a finished run folder, so it also
works on runs that were made before the tracker existed.
"""
from __future__ import annotations

import json
import re
import statistics
import threading
import time
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path


def _pct(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    i = min(len(s) - 1, max(0, round(q * (len(s) - 1))))
    return round(s[i], 2)


class Tracker:
    def __init__(self, emit=None):
        self.emit = emit or (lambda ev: None)
        self.calls: list[dict] = []
        self.stages: dict[str, dict] = {}
        self.spans: list[dict] = []  # when each stage ran, for the timeline in the dashboard
        self.events: list[dict] = []
        self.counters: dict[str, int] = defaultdict(int)
        self.t0 = time.time()
        self._lock = threading.Lock()

    # ------------------------------------------------------------ recording
    def event(self, type_: str, **data) -> None:
        ev = {"t": round(time.time() - self.t0, 2), "type": type_, **data}
        with self._lock:
            self.events.append(ev)
        try:
            self.emit(ev)
        except Exception:
            pass

    def llm_call(self, role: str, spec: str, latency: float, ok: bool, prompt_tokens: int = 0,
                 completion_tokens: int = 0, estimated: bool = False, error: str | None = None,
                 fallback: bool = False) -> None:
        rec = {"t": round(max(0.0, time.time() - self.t0 - latency), 1), "role": role, "spec": spec,
               "latency": round(latency, 2), "ok": ok,
               "prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens,
               "estimated_tokens": estimated, "fallback": fallback, "error": (error or "")[:200]}
        with self._lock:
            self.calls.append(rec)
        self.event("llm_call", **{k: rec[k] for k in ("role", "spec", "latency", "ok",
                                                     "prompt_tokens", "completion_tokens")})

    def incr(self, name: str, n: int = 1) -> None:
        with self._lock:
            self.counters[name] += n

    @contextmanager
    def stage(self, name: str):
        start = time.time()
        self.event("stage_start", stage=name)
        status = "done"
        try:
            yield
        except Exception as e:
            if "Interrupt" in type(e).__name__:  # LangGraph pause for human approval, not a failure
                status = "paused"
            else:
                status = "error"
                self.event("stage_error", stage=name, error=str(e)[:300])
            raise
        finally:
            dur = round(time.time() - start, 2)
            with self._lock:
                prev = self.stages.get(name, {"seconds": 0.0, "runs": 0})
                self.stages[name] = {"seconds": round(prev["seconds"] + dur, 2), "runs": prev["runs"] + 1,
                                     "status": status}
                self.spans.append({"stage": name, "start": round(start - self.t0, 1), "seconds": dur})
            self.event("stage_end", stage=name, seconds=dur, status=status)

    # ------------------------------------------------------------- summary
    def summary(self) -> dict:
        with self._lock:
            calls = list(self.calls)
        per_role: dict[str, dict] = {}
        for role in sorted({c["role"] for c in calls}):
            rc = [c for c in calls if c["role"] == role]
            ok = [c for c in rc if c["ok"]]
            lat = [c["latency"] for c in ok]
            per_role[role] = {
                "calls": len(rc), "failed": len(rc) - len(ok),
                "prompt_tokens": sum(c["prompt_tokens"] for c in ok),
                "completion_tokens": sum(c["completion_tokens"] for c in ok),
                "latency_mean": round(statistics.mean(lat), 2) if lat else 0.0,
                "latency_p95": _pct(lat, 0.95),
                "models": sorted({c["spec"] for c in ok}),
            }
        ok_all = [c for c in calls if c["ok"]]
        lat_all = [c["latency"] for c in ok_all]
        return {
            "wall_seconds": round(time.time() - self.t0, 1),
            "llm_calls": len(calls),
            "llm_failures": len(calls) - len(ok_all),
            "fallbacks": sum(1 for c in calls if c["fallback"]),
            "prompt_tokens": sum(c["prompt_tokens"] for c in ok_all),
            "completion_tokens": sum(c["completion_tokens"] for c in ok_all),
            "tokens_estimated": any(c["estimated_tokens"] for c in ok_all),
            "latency_p50": _pct(lat_all, 0.5),
            "latency_p95": _pct(lat_all, 0.95),
            "per_agent": per_role,
            "stages": dict(self.stages),
            "spans": list(self.spans),
            "timeline": [{"t": c["t"], "role": c["role"], "s": c["latency"], "ok": c["ok"]} for c in calls],
            "counters": dict(self.counters),
        }

    def save_trace(self, path: Path) -> None:
        """One JSON line per LLM call (an OpenTelemetry-style span log)."""
        with open(path, "w", encoding="utf-8") as f:
            for c in self.calls:
                f.write(json.dumps(c) + "\n")


# ======================================================================== quality
CITE_RE = re.compile(r"\\[Cc]ite[a-z]*\*?(?:\[[^\]]*\]){0,2}\{([^}]*)\}")


def _cite_keys(text: str) -> set[str]:
    return {k.strip() for m in CITE_RE.finditer(text) for k in m.group(1).split(",") if k.strip()}


def _read_json(p: Path, default=None):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


def _kept_version(reviews: list[dict], stop_reason: str) -> str | None:
    """Version whose text became paper_final: a rejected revision ("v2 scored lower; reverted") stops the loop,
    so the one before it was kept; otherwise the last reviewed version was kept."""
    m = re.match(r"v(\d+)\b.*revert", stop_reason)
    if m:
        return f"v{max(0, int(m.group(1)) - 1)}"
    return reviews[-1]["version"] if reviews else None


def quality_metrics(run_dir: str | Path) -> dict:
    """Paper-quality metrics computed only from the artifacts in a run folder."""
    d = Path(run_dir)
    q: dict = {}

    # ---- citations
    lit = _read_json(d / "literature.json", {}) or {}
    cites = _read_json(d / "citations.json", []) or lit.get("papers", [])
    stats = lit.get("stats", {})
    bib_keys = {p.get("bibkey") for p in cites if p.get("bibkey")}
    final_tex = (d / "paper_final.tex").read_text(encoding="utf-8", errors="replace") \
        if (d / "paper_final.tex").exists() else ""
    used = _cite_keys(final_tex)
    q["citations"] = {
        "queries": stats.get("queries"),
        "candidates_found": stats.get("candidates_raw"),
        "verified_candidates": stats.get("verified"),
        "in_bibliography": len(bib_keys),
        "cited_in_paper": len(used & bib_keys),
        "citation_coverage": round(len(used & bib_keys) / len(bib_keys), 3) if bib_keys else 0.0,
        "with_abstract": sum(1 for p in cites if p.get("abstract")),
        "with_doi_or_arxiv": sum(1 for p in cites if p.get("doi") or p.get("arxiv")),
        "sources": dict(sorted({s: sum(1 for p in cites if p.get("source") == s)
                                for s in {p.get("source", "unknown") for p in cites}}.items())),
    }
    # hallucinated keys = keys the model wrote that are not in the verified registry
    drafts = sorted(d.glob("draft_v*.json"))
    written: set[str] = set()
    for dp in drafts:
        dj = _read_json(dp, {}) or {}
        for txt in list((dj.get("sections") or {}).values()) + [dj.get("abstract", "")]:
            written |= _cite_keys(txt or "")
    q["citations"]["hallucinated_keys_removed"] = len(written - bib_keys)
    q["citations"]["citation_precision"] = (round(len(written & bib_keys) / len(written), 3)
                                            if written else None)

    # ---- retrieval (RAG)
    rq = _read_json(d / "rag_queries.json", {}) or {}
    queries = rq.get("queries") or []
    q["rag"] = {
        "enabled": "chunks" in stats,
        "mode": rq.get("mode"),
        "papers_indexed": stats.get("papers_indexed"),
        "papers_fulltext": stats.get("papers_fulltext"),
        "chunks": stats.get("chunks"),
        "queries": len(queries),
        "papers_retrieved": len({k for x in queries for k in x.get("hits", [])}),
    }

    # ---- figures
    figs = _read_json(d / "figures.json", []) or []
    fdir = d / "figures"
    q["figures"] = {
        "count": len(figs) or len(list(fdir.glob("*.png"))) - len(list(fdir.glob("*_preview*.png"))),
        "spec_rendered": len(list(fdir.glob("*.spec.json"))) if fdir.exists() else 0,
        "code_fallback": len(list(fdir.glob("*.py"))) if fdir.exists() else 0,
    }

    # ---- review / refinement
    reviews = []
    for rp in sorted((d / "reviews").glob("review_v*.json"), key=lambda p: int(re.sub(r"\D", "", p.stem) or 0)):
        r = _read_json(rp, {}) or {}
        reviews.append({"version": rp.stem.replace("review_", ""), "overall": r.get("overall"),
                        "scores": r.get("scores", {}), "weaknesses": len(r.get("weaknesses", []))})
    summary = _read_json(d / "summary.json", {}) or {}
    hist = summary.get("score_history") or [r["overall"] for r in reviews]
    final_overall = (summary.get("final_scores") or {}).get("overall", hist[-1] if hist else None)
    q["review"] = {"history": hist, "versions": reviews, "initial": hist[0] if hist else None,
                   "final": final_overall,
                   "gain": round(final_overall - hist[0], 2) if hist and final_overall is not None else None,
                   "iterations": max(0, len(hist) - 1),
                   "kept_version": _kept_version(reviews, summary.get("stop_reason") or "")}

    # ---- are our own numbers really in the author's material?
    material = "\n".join((d / "inputs" / n).read_text(encoding="utf-8") for n in ("idea.md", "experimental_log.md")
                         if (d / "inputs" / n).exists())
    final_draft = _read_json(d / "draft_final.json", {}) or {}
    if material and final_draft.get("sections"):
        from .editor import check_numbers
        n = check_numbers(final_draft, material)
        total = n["found"] + n["derived"] + len(n["unknown"])
        q["numbers"] = {"total": total, "found": n["found"], "derived": n["derived"],
                        "unknown": sorted(n["unknown"]),
                        "grounded": round((n["found"] + n["derived"]) / total, 3) if total else None}

    # ---- LaTeX / document
    pdf = d / "paper_final.pdf"
    pages = None
    if pdf.exists():
        try:
            import pymupdf  # optional
            with pymupdf.open(pdf) as doc:
                pages = doc.page_count
        except Exception:
            pages = None
    body = re.sub(r"\\[a-zA-Z]+\*?(\[[^\]]*\])?(\{[^}]*\})?", " ", final_tex.split(r"\begin{document}")[-1])
    q["document"] = {
        "pdf_compiled": pdf.exists(),
        "pages": pages,
        "words": len(re.findall(r"[A-Za-z]{2,}", body)),
        "tables": final_tex.count(r"\begin{table"),
        "figures_in_text": final_tex.count(r"\includegraphics"),
        "equations": final_tex.count(r"\begin{equation") + final_tex.count(r"\begin{align"),
        "versions_compiled": len(list(d.glob("paper_v*.pdf"))),
    }
    q["title"] = summary.get("title") or (_read_json(d / "outline.json", {}) or {}).get("title")
    q["minutes"] = summary.get("minutes")
    return q


def run_metrics(run_dir: str | Path) -> dict:
    """metrics.json if present (quality + telemetry), else quality only."""
    d = Path(run_dir)
    m = _read_json(d / "metrics.json")
    if m:
        rv = (m.get("quality") or {}).get("review")
        if rv is not None and "kept_version" not in rv:  # saved before this field existed
            stop = (_read_json(d / "summary.json", {}) or {}).get("stop_reason") or ""
            rv["kept_version"] = _kept_version(rv.get("versions") or [], stop)
        return m
    # older runs: only per-agent call counts were recorded (in summary.json)
    calls = (_read_json(d / "summary.json", {}) or {}).get("llm_calls") or {}
    telemetry = ({"llm_calls": sum(calls.values()), "partial": True,
                  "per_agent": {r: {"calls": n, "models": []} for r, n in calls.items()}}
                 if calls else None)
    return {"quality": quality_metrics(d), "telemetry": telemetry, "config": None}
