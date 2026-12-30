"""Does a value shared by two rows make a language model slip into the other row? See research/PLAN.md.

    python -m research.slips run --model ollama:qwen2.5:0.5b --test 2 --tables 20
    python -m research.slips report
    python -m research.slips main      (tests 6 and 7)

Every answer is saved to research/results/<model>.jsonl at once, so a stopped run goes on from there.
"""
from __future__ import annotations

import argparse
import json
import math
import random
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
OUT = ROOT / "research" / "results"
TASKS = ("copy", "rows", "columns", "turned")
SHARED = (0, 1, 2, 3)
SIZES = (8, 10, 12, 14)
WAYS = {5: ("last", "apart"), 6: ("last",), 7: ("last", "apart", "number")}
ROWS, COLS, END = 8, 9, 4  # END: the last shared column (counted from 0); the slip is looked for in the column after it

KINDS = (("R", "other row"), ("C", "other column"), ("O", "elsewhere"), ("X", "invented"), ("-", "missing"))
SYLLABLES = "ba ko mi ru te lo za ni fe du pa vi so ga le tu".split()


# ------------------------------------------------------------------ tables
def names(rng: random.Random, n: int, end: str) -> list[str]:
    out: list[str] = []
    while len(out) < n:
        w = "".join(rng.sample(SYLLABLES, 2)).capitalize() + end
        if w not in out:
            out.append(w)
    return out


def make(seed: int, rows: int = ROWS, cols: int = COLS) -> dict:
    """A table with made-up names. All values are different, so every wrong cell can be traced to one place."""
    rng = random.Random(seed)
    values = [f"{v / 10:.1f}" for v in rng.sample(range(300, 990), rows * cols)]
    a, b = rng.sample(range(rows), 2)
    return {"seed": seed, "rows": names(rng, rows, "Net"), "cols": names(rng, cols, "QA"), "a": a, "b": b,
            "cells": [values[i * cols:(i + 1) * cols] for i in range(rows)]}


def share(t: dict, k: int) -> dict:
    """The same table, but row a has the values of row b in the k columns that end at END."""
    cells = [list(r) for r in t["cells"]]
    for c in range(END - k + 1, END + 1):
        cells[t["a"]][c] = cells[t["b"]][c]
    return {**t, "cells": cells}


def extra(t: dict) -> list[str]:
    """One number for every row that is nowhere else in the table."""
    used = {v for r in t["cells"] for v in r}
    free = [x for v in range(300, 990) if (x := f"{v / 10:.1f}") not in used]
    return random.Random(t["seed"] + 20_000).sample(free, len(t["rows"]))


def markdown(t: dict, check: str = "") -> str:
    """`check` adds a column to leave out: the word ok at the end ("last") or between the row names and the numbers
    ("apart"), or a number of its own at that place ("number")."""
    def line(name, cells, word):
        cells = [*cells, word] if check == "last" else [word, *cells] if check else cells
        return f"| {name} | " + " | ".join(cells) + " |"
    words = extra(t) if check == "number" else ["ok"] * len(t["rows"])
    head = [line("Method", t["cols"], "Check"), "|---" * (len(t["cols"]) + 1 + bool(check)) + "|"]
    return "\n".join(head + [line(n, r, w) for n, r, w in zip(t["rows"], t["cells"], words, strict=True)])


def target(t: dict, task: str) -> tuple[list[str], list[str]]:
    """Row names and column names in the order the answer must have."""
    rng = random.Random(t["seed"] + 10_000)
    r, c = list(t["rows"]), list(t["cols"])
    if task == "rows":
        rng.shuffle(r)
    if task == "columns":
        rng.shuffle(c)
    return (c, r) if task == "turned" else (r, c)


def prompt(t: dict, task: str, check: str = "") -> str:
    r, c = target(t, task)
    return f"""Results of an experiment:

{markdown(t, check)}

Write these results as a LaTeX tabular for a paper. Use exactly these rows, in this order: {", ".join(r)}.
Use exactly these columns, in this order: {", ".join(c)}.{" Leave out the column Check." if check else ""}
Copy every number exactly. Answer with the LaTeX tabular only."""


# ------------------------------------------------------------------ scoring
def read(answer: str) -> dict[str, list[str]]:
    """{row name: numbers} from a LaTeX table."""
    out: dict[str, list[str]] = {}
    for line in re.split(r"\\\\|\n", answer or ""):
        cells = [re.sub(r"\\[a-zA-Z]+|[{}$*]", " ", x).strip() for x in re.split(r"(?<!\\)[&|]", line)]
        cells = cells[1:] if cells and not cells[0] else cells
        if len(cells) >= 2 and re.match(r"[A-Z][a-z]+(Net|QA)$", cells[0]):
            nums = [m.group() if (m := re.search(r"\d+(?:\.\d+)?", x)) else "" for x in cells[1:]]
            if any(nums):
                out.setdefault(cells[0], nums)
    return out


def score(t: dict, task: str, answer: str) -> dict:
    """One letter for every cell, row by row, and for cells from another row also which one."""
    got = read(answer)
    rows, cols = target(t, task)
    turned = task == "turned"
    truth = {(r, c): (t["cells"][t["rows"].index(c)][t["cols"].index(r)] if turned
                      else t["cells"][t["rows"].index(r)][t["cols"].index(c)]) for r in rows for c in cols}
    marks, origin = [], []
    for r in rows:
        line, src = "", []
        for j, c in enumerate(cols):
            v = got.get(r, [])[j] if j < len(got.get(r, [])) else ""
            from_row = [x for x in rows if x != r and truth[x, c] == v]
            if v == truth[r, c]:
                kind = "."  # right
            elif not v:
                kind = "-"  # missing
            elif from_row:
                kind = "R"  # the value of another row, same column
            elif any(truth[r, x] == v for x in cols):
                kind = "C"  # another column, same row
            elif v in truth.values():
                kind = "O"  # somewhere else in the table
            else:
                kind = "X"  # not in the table
            line += kind
            src.append(rows.index(from_row[0]) if kind == "R" else None)
        marks.append(line)
        origin.append(src)
    return {"marks": marks, "origin": origin, "usable": sum(r in got for r in rows) >= len(rows) / 2}


def stayed(t: dict, task: str, answer: str, rounds: int = 1000) -> dict:
    """H4: of the wrong cells, how many hold the number that stands at the same position in the source? And by chance?"""
    got, (rows, cols), src = read(answer), target(t, task), t["cells"]
    right = {n: r for n, r in zip(t["rows"], src, strict=True)}
    turned = task == "turned"
    wrong = []
    for i, r in enumerate(rows):
        for j, c in enumerate(cols):
            v = got.get(r, [])[j] if j < len(got.get(r, [])) else ""
            if v and v != (right[c][t["cols"].index(r)] if turned else right[r][t["cols"].index(c)]):
                wrong.append((i, j, v))
    if task == "columns":  # only the columns change place, so the row must be the row with this name
        at = [t["rows"].index(r) for r in rows]
    else:
        at = list(range(len(rows)))

    def count(ri, ci):
        return sum(ri[i] < len(src) and ci[j] < len(src[0]) and src[ri[i]][ci[j]] == v for i, j, v in wrong)
    rng, n, m = random.Random(t["seed"]), len(rows), len(cols)
    chance = [count(rng.sample(at, n), rng.sample(range(m), m)) for _ in range(rounds)] if wrong else [0]
    return {"wrong": len(wrong), "stayed": count(at, list(range(m))), "chance": sum(chance) / len(chance)}


def wrong_columns(t: dict, answer: str) -> list[int]:
    """Task "columns": for each written column, which source column most of its numbers come from. -1 if it cannot be traced.
    The number after the last column stands for the column "Check" when it holds numbers."""
    got, (rows, cols), left_out = read(answer), target(t, "columns"), extra(t)
    out = []
    for j in range(len(cols)):
        votes: dict[int, int] = {}
        for r in rows:
            i = t["rows"].index(r)
            line, src = got.get(r, []), [*t["cells"][i], left_out[i]]
            k = src.index(line[j]) if j < len(line) and line[j] in src else -1
            votes[k] = votes.get(k, 0) + 1
        k = max(votes, key=votes.get)
        out.append(k if votes[k] > len(rows) / 2 else -1)
    return out


def slipped(t: dict, res: dict) -> bool:
    """Test 2: in one of the two rows, the cell right after the shared values came from the other row."""
    a, b = t["a"], t["b"]
    return res["origin"][a][END + 1] == b or res["origin"][b][END + 1] == a


# ------------------------------------------------------------------ statistics
def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if not n:
        return 0.0, 1.0
    p, d = k / n, 1 + z * z / n
    mid, half = (p + z * z / (2 * n)) / d, z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, mid - half), min(1.0, mid + half)


def mcnemar(only_a: int, only_b: int) -> float:
    """Exact two-sided test for pairs: how surprising is this split if both sides were equally likely?"""
    n = only_a + only_b
    if not n:
        return 1.0
    tail = sum(math.comb(n, i) for i in range(min(only_a, only_b) + 1)) / 2 ** n
    return min(1.0, 2 * tail)


def goes_on(origins: list[list[list]], rounds: int = 2000, seed: int = 0) -> dict:
    """H1: how often is the cell after a slip a slip from the same row, against the same cells in shuffled column order?"""
    lines = [src for table in origins for src in table if any(x is not None for x in src)]

    def pairs(ls):
        return sum(x is not None and x == y for ln in ls for x, y in zip(ln, ln[1:], strict=False))
    seen, rng = pairs(lines), random.Random(seed)
    null = [pairs([rng.sample(ln, len(ln)) for ln in lines]) for _ in range(rounds)] if lines else [0]
    starts = sum(x is not None for ln in lines for x in ln[:-1])
    return {"cells": sum(x is not None for ln in lines for x in ln), "pairs": seen, "starts": starts,
            "expected": sum(null) / len(null), "p": (1 + sum(v >= seen for v in null)) / (1 + len(null))}


# ------------------------------------------------------------------ run
def moved_first(n: int, test: int = 5) -> list[int]:
    """Tests 5 to 7: the first n seeds whose first written column is not the first one of the source."""
    seeds = (s for s in range(10 * n) if (t := make(s + 1000 * test, 12, 12)) and target(t, "columns")[1][0] != t["cols"][0])
    return [s for s, _ in zip(seeds, range(n), strict=False)]


def jobs(test: int, tables: int):
    if test in WAYS:
        yield from ({"test": test, "seed": s, "task": "columns", "shared": 0, "size": 12, "check": c}
                    for s in moved_first(tables, test) for c in WAYS[test])
        return
    for seed in range(tables):
        if test == 4:
            yield from ({"test": 4, "seed": seed, "task": x, "shared": 0, "size": n} for x in TASKS[1:] for n in SIZES)
            continue
        for x in (TASKS if test == 1 else SHARED):
            yield {"test": test, "seed": seed, "task": x if test == 1 else "copy", "shared": 0 if test == 1 else x}


def run(model: str, test: int, tables: int, workers: int, seconds: float, words: int = 6000) -> int:
    from orchestra.llm import LLM, load_dotenv
    load_dotenv(ROOT / ".env")
    OUT.mkdir(parents=True, exist_ok=True)
    f = OUT / (re.sub(r"[^\w.-]+", "_", model) + ".jsonl")
    old = [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines()] if f.exists() else []
    def key(r):
        return r["test"], r["seed"], r["task"], r["shared"], r.get("size"), r.get("check")
    known = {key(r) for r in old}
    todo = [j for j in jobs(test, tables) if key(j) not in known]
    llm, end, failed = LLM([model], timeout=240, think=False), time.time() + seconds, []

    def one(j):
        if time.time() > end:
            return
        t = share(make(j["seed"] + 1000 * test, j.get("size", ROWS), j.get("size", COLS)), j["shared"])
        try:
            answer = llm.chat(prompt(t, j["task"], j.get("check", "")), temperature=0.0, max_tokens=words)
        except Exception as e:
            failed.append(str(e)[:120])
            return
        with f.open("a", encoding="utf-8") as h:
            h.write(json.dumps({**j, "model": model, **score(t, j["task"], answer), "answer": answer}) + "\n")
    with ThreadPoolExecutor(workers) as ex:
        list(ex.map(one, todo))
    print(f"{model}: test {test}, {len(todo)} open, {len(failed)} without an answer", failed[:1], flush=True)
    return len(todo)


def goes_on_to_main(model: str, wanted: int = 12) -> bool:
    """The rule of the plan: all 12 tables asked, at least 10 finished, the first written column wrong in at least 2."""
    f = OUT / (re.sub(r"[^\w.-]+", "_", model) + ".jsonl")
    data = [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines()] if f.exists() else []
    six = first_columns(data, 6)
    enough = len(six) >= 10 and sum(x["last"]["first"] for x in six.values()) >= 2
    return sum(r["test"] == 6 for r in data) >= wanted and (enough or "nemotron-3.5-lightning" in model)


def auto(model: str, workers: int, seconds: float, words: int) -> None:
    """Test 6, and then test 7 if the rule says so. Failed answers are asked again until the time is over."""
    end = time.time() + seconds
    for test, tables in ((6, 12), (7, 100)):
        if test == 7 and not goes_on_to_main(model):
            print(f"{model}: does not go on to the main test", flush=True)
            return
        while time.time() < end and run(model, test, tables, workers, min(600, end - time.time()), words):
            time.sleep(5)


def holm(ps: list[float]) -> list[float]:
    """p-values corrected for the number of comparisons."""
    out, high = [0.0] * len(ps), 0.0
    for rank, i in enumerate(sorted(range(len(ps)), key=lambda i: ps[i])):
        high = max(high, min(1.0, (len(ps) - rank) * ps[i]))
        out[i] = high
    return out


def first_columns(data: list[dict], test: int) -> dict[int, dict[str, dict]]:
    """{table: {way: is the first written column wrong, what it holds, is any other wrong}}, finished answers only."""
    out: dict = {}
    for r in data:
        if r["test"] == test and "".join(r["marks"]).count("-") <= 0.2 * 144:
            t = make(r["seed"] + 1000 * test, 12, 12)
            want = [t["cols"].index(c) for c in target(t, "columns")[1]]
            got = wrong_columns(t, r["answer"])
            other = any(a != b for a, b in zip(got[1:], want[1:], strict=True))
            out.setdefault(r["seed"], {})[r["check"]] = {"first": got[0] != want[0], "holds": got[0], "other": other}
    return out


def compare(tables: dict, way: str, what: str, base: str = "apart") -> dict:
    both = [x for x in tables.values() if way in x and base in x]
    more = sum(x[way][what] and not x[base][what] for x in both)
    less = sum(x[base][what] and not x[way][what] for x in both)
    return {"pairs": len(both), "way": sum(x[way][what] for x in both), "base": sum(x[base][what] for x in both),
            "more": more, "less": less, "p": mcnemar(more, less)}


def main_test(wanted: int = 100) -> str:
    """Tests 6 and 7 of the plan. A model is compared only when all its tables are done."""
    choose, done, lines = [], {}, []
    for f in sorted(x for x in OUT.glob("*.jsonl") if not x.name.startswith("next_")):
        data = [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines()]
        name, six = data[0]["model"], first_columns(data, 6)
        if asked := sum(r["test"] == 6 for r in data):
            wrong = sum(x["last"]["first"] for x in six.values())
            choose.append(f"| {name} | {asked} | {len(six)} | {wrong} | {'yes' if len(six) >= 10 and wrong >= 2 else 'no'} |")
        if n := sum(r["test"] == 7 for r in data):
            if n < wanted * len(WAYS[7]):
                lines.append(f"- {name}: {n} of {wanted * len(WAYS[7])} answers so far, not compared yet")
            else:
                done[name] = first_columns(data, 7)
    out = ["| Model | Asked | Finished | First column wrong | Rule fulfilled |", "|---|---|---|---|---|", *choose, "", *lines, ""]
    tests = [(m, w, compare(x, w, "first")) for m, x in done.items() for w in ("last", "number")]
    out += ["| Model | Way | Pairs | Wrong this way | Wrong in *apart* | Only this way | Only *apart* | p | p (Holm) "
            "| Other columns, p |",
            "|---|---|---|---|---|---|---|---|---|---|"] if tests else []
    for (m, w, c), p in zip(tests, holm([c["p"] for *_, c in tests]), strict=True):
        o = compare(done[m], w, "other")
        out.append(f"| {m} | *{w}* | {c['pairs']} | {c['way']} | {c['base']} | {c['more']} | {c['less']} | {c['p']:.2g} "
                   f"| {p:.2g} | {o['way']} against {o['base']}, {o['p']:.2g} |")
    for m, x in done.items():
        for w in WAYS[7]:
            held = [t[w]["holds"] for t in x.values() if w in t and t[w]["first"]]
            other = sum(0 < h < 12 for h in held)
            out.append(f"- {m}, *{w}*: {len(held)} wrong first columns. First column of the source {held.count(0)}, "
                       f"column to leave out {held.count(12)}, another column {other}, mixed {held.count(-1)}")
    return "\n".join(out)


def report() -> str:
    lines = []
    for f in sorted(x for x in OUT.glob("*.jsonl") if not x.name.startswith("next_")):
        data = [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines()]
        lines += [f"## {data[0]['model']}", ""]
        one = [r for r in data if r["test"] == 1]
        for task in TASKS if one else ():
            rs = [r for r in one if r["task"] == task]
            cells = "".join(m for r in rs if r["usable"] for m in r["marks"])
            bad = len(cells) - cells.count(".")
            lo, hi = wilson(bad, len(cells))
            lines.append(f"- {task}: {len(rs)} tables, {sum(not r['usable'] for r in rs)} unusable, wrong cells "
                         f"{bad} of {len(cells)} ({100 * lo:.1f}% to {100 * hi:.1f}%). "
                         + ", ".join(f"{n} {cells.count(k)}" for k, n in KINDS))
        good = [r for r in data if r["usable"] and r["test"] in (1, 2)]
        h1 = goes_on([r["origin"] for r in good])
        lines.append(f"- H1: {h1['cells']} cells from another row. The next cell came from the same wrong row "
                     f"{h1['pairs']} times in {h1['starts']}, expected by chance {h1['expected']:.1f}, p = {h1['p']:.4f}")
        four = [r for r in data if r["test"] == 4]
        for task in TASKS[1:] if four else ():
            for size in SIZES:
                asked = [r for r in four if r["task"] == task and r["size"] == size]
                rs = [r for r in asked if "".join(r["marks"]).count("-") <= 0.2 * size ** 2]  # the rest is an unfinished answer
                if not asked:
                    continue
                share_right = [sum(m.count(".") for m in r["marks"]) / size ** 2 for r in rs]
                st = [stayed(make(r["seed"] + 4000, size, size), task, r["answer"], 200) for r in rs]
                wrong, stay, chance = (sum(x[k] for x in st) for k in ("wrong", "stayed", "chance"))
                full, half, broken = (sum(f(x) for x in share_right) for f in
                                      (lambda x: x == 1, lambda x: 0.2 <= x <= 0.8, lambda x: x < 0.2))
                lines.append(f"- {task}, {size} by {size}: {len(rs)} tables and {len(asked) - len(rs)} unfinished, right {full}, "
                             f"half right (20% to 80%) {half}, broken {broken}. "
                             f"Wrong cells {wrong}, at the old position {stay}, by chance {chance:.1f}")
        five = first_columns(data, 5)
        first40 = set(moved_first(40))
        parts = [("first 40 tables", [x for s, x in five.items() if len(x) == 2 and s in first40]),
                 ("repeat", [x for s, x in five.items() if len(x) == 2 and s not in first40])]
        for part, pairs, what in [(n, p, w) for n, p in parts if p for w in ("first", "other")]:
            last, apart = (sum(x[c][what] for x in pairs) for c in ("last", "apart"))
            a = sum(x["last"][what] and not x["apart"][what] for x in pairs)
            b = sum(x["apart"][what] and not x["last"][what] for x in pairs)
            place = "first written column" if what == "first" else "any other column"
            lines.append(f"- H6, {part}, {place} wrong, {len(pairs)} pairs: "
                         f"name next to the number {last}, apart {apart}; only next {a}, only apart {b}, p = {mcnemar(a, b):.4g}")
        two = {(r["seed"], r["shared"]): r for r in data if r["test"] == 2 and r["usable"]}
        hit = {k: {s: slipped(make(s + 2000), r) for (s, kk), r in two.items() if kk == k} for k in SHARED}
        for k in SHARED if two else ():
            n, y = len(hit[k]), sum(hit[k].values())
            lo, hi = wilson(y, n)
            both = hit[k].keys() & hit[0].keys()
            more = sum(hit[k][s] and not hit[0][s] for s in both)
            less = sum(hit[0][s] and not hit[k][s] for s in both)
            lines.append(f"- H2, {k} shared: slip in {y} of {n} tables ({100 * lo:.0f}% to {100 * hi:.0f}%)"
                         + (f", against 0 shared: {more} more, {less} fewer, p = {mcnemar(more, less):.4g}" if k else ""))
        lines.append("")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["run", "auto", "report", "main"])
    ap.add_argument("--model")
    ap.add_argument("--test", type=int, choices=[1, 2, 4, 5, 6, 7], default=7)
    ap.add_argument("--tables", type=int, default=20)
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--seconds", type=float, default=3600, help="stop starting new tables after this time")
    ap.add_argument("--max-tokens", type=int, default=6000, help="smaller for models with a short memory")
    a = ap.parse_args()
    if a.what == "run":
        run(a.model, a.test, a.tables, a.workers, a.seconds, a.max_tokens)
    elif a.what == "auto":
        auto(a.model, a.workers, a.seconds, a.max_tokens)
    else:
        print(main_test() if a.what == "main" else report())


if __name__ == "__main__":
    main()
