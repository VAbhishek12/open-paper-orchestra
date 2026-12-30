"""Check which model names in a config still work with the keys in .env. Never prints key values.

    python scripts/check_models.py                 # the models in config.json
    python scripts/check_models.py my_config.json

For each provider:model it sends one tiny request. OK means the model answered. A 404 or 410 means the name is
retired: replace it. 429 or 503 means busy or out of free quota right now: try again later. Free catalogues change
often, so run this before a demo.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import requests  # noqa: E402

from orchestra.llm import PROVIDERS, _post_json, costs_money, load_dotenv  # noqa: E402

SECRET = re.compile(r"(nvapi-|sk-or-|gsk_|AQ\.|AIza)[A-Za-z0-9_\-.]+")


def clean(text) -> str:
    return SECRET.sub("[key]", str(text)).replace("\n", " ")[:140]


def check(spec: str) -> str:
    provider, _, model = spec.partition(":")
    if provider not in PROVIDERS:
        return "unknown provider"
    base, env = PROVIDERS[provider]
    if costs_money(spec):
        return "refused: this is a paid model"
    if env and not os.environ.get(env):
        return f"skipped: {env} not set"
    headers = {"Authorization": f"Bearer {os.environ[env]}"} if env else {}
    if provider == "ollama":
        base = base.rsplit("/v1", 1)[0] + "/v1"
    try:
        r = _post_json(f"{base.rstrip('/')}/chat/completions", headers,
                       {"model": model, "max_tokens": 50, "temperature": 0,
                        "messages": [{"role": "user", "content": "Reply with the word OK."}]}, 50)
    except requests.Timeout:
        return "too slow: no answer in 50 s"
    except requests.RequestException as e:
        return f"network error: {clean(e)}"
    if r.ok:
        return "OK"
    return f"HTTP {r.status_code}: {clean(r.text)}"


def main() -> None:
    load_dotenv(ROOT / ".env")
    cfg_path = ROOT / (sys.argv[1] if len(sys.argv) > 1 else "config.json")
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    specs = sorted({s for chain in cfg["models"].values() for s in chain})
    print(f"Checking {len(specs)} models from {cfg_path.name}\n")

    def one(spec):
        t = time.time()
        res = check(spec)
        print(f"{'OK  ' if res == 'OK' else 'FAIL'}  {spec:58s} {time.time() - t:5.1f}s  "
              f"{'' if res == 'OK' else res}", flush=True)
        return res
    with ThreadPoolExecutor(4) as ex:
        results = dict(zip(specs, ex.map(one, specs), strict=True))
    print("\nPer role (first working model is the one that will be used):")
    for role, chain in cfg["models"].items():
        first = next((s for s in chain if results.get(s) == "OK"), None)
        print(f"  {role:10s} {first or 'NONE WORKING - fix this chain'}")


if __name__ == "__main__":
    main()
