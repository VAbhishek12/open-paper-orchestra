"""Writes docs/overleaf/results_table.tex from finished runs (python docs/make_results_table.py [run dirs...]).

With no arguments it uses examples/sample_run plus every finished run in runs/.
Give a label with "=": python docs/make_results_table.py examples/sample_run "runs/demo3=earlier run, no RAG"
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from orchestra.metrics import run_metrics  # noqa: E402

CAPTION = (r"\caption{Measured results of finished runs. Review scores list every version; a revision that "
           r"scored lower was rejected and the earlier version kept. Scores from different reviewer models "
           r"are not comparable.}")


def cell(v, fmt="{}"):
    return "--" if v is None else fmt.format(v)


def main(dirs, labels=None):
    labels = labels or {}
    rows, precisions = [], []
    for d in dirs:
        if not (d / "paper_final.tex").exists():
            continue
        m = run_metrics(d)
        q, t = m.get("quality") or {}, m.get("telemetry") or {}
        c, r, doc = q.get("citations") or {}, q.get("review") or {}, q.get("document") or {}
        rag = q.get("rag") or {}
        writer = ((t.get("per_agent") or {}).get("writer") or {}).get("models") or (
            ["x:several free models"] if t.get("note") else ["ollama:qwen2.5:7b"])
        tokens = (t.get("prompt_tokens", 0) + t.get("completion_tokens", 0)) if t and not t.get("partial") else None
        precisions.append(c.get("citation_precision"))
        hist = " $\\rightarrow$ ".join(f"{s:g}" for s in r.get("history") or [])
        if hist and r.get("final") is not None and (r.get("history") or [None])[-1] != r.get("final"):
            hist += f" (kept {r['final']:g})"  # the last revision scored lower and was rejected
        rows.append([
            labels.get(d, "sample run" if d.name == "sample_run" else d.name[:15]).replace("_", "\\_"),
            writer[0].split(":", 1)[-1].replace("_", "\\_"),
            hist or "--",
            cell(c.get("in_bibliography")),
            cell(c.get("cited_in_paper")),
            cell(c.get("citation_precision"), "{:.0%}").replace("%", "\\%"),
            f"{rag['chunks']} ({rag.get('papers_fulltext') or 0})" if rag.get("chunks") else "--",
            "yes" if doc.get("pdf_compiled") else "no",
            cell(doc.get("pages")),
            cell(q.get("minutes") or (round(t["wall_seconds"] / 60, 1) if t.get("wall_seconds") else None)),
            cell(t.get("llm_calls")),
            cell(tokens, "{:,}"),
        ])
    head = ["Run", "Writer model", "Review score", "Verified cites", "Cited", "Cite precision",
            "RAG chunks (full texts)", "PDF", "Pages", "Minutes", "LLM calls", "Tokens"]
    lines = [r"\begin{table}[!htbp]", r"\centering\small", CAPTION,
             r"\label{tab:results}", r"\resizebox{\linewidth}{!}{%", r"\begin{tabular}{llcrrrccrrrr}", r"\toprule",
             " & ".join(rf"\textbf{{{h}}}" for h in head) + r" \\", r"\midrule"]
    lines += [" & ".join(row) + r" \\" for row in rows]
    lines += [r"\bottomrule", r"\end{tabular}}", r"\end{table}"]
    out = ROOT / "docs" / "overleaf" / "results_table.tex"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")

    # headline numbers as macros (used in the study guide's resume entry)
    precs = [p for p in precisions if p is not None]
    prec = f"{round(100 * sum(precs) / len(precs))}\\%" if precs else "most"
    macros = [f"\\newcommand{{\\RESUMEprecision}}{{{prec}}}",
              f"\\newcommand{{\\RESUMEruns}}{{{len(rows)}}}"]
    (ROOT / "docs" / "overleaf" / "metrics_macros.tex").write_text("\n".join(macros) + "\n", encoding="utf-8")
    print(f"wrote {out} with {len(rows)} run(s); citation precision {prec}")


if __name__ == "__main__":
    # each argument is a run folder, optionally with a label: runs/demo3=earlier run
    args, labels = [], {}
    for a in sys.argv[1:]:
        path, _, label = a.partition("=")
        args.append(Path(path))
        if label:
            labels[Path(path)] = label
    if not args:
        args = [ROOT / "examples" / "sample_run"] + sorted(p for p in (ROOT / "runs").iterdir() if p.is_dir())
    main(args, labels)
