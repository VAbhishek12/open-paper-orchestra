"""Copy the dashboard into a static folder that any free static host can serve.

    python scripts/build_frontend.py --api https://your-backend.onrender.com --out site

The dashboard then calls that backend. Set ALLOWED_ORIGINS on the backend to the
address of the static site, so the browser lets the two talk to each other.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def build(api: str, out: Path) -> Path:
    api = api.strip().rstrip("/")
    if api and not re.match(r"^https?://[^\s\"'<>]+$", api):
        raise SystemExit(f"--api must be an http(s) address, got: {api!r}")
    if out.exists():
        shutil.rmtree(out)
    static = out / "static"
    static.mkdir(parents=True)
    for f in (ROOT / "dashboard").iterdir():
        if f.is_file() and f.name != "index.html":
            shutil.copy(f, static / f.name)
    shutil.copy(ROOT / "dashboard" / "index.html", out / "index.html")
    (static / "config.js").write_text(f"window.API_BASE = {json.dumps(api)};\n", encoding="utf-8")
    (out / ".nojekyll").write_text("", encoding="utf-8")  # GitHub Pages: serve files as they are
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", required=True, help="backend address, e.g. https://paper-orchestra.onrender.com")
    ap.add_argument("--out", default="site")
    a = ap.parse_args()
    print("built", build(a.api, Path(a.out)))
