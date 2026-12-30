#!/usr/bin/env python
"""CLI: python run.py --inputs examples/demo --out runs/demo [--config config.local.json] [--resume]"""
import argparse
import json
import sys
import time
from pathlib import Path

from orchestra.formats import FORMATS
from orchestra.llm import load_dotenv
from orchestra.pipeline import PaperOrchestra


def terminal_approver(outline: dict) -> dict:
    """Human-in-the-loop: show the outline, let the user edit the title or accept."""
    print("\n=== OUTLINE FOR APPROVAL ===")
    print("Title:", outline.get("title"))
    for f in outline.get("visualization_plan", []):
        print(f"  figure [{f.get('kind')}] {f.get('id')}: {f.get('description', '')[:90]}")
    for s, v in outline.get("sections", {}).items():
        print(f"  {s}: {len(v.get('bullets', []))} points")
    ans = input("Press Enter to accept, or type a new title: ").strip()
    return {**outline, "title": ans} if ans else outline


def main():
    ap = argparse.ArgumentParser(description="Open PaperOrchestra - multi-agent paper writer (free/open models)")
    ap.add_argument("--inputs", required=True,
                    help="folder with idea.md, experimental_log.md, [guidelines.md, template.tex, figures/]")
    ap.add_argument("--out", default=None, help="output folder (default runs/<timestamp>)")
    ap.add_argument("--config", default="config.json")
    ap.add_argument("--format", default=None, choices=list(FORMATS), help="paper format (default: the one in the config)")
    ap.add_argument("--resume", action="store_true", help="reuse cached steps from --out")
    ap.add_argument("--cutoff", default=None, help="only cite papers published before YYYY-MM-DD")
    ap.add_argument("--approve-outline", action="store_true", help="pause after the outline for your approval")
    a = ap.parse_args()

    load_dotenv(Path(__file__).parent / ".env")
    cfg = json.loads(Path(a.config).read_text(encoding="utf-8"))
    if a.cutoff:
        cfg["cutoff_date"] = a.cutoff
    if a.format:
        cfg["format"] = a.format
    if a.approve_outline:
        cfg["approve_outline"] = True
    out = Path(a.out or f"runs/{time.strftime('%Y%m%d-%H%M%S')}")
    out.mkdir(parents=True, exist_ok=True)

    def log(msg):
        line = f"{time.strftime('%H:%M:%S')} {msg}"
        print(line, flush=True)
        with open(out / "run.log", "a", encoding="utf-8") as f:
            f.write(line + "\n")

    PaperOrchestra(cfg, Path(a.inputs), out, log=log).run(resume=a.resume, approver=terminal_approver)


if __name__ == "__main__":
    sys.exit(main())
