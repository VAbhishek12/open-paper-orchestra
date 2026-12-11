# Free API keys: what to get and where to put them

You don't need every key. One good key is enough to run the cloud profile; more keys give
the system backups when one provider is slow or out of free quota.

| Priority | Provider | Used for | Get it at | Goes in `.env` as |
|---|---|---|---|---|
| 1 (must) | Google AI Studio (Gemini) | reviewer, literature filter, figure checker (vision), embeddings for RAG | https://aistudio.google.com/apikey | `GEMINI_API_KEY` |
| 2 (must) | NVIDIA NIM | main writer and planner (Nemotron 3 Ultra), figure specs (MiniMax), backup reviewers | https://build.nvidia.com, sign in, "Get API Key" | `NVIDIA_API_KEY` |
| 3 (good) | OpenRouter | free `:free` models as backups (Nemotron Ultra, Nemotron VL) | https://openrouter.ai/keys | `OPENROUTER_API_KEY` |
| 4 (optional) | Groq | very fast backup; blocked on some networks and regions | https://console.groq.com/keys | `GROQ_API_KEY` |
| 5 (nice) | Semantic Scholar | paper search with fewer rate-limit errors | https://www.semanticscholar.org/product/api (form, takes a few days) | `SEMANTIC_SCHOLAR_API_KEY` |
| 6 (nice) | Cerebras | another fast backup | https://cloud.cerebras.ai | `CEREBRAS_API_KEY` |
| - | OpenAlex | paper search, no key needed | - | `OPENALEX_MAILTO` (any email, optional) |

For hosting you also need free accounts (no keys to paste anywhere):

| Account | Used for |
|---|---|
| GitHub | the code, the tests (GitHub Actions) and the dashboard (GitHub Pages) |
| Render | the backend server (Docker, free plan) |

## How to add the keys

1. Copy `.env.example` to `.env` in the project folder.
2. Paste each key after its `=`, with no quotes and no spaces.
3. Restart the server.

`.env` is in `.gitignore`, so it is never pushed to GitHub. On Render, paste the same keys in
the service's **Environment** page instead.

**Do not paste keys into a chat, an issue, a commit or a screenshot.** If a key leaks,
delete it on the provider's site and make a new one.

## Check that the keys work

```powershell
python docs/check_models.py
```

It sends one tiny request to every model in `config.json` and shows which model each role will use.
A 404 or 410 means the name was retired: pick a current one from the provider's model list and update
`config.json`. A 429 or 503 means busy or out of free quota for now: try again later.
