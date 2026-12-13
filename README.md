![Open PaperOrchestra](assets/banner.svg)

# Open PaperOrchestra

**A multi-agent system that turns research notes and experiment logs into a compiled LaTeX paper with verified
citations and generated figures, using only free API keys or local models.**

It is an open re-implementation of Google's [PaperOrchestra](https://yiwen-song.github.io/paper_orchestra/)
(Google Cloud AI Research, [arXiv](https://arxiv.org/abs/2604.05018)), built as a **LangGraph** workflow with a
**FastAPI** backend, a live **dashboard**, **RAG over the cited papers**, an **MCP server**, run **metrics and
evaluation**, tests and a Docker image that hosts for free (backend on Render, dashboard on GitHub Pages).

| | |
|---|---|
| Agents | Outline → (Plotting ∥ Literature) → Section writing → Review ⇄ Refine |
| Orchestration | LangGraph `StateGraph`: parallel fan-out/fan-in, conditional loop, checkpoints, human approval (`interrupt`) |
| Models | NVIDIA NIM, Google AI Studio (Gemini), OpenRouter `:free`, Groq, Cerebras, Mistral, Ollama, LM Studio, with a fallback chain per role |
| Grounding | Citations verified on Semantic Scholar / OpenAlex / arXiv; made-up keys removed and counted |
| RAG | Full text of the top cited arXiv papers is chunked and indexed (BM25, plus embeddings when a key is set, merged with RRF); each section gets the best passages as evidence |
| Interfaces | Web dashboard (live SSE), REST API (`/docs`), CLI, MCP tools |
| Metrics | Reviewer scores, citation precision and coverage, compile rate, tokens, latency, cost per agent |

<p align="center"><img src="docs/images/run_metrics.png" width="49%" alt="Run detail: reviewer scores, citation funnel, RAG and the models that answered"> <img src="docs/images/models.png" width="49%" alt="Models page: provider keys and the fallback chain of each agent"></p>

---

## How it works

```mermaid
graph LR
  A[idea.md + experimental_log.md] --> O[1 Outline]
  O --> H{Human approval}
  H --> P[2 Plotting]
  H --> L[3 Literature]
  P --> W[4 Section writing + LaTeX]
  L --> W
  W --> R[5a Review]
  R -->|weaknesses| F[5b Refine]
  F --> R2[Re-review]
  R2 -->|score up or tie| F
  R2 -->|score down: revert| X[paper_final.pdf]
  R -->|no weaknesses| X
```

1. **Outline agent**: title, figure plan (with exact numbers from the log), literature search plan and section plan.
2. **Plotting agent**: the model writes a JSON figure spec (chart or method diagram); built-in matplotlib renderers
   draw it; a free vision model critiques a preview and the spec is revised.
3. **Literature agent**: parallel searches, verification (fuzzy title match ≥ 70, abstract, date cut-off),
   de-duplication, relevance filtering, BibTeX. Then **RAG**: it downloads the full text of the most cited arXiv
   papers, splits it into overlapping chunks and indexes them. Introduction and Related Work are written from the
   retrieved passages, not just from titles.
4. **Section-writing agent**: Method, Experiments (with retrieved evidence about baselines) (tables from your log), Conclusion and Abstract; LaTeX is sanitised,
   repaired and compiled, and compile errors are sent back to the model for that section only.
5. **Content-refinement agent**: a simulated reviewer scores 5 axes; weak sections are revised; a revision is kept
   only if the overall score rises (or ties without losing sub-scores). Otherwise it reverts and stops.

| Original (Google) | Open replacement here |
|---|---|
| Gemini 3.1 Pro writer | Nemotron 3 Ultra (NVIDIA NIM, or OpenRouter free), Gemini 3.5 Flash (AI Studio free tier), Mistral Large, Ollama |
| Reflection / critique | A different model family from the writer (Gemini 3.5 Flash, GLM 5.3, Kimi K3.1) or a local model |
| Google Search + Semantic Scholar | Semantic Scholar API with OpenAlex and arXiv as keyless fallbacks |
| PaperBanana figures | JSON spec → matplotlib renderers + free vision-model critic |
| AgentReview | Built-in multi-axis LLM reviewer |
| LaTeX | TeX Live / MiKTeX (`pdflatex` + `bibtex`) |

## Quick start

```powershell
pip install -r requirements.txt
copy .env.example .env        # paste any free key: GEMINI_API_KEY, NVIDIA_API_KEY, OPENROUTER_API_KEY, GROQ_API_KEY
python -m uvicorn server.app:app --port 7860
```
Open http://localhost:7860, press **Load demo example**, then **Start the agents**.
Check your keys and model names first with `python docs/check_models.py` (see [docs/API_KEYS.md](docs/API_KEYS.md)).

Fully local, no keys needed:
```powershell
ollama pull qwen2.5:7b
python run.py --inputs examples/demo --out runs/demo --config config.local.json --approve-outline
```

You also need a LaTeX engine for PDFs ([MiKTeX](https://miktex.org) or TeX Live). The Docker image already includes one.

**Free keys:** [NVIDIA NIM](https://build.nvidia.com) · [Google AI Studio](https://aistudio.google.com/apikey) ·
[OpenRouter](https://openrouter.ai/keys) · [Groq](https://console.groq.com/keys) ·
[Semantic Scholar](https://www.semanticscholar.org/product/api) (optional, avoids rate limits).

### Your own paper
Make a folder with `idea.md` and `experimental_log.md`. Optional: `guidelines.md`, `template.tex` (plus its
`.sty/.cls/.bst`) and `figures/*.png` with `figures/captions.json`. Then run
`python run.py --inputs <folder> --config config.json`, or paste the text into the dashboard.

## Interfaces

| Interface | How |
|---|---|
| Dashboard | `/`: new paper form, live agent graph and log, outline approval, runs with PDF, metrics charts, figures, citations, models page. A run tab can be linked directly: `#/run/<id>/metrics` |
| REST API | `POST /api/jobs`, `GET /api/jobs/{id}/events` (SSE), `POST /api/jobs/{id}/approve`, `GET /api/runs`, `GET /api/metrics/overview`, `GET /api/providers`. Interactive docs at `/docs` |
| CLI | `python run.py --inputs ... [--resume] [--cutoff YYYY-MM-DD] [--approve-outline]` |
| MCP | `python -m orchestra.mcp_server`. Tools: `search_literature`, `verify_citation`, `render_figure`, `write_paper`, `paper_status` |

Claude Desktop config:
```json
{"mcpServers": {"paper-orchestra": {"command": "python", "args": ["-m", "orchestra.mcp_server"], "cwd": "<repo path>"}}}
```

## Metrics and evaluation

Every run writes `metrics.json` (telemetry plus quality) and `trace.jsonl` (one line per LLM call):

| Metric | Meaning |
|---|---|
| Reviewer score | overall 1–10 and five 1–5 axes per version; gain = final − first |
| Citation precision | share of citation keys the model wrote that exist in the verified registry |
| Citation coverage | share of the bibliography actually cited in the text |
| Compile rate | runs that produced a PDF (after automatic LaTeX repair) |
| Cost and latency | calls, failures, fallbacks, prompt/completion tokens, p50/p95 latency per agent, time per stage |

```powershell
python -m eval.run_eval --cases examples/demo --configs config.local.json config.json   # benchmark models
python -m eval.run_eval --aggregate "runs/*" examples/sample_run                         # tabulate existing runs
```
Results go to `eval/results/` and appear on the dashboard's **Metrics** page.

### Measured runs (same demo idea)

| Run | Writer model | Review score | Verified / cited | Citation precision | Pages | Minutes | LLM calls | Tokens |
|---|---|---|---|---|---|---|---|---|
| [cloud sample](examples/sample_cloud_run) | Nemotron 3 Ultra (NVIDIA, free) | 3.5 → 4.5 → 4.0, kept 4.5 (Gemini reviewer) | 35 / 30 | 100% | 12 | 31.3 | 51 | 195k |
| [local sample](examples/sample_run) | qwen2.5:7b (Ollama) | 7 → 7, kept v0 (7B reviewer) | 20 / 9 | 100% | 7 | 37.8 | 24 | 71k |
| earlier local run, no RAG | qwen2.5:7b (Ollama) | 7 → 7 | 20 / 10 | 92% | 8 | 35.1 | 21 | – |

One run per setup, so these are signals, not a benchmark. Review scores are only comparable within one reviewer
model. In the cloud run 8 of 51 calls failed (dropped connections, busy servers) and retries recovered all of them.

## Deploy for free

| Part | Host | Why |
|---|---|---|
| Backend (FastAPI + agents + LaTeX) | [Render](https://render.com) free web service, Docker | no card needed; 512 MB RAM; sleeps after 15 min idle (first visit then takes about a minute) |
| Dashboard (static HTML/JS) | GitHub Pages | free, always on, same repo |
| Code, tests | GitHub + GitHub Actions | `.github/workflows/ci.yml` runs ruff and pytest on every push |

1. Push the repo to GitHub.
2. Render: **New → Blueprint →** pick the repo. `render.yaml` creates the service; paste your API keys when asked.
   Note the address, e.g. `https://paper-orchestra.onrender.com`. That address alone already serves the full
   dashboard too.
3. GitHub: **Settings → Pages → Source: GitHub Actions**, and **Settings → Secrets and variables → Actions →
   Variables →** `API_BASE` = the Render address. `.github/workflows/pages.yml` publishes the dashboard.
4. Back on Render, set `ALLOWED_ORIGINS` = `https://<your-name>.github.io` so the dashboard may call the backend.

Build the static dashboard by hand: `python deploy/build_frontend.py --api https://... --out site`.
Other options: Google Cloud Run (more power, needs a card), Hugging Face Spaces (Docker Spaces now need a paid
plan), any VPS with `docker compose up --build`. Free hosts wipe the disk on restart, so download finished papers.
See [docs/API_KEYS.md](docs/API_KEYS.md) for the keys.

## Project layout

```
orchestra/        core: graph.py (LangGraph), pipeline.py (nodes), agents.py, llm.py (providers + fallback),
                  literature.py, rag.py (chunking, BM25, embeddings, RRF), figures.py, latex.py,
                  metrics.py (telemetry + quality), mcp_server.py
server/app.py     FastAPI: jobs, SSE, approval, runs, files, metrics
dashboard/        single-page dashboard (no build step), SVG charts
eval/run_eval.py  evaluation harness
deploy/           build_frontend.py (static dashboard for GitHub Pages); render.yaml at the root
tests/            offline tests (pytest)
docs/overleaf/    project documentation + study guide (LaTeX, IEEE format) → also zipped for Overleaf
examples/         demo inputs (synthetic) and two finished runs: sample_run (local 7B) and sample_cloud_run (free cloud models)
```

## Development

```powershell
pip install -r requirements-dev.txt
python -m pytest            # offline, a few seconds
python -m ruff check .
```

## Caveats
- Quality scales with the model: a 7B local model gives a rough draft; the large free cloud models do better.
- Reviewer scores are only comparable when the same reviewer model gave them. The cloud reviewer (Gemini) is much
  stricter than the local 7B reviewer, so a cloud 4.5 and a local 7 do not mean the local paper is better.
- The reviewer is an LLM; treat its scores as a signal.
- Free model catalogues change often. `python docs/check_models.py` shows which names in `config.json` still work
  (all were tested on 2026-12-11).
- This is an **assistive** tool. A person must check every claim, number and citation before submitting anything.
- The demo inputs in `examples/demo` are synthetic.

## Credits
Based on *PaperOrchestra: A Multi-Agent Framework for Automated AI Research Paper Writing* (Song et al., Google
Cloud AI Research). This project is an independent open re-implementation and is not affiliated with Google.
