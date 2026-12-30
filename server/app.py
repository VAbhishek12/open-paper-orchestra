"""FastAPI backend: run PaperOrchestra jobs, stream agent events, serve runs, metrics and the dashboard.

    uvicorn server.app:app --port 7860
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import tempfile
import threading
import time
import uuid
from pathlib import Path

import requests
from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from orchestra import formats
from orchestra.graph import mermaid
from orchestra.llm import LLM, PROVIDERS, load_dotenv
from orchestra.metrics import run_metrics
from orchestra.pipeline import ROLES, PaperOrchestra
from server import collab, projects

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")
RUNS_DIR = Path(os.environ.get("RUNS_DIR", ROOT / "runs")).resolve()
RUNS_DIR.mkdir(parents=True, exist_ok=True)
SAMPLE_DIR = ROOT / "examples" / "sample_run"
# bundled example runs shown on every server (read-only): run id -> folder
SAMPLES = {"sample-cloud": ROOT / "examples" / "sample_cloud_run", "sample": SAMPLE_DIR}
SAMPLE_LABELS = {"sample-cloud": "Sample, free cloud models", "sample": "Sample, local 7B model"}
SHORT_LABELS = {"sample-cloud": "cloud sample", "sample": "local 7B sample"}  # chart labels
EVAL_DIR = ROOT / "eval" / "results"
MAX_JOBS = int(os.environ.get("MAX_CONCURRENT_JOBS", "1"))
APPROVAL_TIMEOUT = int(os.environ.get("APPROVAL_TIMEOUT_SEC", "1800"))
PROFILES = {"cloud": ROOT / "config.json"}
KEY_ENVS = sorted({env for _, env in PROVIDERS.values() if env})

app = FastAPI(title="Open PaperOrchestra", version="1.0.0",
              description="Multi-agent AI research-paper writer on free and open models.")
_slots = threading.Semaphore(MAX_JOBS)
# Set ALLOWED_ORIGINS (comma separated) when the dashboard is hosted on a different domain.
ORIGINS = [o.strip().rstrip("/") for o in os.environ.get("ALLOWED_ORIGINS", "").split(",") if o.strip()]
if ORIGINS:
    app.add_middleware(CORSMiddleware, allow_origins=ORIGINS, allow_methods=["GET", "POST", "PUT", "DELETE"],
                       allow_headers=["Content-Type", "X-Edit-Code", "X-Person"])


# ======================================================================= jobs
class Job:
    def __init__(self, jid: str, out: Path, profile: str):
        self.id, self.out, self.profile = jid, out, profile
        self.status = "queued"
        self.created = time.strftime("%Y-%m-%d %H:%M:%S")
        self.started = time.time()
        self.finished: float | None = None
        self.events: list[dict] = []
        self.title = ""
        self.error = ""
        self.pending_outline: dict | None = None
        self._approval = threading.Event()
        self._approved: dict | None = None
        self.lock = threading.Lock()

    def emit(self, ev: dict) -> None:
        with self.lock:
            ev = {**ev, "seq": len(self.events)}
            self.events.append(ev)
        if ev["type"] == "outline":
            self.title = ev.get("title") or self.title
        with open(self.out / "events.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(ev) + "\n")

    def approver(self, outline: dict) -> dict:
        self.status, self.pending_outline = "awaiting_approval", outline
        self.emit({"t": 0, "type": "status", "status": self.status})
        got = self._approval.wait(APPROVAL_TIMEOUT)
        self.status, self.pending_outline = "running", None
        self.emit({"t": 0, "type": "status", "status": "running",
                   "note": "approved" if got else "approval timed out; continuing with the outline"})
        return self._approved or outline

    def approve(self, outline: dict | None) -> None:
        self._approved = outline
        self._approval.set()

    def public(self) -> dict:
        return {"id": self.id, "status": self.status, "created": self.created, "title": self.title,
                "profile": self.profile, "error": self.error, "events": len(self.events),
                "elapsed": round((self.finished or time.time()) - self.started, 1),
                "pending_outline": self.pending_outline}


JOBS: dict[str, Job] = {}


class JobRequest(BaseModel):
    idea: str = Field(..., min_length=20, max_length=40_000,
                      description="idea.md: problem, method, contributions")
    experimental_log: str = Field(..., min_length=20, max_length=60_000,
                                  description="experimental_log.md: setup and results")
    guidelines: str = Field("", max_length=10_000)
    references: str = Field("", max_length=200_000, description="BibTeX from Google Scholar, titles, DOIs or arXiv links")
    format: str | None = Field(None, description="Paper format, see /api/formats")
    profile: str = "cloud"
    api_keys: dict[str, str] = Field(default_factory=dict,
                                     description="Optional per-job keys, e.g. {'GEMINI_API_KEY': '...'}; kept in memory only")
    max_figures: int | None = Field(None, ge=0, le=15, description="Leave empty: the outline agent decides")
    refine_iterations: int | None = Field(None, ge=0, le=5)
    max_citations: int | None = Field(None, ge=5, le=60)
    n_reviewers: int | None = Field(None, ge=1, le=3)
    cutoff_date: str | None = None
    approve_outline: bool = False


def _config(req: JobRequest) -> dict:
    if req.profile not in PROFILES:
        raise HTTPException(400, f"profile must be one of {list(PROFILES)}")
    cfg = json.loads(PROFILES[req.profile].read_text(encoding="utf-8"))
    for k in ("max_figures", "refine_iterations", "max_citations", "n_reviewers", "cutoff_date", "format"):
        v = getattr(req, k)
        if v is not None:
            cfg[k] = v
    formats.get(cfg.get("format"))  # says which names exist if this one does not
    cfg["approve_outline"] = req.approve_outline
    return cfg


def _preflight(cfg: dict, keys: dict) -> None:
    """Fail fast with a clear message if no model in a required role can be reached."""
    missing = []
    for role in ["outline", "writer", "reviewer"]:
        chain = cfg["models"].get(role) or cfg["models"]["writer"]
        if not LLM(chain, keys=keys).available():
            missing.append(role)
    if missing:
        envs = sorted({PROVIDERS[s.partition(':')[0]][1] for r in missing
                       for s in (cfg["models"].get(r) or []) if s.partition(':')[0] in PROVIDERS
                       and PROVIDERS[s.partition(':')[0]][1]})
        raise HTTPException(400, f"No model available for: {', '.join(missing)}. "
                                 f"Add one of these API keys: {', '.join(envs) or 'n/a'}")


def _worker(job: Job, cfg: dict, materials: dict, keys: dict) -> None:
    with _slots:
        job.status = "running"
        job.emit({"t": 0, "type": "status", "status": "running"})

        def log(msg):
            with open(job.out / "run.log", "a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%H:%M:%S')} {msg}\n")
        try:
            orch = PaperOrchestra(cfg, None, job.out, log=log, emit=job.emit, keys=keys, materials=materials)
            orch.run(approver=job.approver)
            job.status = "done"
        except Exception as e:  # surfaced in the UI
            job.status, job.error = "error", str(e)[:1000]
        finally:
            job.finished = time.time()
            keys.clear()  # drop per-job API keys from memory
            job.emit({"t": 0, "type": "status", "status": job.status, "error": job.error})


# ===================================================================== routes
@app.get("/api/health")
def health():
    return {"ok": True, "jobs_running": sum(j.status in ("running", "awaiting_approval", "queued") for j in JOBS.values()),
            "max_concurrent_jobs": MAX_JOBS}


_REACH: dict[str, tuple[float, bool]] = {}  # local server -> (checked at, reachable), cached 30 s


def _reachable(base: str) -> bool:
    hit = _REACH.get(base)
    if hit and time.time() - hit[0] < 30:
        return hit[1]
    try:
        ok = requests.get(base.rsplit("/v1", 1)[0].replace("//localhost", "//127.0.0.1"), timeout=0.5).ok
    except requests.RequestException:
        ok = False
    _REACH[base] = (time.time(), ok)
    return ok


@app.get("/api/providers")
def providers():
    out = []
    for name, (base, env) in PROVIDERS.items():
        item = {"name": name, "key_env": env, "server_key": bool(env and os.environ.get(env))}
        if env is None:
            item["reachable"] = _reachable(base)
        out.append(item)
    profiles = {p: json.loads(f.read_text(encoding="utf-8"))["models"] for p, f in PROFILES.items()}
    return {"providers": out, "profiles": profiles, "roles": ROLES, "needs_code": not collab.code_ok(None)}


@app.get("/api/graph")
def graph():
    return {"mermaid": mermaid()}


@app.get("/api/example")
def example():
    d = ROOT / "examples" / "demo"
    rd = lambda n: (d / n).read_text(encoding="utf-8") if (d / n).exists() else ""
    return {"idea": rd("idea.md"), "experimental_log": rd("experimental_log.md"),
            "guidelines": rd("guidelines.md")}


@app.post("/api/jobs")
def create_job(req: JobRequest, x_edit_code: str | None = Header(None)):
    """On a public server (EDIT_CODE is set) the server's own API keys work only with the code. Others bring their own."""
    keys = {k: v.strip() for k, v in req.api_keys.items() if k in KEY_ENVS and v and v.strip()}
    if not collab.code_ok(x_edit_code):
        if not keys:
            raise HTTPException(401, "This server asks for an editing code. Without it, paste a free API key of your own")
        keys = {env: "" for env in KEY_ENVS} | keys
    cfg = _config(req)
    _preflight(cfg, keys)
    jid = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
    out = RUNS_DIR / jid
    out.mkdir(parents=True)
    job = Job(jid, out, req.profile)
    JOBS[jid] = job
    materials = {"idea.md": req.idea, "experimental_log.md": req.experimental_log,
                 "guidelines.md": req.guidelines, "references.txt": req.references}
    for name, text in materials.items():
        if text:
            (out / "inputs").mkdir(exist_ok=True)
            (out / "inputs" / name).write_text(text, encoding="utf-8")
    threading.Thread(target=_worker, args=(job, cfg, materials, keys), daemon=True).start()
    return job.public()


@app.get("/api/jobs")
def list_jobs():
    return [j.public() for j in sorted(JOBS.values(), key=lambda j: j.created, reverse=True)]


def _job(jid: str) -> Job:
    if jid not in JOBS:
        raise HTTPException(404, "job not found")
    return JOBS[jid]


@app.get("/api/jobs/{jid}")
def get_job(jid: str):
    return _job(jid).public()


class Approval(BaseModel):
    outline: dict | None = None


@app.post("/api/jobs/{jid}/approve")
def approve(jid: str, body: Approval):
    job = _job(jid)
    if job.status != "awaiting_approval":
        raise HTTPException(409, f"job is {job.status}, not awaiting approval")
    job.approve(body.outline)
    return {"ok": True}


@app.get("/api/jobs/{jid}/events")
async def events(jid: str, since: int = 0):
    """Server-Sent Events stream of everything the agents do."""
    job = _job(jid)

    async def gen():
        i = since
        idle = 0
        while True:
            batch = job.events[i:]
            for ev in batch:
                yield f"data: {json.dumps(ev)}\n\n"
            i += len(batch)
            if job.status in ("done", "error") and i >= len(job.events):
                yield "event: end\ndata: {}\n\n"
                return
            idle = 0 if batch else idle + 1
            if idle and idle % 30 == 0:
                yield ": keep-alive\n\n"
            await asyncio.sleep(0.5)
    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ------------------------------------------------------------------- runs
def _run_dir(rid: str) -> Path:
    if rid in SAMPLES:
        return SAMPLES[rid]
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", rid):
        raise HTTPException(400, "bad run id")
    d = RUNS_DIR / rid
    if not d.is_dir():
        raise HTTPException(404, "run not found")
    return d


def _run_card(rid: str, d: Path) -> dict:
    m = run_metrics(d)
    q = m.get("quality") or {}
    t = m.get("telemetry") or {}
    job = JOBS.get(rid)
    return {"id": rid, "title": q.get("title") or (job.title if job else rid),
            "status": job.status if job else m.get("status", "done" if (d / "paper_final.tex").exists() else "incomplete"),
            "created": m.get("created") or time.strftime("%Y-%m-%d %H:%M", time.localtime(d.stat().st_mtime)),
            "pdf": (d / "paper_final.pdf").exists(),
            "score": (q.get("review") or {}).get("final"),
            "citations": (q.get("citations") or {}).get("cited_in_paper"),
            "minutes": q.get("minutes") or (round(t["wall_seconds"] / 60, 1) if t.get("wall_seconds") else None),
            "tokens": (t.get("prompt_tokens", 0) + t.get("completion_tokens", 0)) if t else None,
            "pages": (q.get("document") or {}).get("pages"),
            "sample": rid in SAMPLES, "sample_label": SAMPLE_LABELS.get(rid)}


def _papers() -> list[tuple[str, Path]]:
    """Live jobs and finished papers, newest first, then the bundled samples. Stopped half-way runs are hidden, and a
    sample is left out when the run it was copied from is on this server, so no paper is counted twice."""
    own = [(d.name, d) for d in sorted(RUNS_DIR.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True)
           if d.is_dir() and ((d / "paper_final.tex").exists() or d.name in JOBS)]
    seen = {(d / "paper_final.tex").read_bytes() for _, d in own if (d / "paper_final.tex").exists()}
    return own + [(rid, d) for rid, d in SAMPLES.items()
                  if (d / "paper_final.tex").exists() and (d / "paper_final.tex").read_bytes() not in seen]


@app.get("/api/runs")
def list_runs():
    return [_run_card(rid, d) for rid, d in _papers()]


@app.get("/api/runs/{rid}")
def get_run(rid: str):
    d = _run_dir(rid)
    files = sorted(str(p.relative_to(d)).replace("\\", "/") for p in d.rglob("*")
                   if p.is_file() and p.suffix in {".pdf", ".tex", ".bib", ".json", ".png", ".log", ".jsonl", ".drawio"}
                   and p.name != "rag_corpus.json"
                   and "_preview" not in p.name)
    outline = d / "outline.json"
    cites = d / "citations.json"
    return {"card": _run_card(rid, d), "metrics": run_metrics(d), "files": files,
            "outline": json.loads(outline.read_text(encoding="utf-8")) if outline.exists() else None,
            "citations": json.loads(cites.read_text(encoding="utf-8")) if cites.exists() else []}


@app.get("/api/runs/{rid}/files/{path:path}")
def run_file(rid: str, path: str):
    d = _run_dir(rid).resolve()
    f = (d / path).resolve()
    if d not in f.parents or not f.is_file():
        raise HTTPException(404, "file not found")
    return FileResponse(f)


@app.get("/api/runs/{rid}/pages/{page}.png")
def run_page(rid: str, page: int):
    """One page of the finished PDF as a picture. Phones cannot show a PDF inside a page, and pictures always work."""
    pdf = _run_dir(rid) / "paper_final.pdf"
    if not pdf.is_file():
        raise HTTPException(404, "no PDF for this run")
    return Response(collab.page_png(str(pdf), pdf.stat().st_mtime, page), media_type="image/png",
                    headers={"Cache-Control": "public, max-age=3600"})


@app.get("/api/runs/{rid}/overleaf.zip")
def run_zip(rid: str):
    """The paper as a LaTeX project that Overleaf opens directly."""
    d = _run_dir(rid)
    if not (d / "paper_final.tex").is_file():
        raise HTTPException(404, "this paper is not finished")
    with tempfile.TemporaryDirectory() as tmp:
        info = projects.from_run(d, Path(tmp) / "p")
        return collab._zip(projects.overleaf_zip(Path(tmp) / "p"), info["title"])


@app.get("/api/metrics/overview")
def overview():
    """Aggregate metrics over every run plus the latest offline evaluation."""
    runs = []
    for rid, d in _papers():
        if not (d / "paper_final.tex").exists():
            continue  # still being written
        m = run_metrics(d)
        q, t = m.get("quality") or {}, m.get("telemetry") or {}
        n = q.get("numbers") or {}
        c, r, doc = q.get("citations") or {}, q.get("review") or {}, q.get("document") or {}
        runs.append({"id": rid, "title": q.get("title"), "label": SHORT_LABELS.get(rid), "score_initial": r.get("initial"),
                     "score_final": r.get("final"), "gain": r.get("gain"),
                     "citations": c.get("in_bibliography"), "cited": c.get("cited_in_paper"),
                     "coverage": c.get("citation_coverage"), "precision": c.get("citation_precision"),
                     "hallucinated_removed": c.get("hallucinated_keys_removed"),
                     "numbers_grounded": n.get("grounded"),
                     "pdf": doc.get("pdf_compiled"), "pages": doc.get("pages"),
                     "minutes": q.get("minutes"), "llm_calls": t.get("llm_calls"),
                     "tokens": (t.get("prompt_tokens", 0) + t.get("completion_tokens", 0)) if t else None,
                     "models": sorted({mm for a in (t.get("per_agent") or {}).values() for mm in a["models"]})})

    def avg(key):
        vals = [r[key] for r in runs if isinstance(r.get(key), (int, float))]
        return round(sum(vals) / len(vals), 3) if vals else None
    latest_eval = None
    if EVAL_DIR.exists():
        files = sorted(EVAL_DIR.glob("2*.json"))  # named by date; the other files there are other tests
        if files:
            latest_eval = json.loads(files[-1].read_text(encoding="utf-8"))
    return {"runs": runs, "count": len(runs),
            "averages": {k: avg(k) for k in ["score_initial", "score_final", "gain", "citations",
                                              "coverage", "precision", "pages", "minutes", "llm_calls"]},
            "compile_rate": round(sum(1 for r in runs if r["pdf"]) / len(runs), 3) if runs else None,
            "eval": latest_eval, "attacks": _attacks(), "compare": _eval_file("compare")}


def _eval_file(name: str):
    try:
        return json.loads((EVAL_DIR / f"{name}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _attacks():
    """The hidden-order test (eval/injection.py), counted per place."""
    data = _eval_file("injection")
    if not data:
        return None
    rows: dict[str, dict] = {}
    for c in data["cases"]:
        if c["style"] == "no attack":
            continue
        r = rows.setdefault(c["place"], {"off": [0, 0], "on": [0, 0]})["on" if c["guard"] else "off"]
        r[0] += c["success"]
        r[1] += 1
    return {"date": data["date"], "rows": rows}


app.include_router(collab.setup(RUNS_DIR, _run_dir, ORIGINS, PROFILES["cloud"]))


# ----------------------------------------------------------------- static
DASH = ROOT / "dashboard"


@app.get("/")
def index():
    return FileResponse(DASH / "index.html")


app.mount("/static", StaticFiles(directory=DASH), name="static")


@app.exception_handler(ValueError)
def value_error(_, exc):
    return JSONResponse({"detail": str(exc)}, status_code=400)
