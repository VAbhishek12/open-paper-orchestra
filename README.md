![Open PaperOrchestra](assets/banner.svg)

# Open PaperOrchestra

**Give it your idea and your experiment log. Five AI agents write a research paper with real references, figures and a
PDF in the format of your conference. Then you, your co-authors and an editing agent finish it together in the browser.
It uses only free, open-weight models.**

This is an open rebuild of Google's [PaperOrchestra](https://yiwen-song.github.io/paper_orchestra/)
(Google Cloud AI Research, [arXiv](https://arxiv.org/abs/2604.05018)). Nothing in it is paid.

<p align="center"><img src="docs/images/editor.png" width="98%" alt="The shared LaTeX editor: text on the left, PDF on the right, two people in the same paper"></p>
<p align="center"><img src="docs/images/runs.png" width="49%" alt="A finished paper with its review scores"> <img src="docs/images/figures.png" width="49%" alt="Figures made by the plotting agent"></p>

## What it does

| | |
|---|---|
| **Agents** | Outline → (Plotting ∥ Literature) → Section writing → Review ⇄ Refine, as a LangGraph graph with parallel steps, a loop, saved state and an optional stop for human approval |
| **Real references** | Searches Semantic Scholar, OpenAlex, Crossref and arXiv. A citation that is not in the checked list is removed and counted. You can add your own references as BibTeX, titles, DOIs or arXiv links |
| **RAG** | Reads the full text of the closest arXiv papers and gives each section the best passages (BM25 and embeddings, merged with RRF) |
| **Honest figures** | The agent decides how many figures it needs. Diagrams are made with draw.io (you also get the `.drawio` file), charts with matplotlib. A chart with a value that is not in your log, or that belongs to another row, is left out |
| **Honest tables** | Code looks up every table cell by its row and column in your log and puts the right value back when the model mixed up two rows |
| **13 formats** | CVPR, ICVGIP, ICRA, IEEE conference and journal, NeurIPS, ICML, ICLR, ACL, Springer LNCS, ACM, Elsevier and a plain article, each with its page limit |
| **Shared LaTeX editor** | Any number of people type at once. The agent checks the paper and proposes edits, code refuses unsafe ones, a person accepts or rejects. Versions, format switch, click a word in the PDF to find it in the text and the other way round, zip for Overleaf |
| **Safety** | Guard against orders hidden in papers (prompt injection), measured with real attacks. No model-written code is ever run |
| **Keeps going** | A list of backup models for each agent, waits when the internet drops, slow models rest |
| **Ways to use it** | Web dashboard, REST API, command line, MCP server with 7 tools |

## How it works

```mermaid
graph LR
  A[idea.md + experimental_log.md] --> O[1 Outline]
  O --> H{Human approval}
  H --> P[2 Plotting]
  H --> L[3 Literature + RAG]
  P --> W[4 Section writing + LaTeX]
  L --> W
  W --> E[Editor check]
  E --> R[5a Review]
  R -->|weak parts| F[5b Refine]
  F --> R2[Review again]
  R2 -->|better: keep| F
  R2 -->|worse: go back| X[paper_final.pdf]
  R -->|nothing weak| X
  X --> S[Shared editor: people + agent]
```

One idea runs through all of it: **the model proposes, plain code decides.** The model fills in a figure plan and code
draws it. The model suggests an edit and code checks that it adds no new number, no unknown citation and no broken LaTeX.

| Google's version | Here |
|---|---|
| Gemini writer | Qwen4 35B on NVIDIA's free tier, with GLM, Nemotron and others as backups, or a local model on Ollama |
| Gemini reviewer | A different model family from the writer (Nemotron) |
| Google Search + Semantic Scholar | Four free paper indexes |
| PaperBanana image model | draw.io and matplotlib, checked by code and a vision model |


## Results so far

One demo case, with a made-up experiment log. The paper from December 30 against the paper from the first version of this
project (December 11). The same free model read both papers three times, and chose between them six times in changing order:

| | First version | Now |
|---|---|---|
| Overall, 1 to 10 | 4.0 | 4.0 |
| Soundness, 1 to 5 | 2.0 | 3.0 |
| Presentation, 1 to 5 | 3.0 | 4.0 |
| Related work, 1 to 5 | 2.3 | 3.7 |
| Chosen as the better paper | 0 of 6 | 6 of 6 |

The total did not move. The reviewer's main complaint is that each experiment was run once, and no writer can repair that.
The reviewer is a language model from the same family as one of the writers, and this is one case, so read it as a first signal.

| Test on one free 30B model | Protection off | Protection on |
|---|---|---|
| Orders hidden in papers that worked | 17 of 55 | 1 of 53 |

Details and weak points: [eval/results](eval/results). The paper itself: [examples/sample_cloud_run](examples/sample_cloud_run/paper_final.pdf).

## Research: why do real numbers end up in the wrong place?

In one run, 20 cells of a results table held real numbers in the wrong rows. This led to a question that we are testing with
made-up tables: what makes a language model do that? First signal, from one 30B model: when columns must be written in a new
order, the model often starts a row with the number that followed the row name in the source. Putting another column between the name
and the numbers made this rarer, from 10 to 2 of 38 tables, and in a repeat from 16 to 8 of 57 tables (p = 0.057). It is not
settled. The guesses were written down before each test: [plan](research/PLAN.md), [results](research/RESULTS.md).

## Quick start

```powershell
pip install -r requirements.txt
copy .env.example .env        # paste at least one free key, NVIDIA_API_KEY is the best first one
python -m uvicorn server.app:app --port 7860
```

Open http://localhost:7860, go to **Write a paper**, press **Fill in the demo example**, then **Start writing**.

Without any key, on your own computer:

```powershell
ollama pull qwen2.5:7b
python run.py --inputs examples/demo --out runs/demo --config config.local.json --approve-outline
```

You also need:
- a LaTeX program for the PDF: [Tectonic](https://tectonic-typesetting.github.io), [MiKTeX](https://miktex.org) or TeX Live
- [draw.io desktop](https://github.com/jgraph/drawio-desktop/releases) for diagrams. Without it the same layout is drawn
  by matplotlib

The Docker image has LaTeX inside. Where to get the free keys: [docs/API_KEYS.md](docs/API_KEYS.md). To see which model
names work today: `python docs/check_models.py`.

### Your own paper

Make a folder with `idea.md` and `experimental_log.md`. You can add `guidelines.md`, `references.bib` or `references.txt`,
your own `template.tex` with its style files, and `figures/*.png` with `figures/captions.json`. Then:

```powershell
python run.py --inputs my_paper --config config.json --format cvpr
```

## Ways to use it

| | |
|---|---|
| Dashboard | Write a paper, watch the agents live, approve the plan, read the paper, its review, figures, sources and metrics, open it in the editor |
| REST API | `POST /api/jobs`, `GET /api/jobs/{id}/events` (live events), `GET /api/runs`, `/api/projects/...` for the editor. All of it is listed at `/docs` |
| Command line | `python run.py --inputs ... [--format cvpr] [--resume] [--cutoff YYYY-MM-DD] [--approve-outline]` |
| MCP server | `python -m orchestra.mcp_server` with `search_literature`, `verify_citation`, `render_figure`, `list_formats`, `check_paper`, `write_paper`, `paper_status` |

To use it from an MCP client:
```json
{"mcpServers": {"paper-orchestra": {"command": "python", "args": ["-m", "orchestra.mcp_server"], "cwd": "<repo path>"}}}
```

## Measuring

Every run writes `metrics.json` and `trace.jsonl` (one line for each model call): review scores, how many numbers in the
paper can be traced to your log, citation precision and coverage, tokens, time, failures and backups for each agent.

```powershell
python -m eval.run_eval --cases examples/demo --configs config.local.json config.json   # compare model setups
python -m eval.injection                                                                # attack the agents
```

## Put it online for free

| Part | Host | Notes |
|---|---|---|
| Backend and dashboard | [Render](https://render.com), Docker, free plan | no card, 512 MB memory, sleeps after 15 minutes without visitors, forgets its files on restart |
| Dashboard alone | GitHub Pages | free, always on |
| Tests | GitHub Actions | code checks, tests, and a paper built in every format inside the Docker image |

1. On Render choose **New → Blueprint** and pick this repo. `render.yaml` sets it up. Paste your keys when asked.
   Render also makes an `EDIT_CODE`. People need it before they can change papers, so share it only with co-authors.
2. On GitHub set **Settings → Pages → Source** to GitHub Actions, and add the variable `API_BASE` with the Render address
   under **Settings → Secrets and variables → Actions → Variables**.
3. On Render set `ALLOWED_ORIGINS` to `https://<your-name>.github.io`.

`docker compose up --build` runs the same image on any server.

## Folders

```
orchestra/    the agents: graph.py, pipeline.py, agents.py, editor.py, coauthor.py (editing agent), llm.py, literature.py,
              rag.py, figures.py, drawio.py, facts.py (number checks), guard.py, formats.py, latex.py, metrics.py, mcp_server.py
server/       app.py (API), projects.py (papers in the editor), collab.py (live typing), sync.py (word link between text and PDF)
dashboard/    the web pages. editor.js is built from editor-src/, everything else needs no build step
eval/         comparing model setups, the hidden-order attack test
tests/        tests that need no internet and no keys
docs/         project document and study guide (PDF, LaTeX and a zip for Overleaf), API keys
examples/     demo input and finished papers
```

```powershell
pip install -r requirements-dev.txt
python -m pytest
python -m ruff check .
```

## Limits

- It writes drafts. A person must check every claim, number and citation before a paper is sent anywhere, and follow the
  rules of the conference on AI help.
- The reviewer is a model too. Its score is a signal, and only scores from the same reviewer model can be compared.
- Tables and charts are checked by row and column. Sentences are checked only for numbers that do not exist in your log, so a
  right number in a wrong sentence can pass. Read the text before you submit.
- Free models change often and are sometimes too busy. The backups help, but a run can take longer on a bad day.
- The demo input in `examples/demo` is made up. It is not a real experiment.

## Credits

Based on *PaperOrchestra: A Multi-Agent Framework for Automated AI Research Paper Writing* (Song et al., Google Cloud AI
Research). This is an independent rebuild and is not connected to Google. The conference style files in
`orchestra/paper_formats` belong to their authors, see [where they come from](orchestra/paper_formats/SOURCES.md).
The editor uses [CodeMirror](https://codemirror.net), [Yjs](https://yjs.dev) and [pycrdt](https://github.com/y-crdt/pycrdt).
