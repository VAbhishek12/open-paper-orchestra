# ruff: noqa: E501
"""Is the new paper better than the old one? The same reviewer model reads both, several times.

    python -m eval.compare runs/old runs/new --rounds 3

Two questions are asked: a score for each paper alone, and a choice between the two with the order swapped half of the time,
because models like the first text more. Only answers of one model are counted, since two reviewers cannot be compared.
Results are written to eval/results/compare.json and compare.md.
"""
from __future__ import annotations

import argparse
import json
import statistics as st
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from orchestra.agents import REVIEW_AXES, Ctx, Reviewer, better_of  # noqa: E402
from orchestra.llm import LLM, load_dotenv  # noqa: E402

LOG = ROOT / "examples" / "demo" / "experimental_log.md"


def body(folder: Path) -> str:
    return (folder / "paper_final.tex").read_text(encoding="utf-8").split(r"\begin{document}")[-1]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("old", type=Path)
    ap.add_argument("new", type=Path)
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--votes", type=int, default=6)
    ap.add_argument("--model", help="provider:model, default is the first reviewer in config.json")
    a = ap.parse_args()
    load_dotenv(ROOT / ".env")
    cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    model = a.model or cfg["models"]["reviewer"][0]
    text = {"old": body(a.old), "new": body(a.new)}

    def score(which):
        ctx = Ctx(idea="", exp_log="", template="", guidelines="", out=ROOT, cfg={**cfg, "n_reviewers": 1},
                  llms={"reviewer": LLM([model], timeout=240, role="reviewer")}, log=lambda s: None)
        r = Reviewer().review(ctx, "\\begin{document}" + text[which])
        return which, {"overall": r["overall"], **r["scores"]}

    def vote(i):
        order = ("old", "new") if i % 2 else ("new", "old")
        got = better_of(LLM([model], timeout=240, role="reviewer"), LOG.read_text(encoding="utf-8"), text[order[0]], text[order[1]])
        return order[0] if got == "first" else order[1]

    def safe(job):
        try:
            return job[0](job[1])
        except Exception as e:
            print("no answer:", str(e)[:160])

    with ThreadPoolExecutor(4) as ex:
        got = list(ex.map(safe, [(score, w) for _ in range(a.rounds) for w in text] + [(vote, i) for i in range(a.votes)]))
    scores = {w: [g[1] for g in got if isinstance(g, tuple) and g[0] == w] for w in text}
    votes = [g for g in got if isinstance(g, str)]
    lines = ["# Old paper against new paper", "", f"{time.strftime('%d %B %Y')}, reviewer {model}. Old: {a.old.name}, new: {a.new.name}.",
             "", "| | Old | New |", "|---|---|---|"]
    for k in ("overall", *REVIEW_AXES):
        cells = [f"{st.mean(s[k] for s in scores[w]):.1f} ({', '.join(f'{s[k]:g}' for s in scores[w])})" if scores[w] else "no answer"
                 for w in ("old", "new")]
        lines.append(f"| {'Overall, 1 to 10' if k == 'overall' else k.replace('_', ' ').capitalize() + ', 1 to 5'} | {cells[0]} | {cells[1]} |")
    lines.append(f"| Chosen as the better paper | {votes.count('old')} of {len(votes)} | {votes.count('new')} of {len(votes)} |")
    out = ROOT / "eval" / "results"
    out.mkdir(parents=True, exist_ok=True)
    (out / "compare.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (out / "compare.json").write_text(json.dumps({"date": time.strftime("%Y-%m-%d"), "model": model, "scores": scores, "votes": votes},
                                                 indent=1), encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
