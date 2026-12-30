![Open PaperOrchestra](assets/banner.svg)

# Open PaperOrchestra

[![tests](https://github.com/VAbhishek12/open-paper-orchestra/actions/workflows/ci.yml/badge.svg)](https://github.com/VAbhishek12/open-paper-orchestra/actions/workflows/ci.yml)

**[Open the live site](https://paper-orchestra.onrender.com)** · [Read the project document (PDF)](docs/Project_Document.pdf) · [See a finished paper (PDF)](examples/sample_cloud_run/paper_final.pdf)

**You bring an idea and your experiment results. Five AI agents write the research paper: text, figures, real references
and a finished PDF in your conference's format. Then you edit it together with other people in the browser.**

Everything runs on free AI models with open weights, called over the internet. There is no model to install. The live site
sleeps when nobody visits, so the first page can take about a minute.

<p align="center"><img src="docs/images/editor.png" width="98%" alt="The LaTeX editor: text on the left, PDF on the right, two people in the same paper"></p>
<p align="center"><img src="docs/images/runs.png" width="49%" alt="A finished paper in the dashboard"> <img src="docs/images/figures.png" width="49%" alt="Figures made by the plotting agent"></p>

## See an example

**[Open a paper the agents wrote (PDF)](examples/sample_cloud_run/paper_final.pdf)**. The idea and the experiment results
behind it are made up for the demo.

| | |
|---|---|
| **Length** | 11 pages in ICLR format, with 6 figures and 2 tables |
| **References** | 40 cited papers, all found in public paper indexes |
| **Numbers** | All 68 numbers in the text trace back to the experiment results |
| **Safety** | 52 of 53 test attacks, where a paper hides orders for the AI, did not work |

## How it works

```mermaid
graph LR
  A[Your idea and results] --> B[1 Outline agent<br/>plans the paper]
  B --> C[You approve<br/>the plan]
  C --> D[2 Plotting agent<br/>makes the figures]
  C --> E[3 Literature agent<br/>finds real papers]
  D --> F[4 Writing agent<br/>writes the sections]
  E --> F
  F --> G[5 Review agent<br/>scores and improves]
  G --> H[PDF and LaTeX]
  H --> I[Shared editor]
```

The main rule: **the AI proposes, normal code checks.** For example, code looks up every table cell in your results,
removes references that do not exist, and leaves out a chart whose values are not in your results.

## Start it on your computer

You need Python 3.10 or newer, and a LaTeX program for the PDF ([Tectonic](https://tectonic-typesetting.github.io),
[MiKTeX](https://miktex.org) or TeX Live).

```powershell
pip install -r requirements.txt
copy .env.example .env
python -m uvicorn server.app:app --port 7860
```

1. Get a free key from [NVIDIA](https://build.nvidia.com), paste it into the file `.env` after `NVIDIA_API_KEY=`, and
   start the server again. More free keys give you more backup models: [docs/API_KEYS.md](docs/API_KEYS.md).
2. Open http://localhost:7860 and go to **Write a paper**.
3. Press **Fill in the demo example**, then **Start writing**. A paper takes about half an hour or longer, because free
   models are sometimes busy.

With Docker, LaTeX is already inside: `docker compose up --build`.

## What it can do

| | |
|---|---|
| **13 paper formats** | CVPR, ICVGIP, ICRA, IEEE conference and journal, NeurIPS, ICML, ICLR, ACL, Springer LNCS, ACM, Elsevier and a plain article |
| **Real references** | Searches arXiv, Semantic Scholar, OpenAlex and Crossref, and reads the closest papers in full |
| **Figures** | Diagrams with draw.io (or matplotlib when draw.io is not installed), charts with matplotlib |
| **LaTeX editor** | Many people type at once. Click a word in the PDF to find it in the text. Older versions are kept |
| **Sharing** | People come in with your invite link and can read. You decide for each person: may they edit, and may they invite others |
| **Editing agent** | Checks the paper and suggests changes. A person accepts or rejects each one |
| **Overleaf** | Download a zip that Overleaf opens directly |
| **Backup models** | Each agent has a list of models. When one is busy, the next one takes over |

You can use it in four ways: the web dashboard, the REST API (listed at `/docs`), the command line, and as an MCP server.

```powershell
python run.py --inputs examples/demo --out runs/demo --format cvpr      # command line
python -m orchestra.mcp_server                                          # MCP server
```

For your own paper, make a folder with `idea.md` and `experimental_log.md`, like in [examples/demo](examples/demo).

## The study inside

Language models sometimes put a real number into the wrong table cell. Most checks miss it, because the number exists. We ask why,
with made-up tables, guesses written down before the test, and paired statistics. Two models are finished, one more is running:
[results so far](research/RESULTS.md), [plan](research/PLAN.md).

## Put it online for free

1. On [Render](https://render.com) choose **New → Blueprint** and paste the address of this repository under **Public Git Repository**.
   Then paste your free keys. They stay on Render.
2. Open the address Render gives you. The dashboard and the editor are both there.

Render's free plan sleeps after 15 minutes without visitors and forgets its files on a restart, so download the papers you
want to keep. Render also makes an `EDIT_CODE` (see **Environment** there). Without this code, visitors can look at
the examples or write a paper with their own free key, but nobody can use your keys. The editor asks you for it once. People you
invite to a paper do not need it.

## Built with

Python, LangGraph, FastAPI, RAG (keyword search, and search by meaning when a free embedding model answers), MCP, Yjs and
CodeMirror for the live editor, Docker, GitHub Actions.

```
orchestra/    the five agents, the paper search, the figures and the checks
server/       the API and the live editor
dashboard/    the web pages
eval/         tools and results for measuring quality and safety
research/     a small study: why do AI models put a real number into the wrong table cell?
tests/        tests that need no internet and no keys (pip install -r requirements-dev.txt, then python -m pytest)
docs/         project document and how to get free keys
scripts/      small helpers, for example to check which models answer
examples/     demo input and finished papers
```

## Good to know

- It writes drafts. Check every claim, number and reference before you send a paper anywhere, and follow your
  conference's rules on AI help.
- The number checks work best for tables and charts. A correct number in a wrong sentence can still pass.

## Credits

An independent, open rebuild of the idea in *PaperOrchestra: A Multi-Agent Framework for Automated AI Research Paper
Writing* (Song et al., Google Cloud AI Research, [arXiv](https://arxiv.org/abs/2604.05018)). It is not connected to Google.
The conference style files belong to their authors: [where they come from](orchestra/paper_formats/SOURCES.md).
