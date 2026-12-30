"""Test 3 of research/PLAN.md: after a correct beginning, does a value shared with another row pull the model into that row?

    python -m research.nextnumber run --model qwen2.5:0.5b --tables 40
    python -m research.nextnumber report

Uses a local model on Ollama, which gives the probability of every next token. No model judges anything.
"""
from __future__ import annotations

import argparse
import json
import random
import re
import statistics as st
import time

import requests

from research.slips import COLS, END, OUT, ROWS, make, mcnemar, prompt, wilson

CONDITIONS = ("0", "1", "2", "3", "mixed")
URL = "http://localhost:11434/api/generate"
CHAT = "<|im_start|>system\nYou are a helpful assistant.<|im_end|>\n<|im_start|>user\n{}<|im_end|>\n<|im_start|>assistant\n"


def table(seed: int) -> dict:
    """A table where the right next number and the one of the other row start with different digits."""
    for extra in range(1000):
        t = make(3_000_000 + seed * 1000 + extra)
        right, other = (t["cells"][t[r]][END + 1] for r in "ab")
        if right[0] != other[0]:
            return {**t, "seed": seed}
    raise RuntimeError("no table found")


def condition(t: dict, name: str) -> dict:
    """Row a gets values of row b in the columns before the asked one. "mixed": three values, each from a different row."""
    cells = [list(r) for r in t["cells"]]
    if name == "mixed":
        others = random.Random(t["seed"]).sample([i for i in range(ROWS) if i not in (t["a"], t["b"])], 2)
        for c, r in zip(range(END - 2, END + 1), [*others, t["b"]], strict=True):
            cells[t["a"]][c] = cells[r][c]
    else:
        for c in range(END - int(name) + 1, END + 1):
            cells[t["a"]][c] = cells[t["b"]][c]
    return {**t, "cells": cells}


def beginning(t: dict) -> str:
    """The correct LaTeX answer up to the asked cell."""
    lines = [r"\begin{tabular}{l" + "c" * COLS + "}", r"\hline", "Method & " + " & ".join(t["cols"]) + r" \\", r"\hline"]
    lines += [f"{n} & " + " & ".join(r) + r" \\" for n, r in zip(t["rows"][:t["a"]], t["cells"][:t["a"]], strict=True)]
    return "\n".join([*lines, f"{t['rows'][t['a']]} & " + " & ".join(t["cells"][t["a"]][:END + 1]) + " & "])


def ask(model: str, t: dict) -> dict:
    r = requests.post(URL, timeout=300, json={
        "model": model, "prompt": CHAT.format(prompt(t, "copy")) + beginning(t), "raw": True, "stream": False,
        "logprobs": True, "top_logprobs": 20, "options": {"num_predict": 8, "temperature": 0, "num_ctx": 4096}})
    r.raise_for_status()
    d = r.json()
    right, other = (t["cells"][t[x]][END + 1] for x in "ab")
    wrote = m.group() if (m := re.match(r"\s*(\d+(?:\.\d+)?)", d["response"])) else d["response"][:12]
    wrote = wrote.strip()
    top = next((x["top_logprobs"] for x in d["logprobs"] if x["token"].strip()), [])
    p = {x["token"].strip(): x["logprob"] for x in reversed(top)}
    low = min(p.values(), default=-20.0)  # not in the first 20: at most this likely
    where = [[i, j] for i, row in enumerate(t["cells"]) for j, v in enumerate(row) if v == wrote]
    return {"wrote": wrote, "right": right, "other": other, "gap": p.get(right[0], low) - p.get(other[0], low),
            "p_right": p.get(right[0], low), "found_at": where, "a": t["a"], "b": t["b"]}


def run(model: str, tables: int, seconds: float) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    f = OUT / ("next_" + re.sub(r"[^\w.-]+", "_", model) + ".jsonl")
    old = [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines()] if f.exists() else []
    known, end, n = {(r["seed"], r["condition"]) for r in old}, time.time() + seconds, 0
    with f.open("a", encoding="utf-8") as h:
        for seed in range(tables):
            if time.time() > end:
                break
            for c in CONDITIONS:
                if (seed, c) not in known:
                    row = {"model": model, "seed": seed, "condition": c, **ask(model, condition(table(seed), c))}
                    h.write(json.dumps(row) + "\n")
                    n += 1
            h.flush()
    print(f"{model}: {n} new answers")


def interval(values: list[float], rounds: int = 4000, seed: int = 0) -> tuple[float, float]:
    """95% bootstrap interval of a mean."""
    rng = random.Random(seed)
    means = sorted(st.fmean(rng.choices(values, k=len(values))) for _ in range(rounds))
    return means[int(0.025 * rounds)], means[int(0.975 * rounds)]


def summary(data: list[dict]) -> list[dict]:
    by = {c: {r["seed"]: r for r in data if r["condition"] == c} for c in CONDITIONS}
    out = []
    for c in CONDITIONS:
        both = sorted(by[c].keys() & by["0"].keys())
        if not both:
            continue
        slip = {s: by[c][s]["wrote"] == by[c][s]["other"] for s in both}
        base = {s: by["0"][s]["wrote"] == by["0"][s]["other"] for s in both}
        change = [by[c][s]["gap"] - by["0"][s]["gap"] for s in both]
        out.append({"condition": c, "tables": len(both), "right": sum(by[c][s]["wrote"] == by[c][s]["right"] for s in both),
                    "slips": sum(slip.values()), "slips_ci": wilson(sum(slip.values()), len(both)),
                    "gap": st.fmean(by[c][s]["gap"] for s in both), "change": st.fmean(change), "change_ci": interval(change),
                    "p": mcnemar(sum(slip[s] and not base[s] for s in both), sum(base[s] and not slip[s] for s in both))})
    return out


def report() -> str:
    lines = []
    for f in sorted(OUT.glob("next_*.jsonl")):
        data = [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines()]
        lines += [f"## {data[0]['model']}", "", "| Shared values | Tables | Right | Slip to the other row (95%) | p against 0 "
                  "| Gap in log-probability | Change against 0 (95%) |", "|---|---|---|---|---|---|---|"]
        for r in summary(data):
            (lo, hi), (down, up), first = r["slips_ci"], r["change_ci"], r["condition"] == "0"
            cells = [r["condition"], r["tables"], r["right"], f"{r['slips']} ({100 * lo:.0f}% to {100 * hi:.0f}%)",
                     "" if first else f"{r['p']:.2g}", f"{r['gap']:.2f}",
                     "" if first else f"{r['change']:+.2f} ({down:+.2f} to {up:+.2f})"]
            lines.append("| " + " | ".join(map(str, cells)) + " |")
        lines.append("")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["run", "report"])
    ap.add_argument("--model", default="qwen2.5:0.5b")
    ap.add_argument("--tables", type=int, default=40)
    ap.add_argument("--seconds", type=float, default=3600)
    a = ap.parse_args()
    if a.what == "run":
        run(a.model, a.tables, a.seconds)
    else:
        print(report())


if __name__ == "__main__":
    main()
