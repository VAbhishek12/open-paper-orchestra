"""MCP server: exposes the PaperOrchestra agents as tools for Cursor and other MCP clients.

Run:  python -m orchestra.mcp_server          (stdio transport)

Settings of the client, usually a JSON file:
    {"mcpServers": {"paper-orchestra": {"command": "python", "args": ["-m", "orchestra.mcp_server"],
                                         "cwd": "<path to this repo>"}}}
"""
from __future__ import annotations

import json
import re
import tempfile
import threading
import time
from pathlib import Path

try:  # mcp >= 2
    from mcp.server.mcpserver import MCPServer as FastMCP
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP

from . import figures as figmod
from . import formats
from . import literature as lit
from .llm import load_dotenv
from .metrics import run_metrics

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")
mcp = FastMCP("paper-orchestra")
_jobs: dict[str, dict] = {}


@mcp.tool()
def search_literature(query: str, limit: int = 8, cutoff_date: str | None = None) -> list[dict]:
    """Search Semantic Scholar, OpenAlex, Crossref and arXiv for real papers. Returns only papers with an abstract
    (and published before cutoff_date, YYYY-MM-DD, if given), with ready-to-use BibTeX."""
    used: set[str] = set()
    out = []
    for p in lit.search(query, limit):
        if not lit.passes_filters(p, cutoff_date):
            continue
        p["bibkey"] = lit.make_bibkey(p, used)
        out.append({"title": p["title"], "year": p.get("year"), "venue": p.get("venue"),
                    "authors": p.get("authors", [])[:6], "doi": p.get("doi"), "arxiv": p.get("arxiv"),
                    "abstract": p.get("abstract", "")[:600], "source": p.get("source"),
                    "bibtex": lit.to_bibtex(p)})
    return out


@mcp.tool()
def verify_citation(title: str) -> dict:
    """Check that a paper title exists (fuzzy title match >= 70 and an abstract). Use this to catch
    hallucinated references. Returns the matched record or {"verified": false}."""
    p = lit.verify_title(title)
    if not p:
        return {"verified": False, "title": title}
    return {"verified": True, "title": p["title"], "year": p.get("year"), "doi": p.get("doi"),
            "source": p.get("source"), "bibtex": lit.to_bibtex({**p, "bibkey": lit.make_bibkey(p, set())})}


@mcp.tool()
def render_figure(spec: dict, kind: str = "chart", aspect_ratio: str = "16:9") -> str:
    """Render a publication-quality figure from a JSON spec and return the PNG path.
    kind="chart": {"type": "grouped_bar|bar|line|scatter", "categories": [...], "series": {"name": [...]},
                   "xlabel": "...", "ylabel": "...", "highlight": "series name"}
    kind="diagram": {"nodes": [{"id", "label", "group"}], "edges": [["from", "to", "label"]]}"""
    out = Path(tempfile.mkdtemp(prefix="po_fig_")) / ("figure.png")
    try:
        figmod.render(spec, "diagram" if kind == "diagram" else "chart", out, aspect_ratio)
    except Exception as e:
        return f"The figure could not be drawn: {e}. Please send the spec in the form shown in this tool's description."
    return str(out)


@mcp.tool()
def list_formats() -> list[dict]:
    """The conference and journal formats write_paper knows (CVPR, IEEE, ICVGIP, ICRA, NeurIPS and more) with page limits."""
    return [{k: f[k] for k in ("id", "name", "about", "rule", "note")} for f in formats.public()]


@mcp.tool()
def check_paper(tex: str, bibtex: str = "", idea: str = "", experimental_log: str = "", request: str = "") -> dict:
    """Let the editing agent read a LaTeX paper. It returns find-and-replace suggestions that passed the checks in code
    (no unknown citations, no numbers that are not in the log, no broken LaTeX). It changes nothing itself.
    request: what to do; empty means "find mistakes"."""
    from . import coauthor
    from .llm import LLM
    cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    llm = LLM(cfg["models"]["editor"], temperature=0.2, max_tokens=9000, role="editor")
    keys = set(re.findall(r"@\w+\s*\{\s*([^,\s]+)", bibtex))
    return coauthor.suggest(llm, "ask" if request else "check", {"main.tex": tex}, keys, ask=request, idea=idea,
                            log=experimental_log)


@mcp.tool()
def write_paper(idea: str, experimental_log: str, guidelines: str = "", format: str = "", references: str = "") -> dict:
    """Start the full five-agent pipeline (outline, figures, literature, writing, review/refine) in the
    background, on the free API models in config.json. format is an id from list_formats.
    references: papers to cite, as BibTeX or one title, DOI or arXiv link per line. Returns a job id; poll it with
    paper_status."""
    from .pipeline import PaperOrchestra
    cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    if format:
        cfg["format"] = formats.get(format).id
    jid = time.strftime("mcp-%Y%m%d-%H%M%S")
    out = ROOT / "runs" / jid
    out.mkdir(parents=True, exist_ok=True)
    _jobs[jid] = {"status": "running", "out": str(out), "stage": ""}

    def emit(ev):
        if ev["type"] == "stage_start":
            _jobs[jid]["stage"] = ev["stage"]

    def work():
        try:
            PaperOrchestra(cfg, None, out, log=lambda m: None, emit=emit,
                           materials={"idea.md": idea, "experimental_log.md": experimental_log,
                                      "guidelines.md": guidelines, "references.txt": references}).run()
            _jobs[jid]["status"] = "done"
        except Exception as e:
            _jobs[jid].update(status="error", error=str(e)[:500])
    threading.Thread(target=work, daemon=True).start()
    return {"job_id": jid, "output_dir": str(out)}


@mcp.tool()
def paper_status(job_id: str) -> dict:
    """Status of a write_paper job; when done, includes the PDF path and quality metrics."""
    job = _jobs.get(job_id)
    if not job:
        return {"error": "unknown job id"}
    res = dict(job)
    if job["status"] == "done":
        out = Path(job["out"])
        res["pdf"] = str(out / "paper_final.pdf") if (out / "paper_final.pdf").exists() else None
        res["metrics"] = (run_metrics(out).get("quality") or {})
    return res


if __name__ == "__main__":
    mcp.run()
