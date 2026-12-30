# Free API keys: what to get and where to put them

Everything here is free, and every model used by default has open weights. You don't need every key. The NVIDIA key
alone runs everything. More keys give the system backups when one provider is slow or out of free quota.

| Priority | Provider | Used for | Get it at | Goes in `.env` as |
|---|---|---|---|---|
| 1 (must) | NVIDIA NIM | every role: planner, writer and editor (Qwen4 35B), reviewer (Nemotron 3.5 Super VL), source picking (Nemotron 3.5 Lightning) | https://build.nvidia.com, sign in, "Get API Key" | `NVIDIA_API_KEY` |
| 2 (good) | OpenRouter | backups with names ending in `:free` (GLM, Nemotron, Gemma). The code refuses paid names | https://openrouter.ai/keys | `OPENROUTER_API_KEY` |
| 3 (good) | Groq | looks at the figures (Qwen3.8 27B) and is a very fast backup for short jobs (gpt-oss-120b); its free limit is too small for a whole paper; blocked on some networks | https://console.groq.com/keys | `GROQ_API_KEY` |
| 4 (nice) | Semantic Scholar | paper search with fewer rate-limit errors | https://www.semanticscholar.org/product/api (form, takes a few days) | `SEMANTIC_SCHOLAR_API_KEY` |
| 5 (nice) | Cerebras | another fast backup, not in the default lists | https://cloud.cerebras.ai | `CEREBRAS_API_KEY` |
| - | Google AI Studio | supported but not used by default, because Gemini is a closed model | https://aistudio.google.com/apikey | `GEMINI_API_KEY` |
| - | OpenAlex | paper search. Works without a key, but then everybody on your network shares a small daily amount | https://openalex.org/settings/api | `OPENALEX_API_KEY` (free, recommended) |
| - | Crossref, arXiv | paper search | no key needed | - |

All models are called over the internet, so the same keys work on your computer and on a host like Render. Nothing has to be
installed for the models.

The search inside papers works by words, and also by meaning when a free embedding model (Nemotron 3.5 Embed) answers. That
model is often out of service. Then the search by words does the job alone.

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
python scripts/check_models.py
```

It sends one tiny request to every model in `config.json` and shows which model each role will use.
A 404 or 410 means the name was retired: pick a current one from the provider's model list and update
`config.json`. A 429 or 503 means busy or out of free quota for now: try again later.
