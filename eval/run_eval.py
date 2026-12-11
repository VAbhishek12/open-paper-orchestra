"""Offline evaluation harness.

Runs the pipeline over evaluation cases x model profiles, then writes a results table
(eval/results/<timestamp>.json + .md) that the dashboard's Metrics page shows.

    # benchmark: every case in examples/ x each config
    python -m eval.run_eval --cases examples/demo --configs config.local.json config.json

    # only aggregate runs that already exist (no LLM calls)
    python -m eval.run_eval --aggregate runs/* examples/sample_run
"""
from __future__ import annotations

import argparse
import glob
import json
import sys
import time
from pathlib import Path

from orchestra.llm import load_dotenv
from orchestra.metrics import run_metrics

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "eval" / "results"

COLUMNS = [
    {"key": "run", "label": "Run"},
    {"key": "case", "label": "Case"},
    {"key": "writer", "label": "Writer model"},
    {"key": "score", "label": "Review v0 → final", "num": True},
    {"key": "citations", "label": "Verified cites", "num": True},
    {"key": "coverage", "label": "Cited in text", "num": True},
    {"key": "precision", "label": "Cite precision", "num": True},
    {"key": "pdf", "label": "PDF", "num": True},
    {"key": "pages", "label": "Pages", "num": True},
    {"key": "minutes", "label": "Minutes", "num": True},
    {"key": "calls", "label": "LLM calls", "num": True},
    {"key": "tokens", "label": "Tokens", "num": True},
]


def row_for(run_dir: Path) -> dict | None:
    if not (run_dir / "paper_final.tex").exists():
        return None
    m = run_metrics(run_dir)
    q, t, cfg = m.get("quality") or {}, m.get("telemetry") or {}, m.get("config") or {}
    c, r, d = q.get("citations") or {}, q.get("review") or {}, q.get("document") or {}
    writer = ((t.get("per_agent") or {}).get("writer") or {}).get("models") or \
        ((cfg.get("models") or {}).get("writer") or ["qwen2.5:7b (ollama)"])[:1]
    pct = lambda v: f"{round(100 * v)}%" if isinstance(v, (int, float)) else "–"
    hist = r.get("history") or []
    return {
        "run": run_dir.name, "case": (cfg.get("_case") or q.get("title") or "")[:40],
        "writer": ", ".join(writer),
        "score": " → ".join(f"{s:g}" for s in hist) if hist else "–",
        "score_initial": r.get("initial"), "score_final": r.get("final"),
        "citations": c.get("in_bibliography"), "coverage": pct(c.get("citation_coverage")),
        "precision": pct(c.get("citation_precision")), "pdf": "yes" if d.get("pdf_compiled") else "no",
        "pages": d.get("pages"), "minutes": q.get("minutes") or (round(t["wall_seconds"] / 60, 1) if t.get("wall_seconds") else None),
        "calls": t.get("llm_calls"),
        "tokens": (t.get("prompt_tokens", 0) + t.get("completion_tokens", 0)) or None if t and not t.get("partial") else None,
    }


def write_results(rows: list[dict], description: str) -> Path:
    RESULTS.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    finals = [r["score_final"] for r in rows if isinstance(r.get("score_final"), (int, float))]
    res = {"created": time.strftime("%Y-%m-%d %H:%M"), "description": description,
           "columns": COLUMNS, "rows": rows,
           "summary": {"runs": len(rows), "mean_final_score": round(sum(finals) / len(finals), 2) if finals else None,
                       "pdf_rate": round(sum(r["pdf"] == "yes" for r in rows) / len(rows), 3) if rows else None}}
    path = RESULTS / f"{stamp}.json"
    path.write_text(json.dumps(res, indent=2), encoding="utf-8")
    md = ["| " + " | ".join(c["label"] for c in COLUMNS) + " |",
          "|" + "|".join("---:" if c.get("num") else "---" for c in COLUMNS) + "|"]
    md += ["| " + " | ".join(str(r.get(c["key"]) if r.get(c["key"]) is not None else "–") for c in COLUMNS) + " |"
           for r in rows]
    (RESULTS / f"{stamp}.md").write_text(f"# Evaluation {res['created']}\n\n{description}\n\n" + "\n".join(md) + "\n",
                                          encoding="utf-8")
    return path


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")  # Windows consoles cannot print every character
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", nargs="*", default=[], help="input folders (idea.md + experimental_log.md)")
    ap.add_argument("--configs", nargs="*", default=["config.local.json"])
    ap.add_argument("--aggregate", nargs="*", default=None, help="existing run folders to tabulate (globs ok)")
    a = ap.parse_args()
    load_dotenv(ROOT / ".env")

    dirs: list[Path] = []
    if a.cases:
        from orchestra.pipeline import PaperOrchestra
        for case in a.cases:
            for cfg_path in a.configs:
                cfg = json.loads(Path(cfg_path).read_text(encoding="utf-8"))
                cfg["_case"] = Path(case).name
                out = ROOT / "runs" / f"eval-{Path(case).name}-{Path(cfg_path).stem}-{time.strftime('%m%d%H%M')}"
                print(f"== {case} x {cfg_path} -> {out}")
                try:
                    PaperOrchestra(cfg, Path(case), out, log=print).run()
                except Exception as e:  # keep evaluating the rest
                    print(f"   failed: {e}")
                dirs.append(out)
    for pattern in a.aggregate or []:
        dirs += [Path(p) for p in glob.glob(pattern)]
    rows = [r for r in (row_for(d) for d in dirs if d.is_dir()) if r]
    if not rows:
        raise SystemExit("no finished runs to evaluate")
    desc = (f"{len(rows)} finished run(s). Review scores come from the built-in LLM reviewer; "
            "citation precision = share of citation keys written by the model that exist in the verified registry.")
    path = write_results(rows, desc)
    print(f"wrote {path} and {path.with_suffix('.md')}")
    print(path.with_suffix(".md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
