"""Sums done by plain code, so no model has to do them: how far the new method is ahead of or behind every other row."""
from __future__ import annotations

import re

_NUM = re.compile(r"^[-+]?\d+(?:\.\d+)?%?$")


def tables(log: str) -> list[tuple[list[str], dict[str, list[float | None]]]]:
    """Every Markdown table in the log as (column names, {row name: numbers})."""
    out, block = [], []
    for line in [*(log or "").splitlines(), ""]:
        if line.count("|") >= 2:
            block.append([c.strip().strip("*` ") for c in line.strip().strip("|").split("|")])
            continue
        if len(block) >= 3:
            head, rows = block[0], {}
            for cells in block[1:]:
                if set("".join(cells)) <= set("-: "):
                    continue
                vals = [float(c.rstrip("%")) if _NUM.match(c) else None for c in cells[1:]]
                if any(v is not None for v in vals):
                    rows[cells[0]] = vals
            if len(rows) >= 2:
                out.append((head[1:], rows))
        block = []
    return out


def own_row(rows, idea: str, name: str = "") -> str | None:
    """The row of the new method. None when it is not clear: a wrong guess would turn every gain around."""
    def said(r, text):
        return len(re.findall(rf"(?<![A-Za-z0-9]){re.escape(r)}(?![A-Za-z0-9])", text or "", flags=re.I))
    if name:
        return next((r for r in rows if _norm(r) == _norm(name)), None)
    rows = list(rows)
    ours = [r for r in rows if re.search(r"\b(ours|proposed)\b", r, flags=re.I)]
    if ours:
        return ours[0]
    named = [r for r in rows if re.search(
        rf"\b(?:propose|introduce|present|called?|named)\W+(?:\w+\W+){{0,4}}{re.escape(r)}(?![A-Za-z0-9])", idea or "", re.I)]
    if len(named) == 1:
        return named[0]
    best = max(rows, key=lambda r: said(r, idea))
    return best if said(best, idea) and best == rows[-1] else None


def _norm(t: str) -> str:
    t = re.sub(r"\bft\b", "fine-tuning", t.lower())
    return re.sub(r"[^a-z0-9]", "", t)


def gains(log: str, idea: str, name: str = "") -> dict[str, dict[str, float]]:
    """{other row: {column: new method minus that row}}"""
    out: dict[str, dict[str, float]] = {}
    for cols, rows in tables(log):
        own = own_row(rows, idea, name)
        if not own:
            continue
        for r, vals in rows.items():
            if r != own:
                for c, a, b in zip(cols, rows[own], vals, strict=False):
                    if a is not None and b is not None:
                        out.setdefault(r, {})[c] = round(a - b, 2)
    return out


def gains_block(log: str, idea: str, name: str = "") -> str:
    g = gains(log, idea, name)
    if not g:
        return ""
    lines = [f"over {r}: " + ", ".join(f"{c} {v:+g}" for c, v in cols.items()) for r, cols in g.items()]
    return ("\n## DIFFERENCES, ALREADY CALCULATED (new method minus the other row; copy these, never subtract yourself)\n"
            + "\n".join(lines) + "\n")


def invented_values(spec: dict, material: str) -> list[str]:
    """Plotted values that are nowhere in the author's material. A chart that has any of them is never used."""
    known = {round(float(n), 4) for n in re.findall(r"\d+(?:\.\d+)?", (material or "").replace(",", ""))}
    out = []
    for name, vals in (spec.get("series") or {}).items():
        for v in vals if isinstance(vals, list) else [vals]:
            flat = v if isinstance(v, (list, tuple)) else [v]
            out += [f"{x:g} ({name})" for x in flat if isinstance(x, (int, float)) and round(abs(float(x)), 4) not in known]
    return out


class Lookup:
    """The right value for a row name and a column name, from the tables in the author's log.

    A model can copy only real numbers and still put them in the wrong row. Checking that a number exists is not enough."""

    def __init__(self, log: str):
        self.at: dict[tuple[str, str], set[float]] = {}
        # numbers the log gives in sentences or lists, such as the average on a second model: they may be right as well
        text = "\n".join(x for x in (log or "").splitlines() if x.count("|") < 2)
        self.said = set(re.findall(r"(?<![\w.])\d+(?:\.\d+)?", text))
        for cols, rows in tables(log):
            for r, vals in rows.items():
                for c, v in zip(cols, vals, strict=False):
                    if v is not None and _name(r) and _name(c):
                        self.at.setdefault((_name(r), _name(c)), set()).add(v)

    def right(self, a: str, b: str, written: str) -> float | None:
        """The value to put instead of this one. None when it is fine, or when the log does not settle it: no such pair, the
        pair twice with different values, or the value stands in a sentence of the log and may belong to another table."""
        a, b = _name(a), _name(b)
        found = self.at.get((a, b), set()) | self.at.get((b, a), set())
        if len(found) != 1 or written in self.said:  # as written: 81.0 is not the 81 of "81% of tokens"
            return None
        want = next(iter(found))
        return want if abs(float(written) - want) > 1e-9 else None


def _name(t: str) -> str:
    """A row or column name without LaTeX, citations, units and notes in brackets."""
    t = re.sub(r"\\(?:[Cc]ite[a-z]*|label|ref)\*?(?:\[[^\]]*\])*\{[^}]*\}|\\[a-zA-Z]+\*?|[${}~]", " ", str(t))
    t = _norm(re.sub(r"\([^()]*\)", " ", t))
    same = {"average": "avg", "mean": "avg", "averageaccuracy": "avg", "fullfinetuning": "fullft", "finetuning": "fullft"}
    return same.get(t, t)


def fix_tables(tex: str, log: str) -> tuple[str, list[str]]:
    """Put the author's value into every table cell that has another one for the same row and column."""
    look, notes = Lookup(log), []
    if not look.at:
        return tex, notes

    def table(m):
        lines, head = re.split(r"(\\\\)", m.group(0)), None
        for i, line in enumerate(lines):
            cells = re.split(r"(?<!\\)&", line)
            if len(cells) < 2:
                continue
            if head is None:
                head = cells
                continue
            for j in range(1, min(len(cells), len(head))):
                nums = re.findall(r"(?<![\w.])\d+(?:\.\d+)?(?![\w.])", cells[j])
                if len(nums) != 1:
                    continue
                row = re.sub(r"\\(?:top|bottom|c?mid)rule(?:\([^)]*\))?(?:\{[^}]*\})?", " ", cells[0])
                want = look.right(row, head[j], nums[0])
                if want is not None:
                    digits = max(len(nums[0].partition(".")[2]), len(f"{want:g}".partition(".")[2]))
                    cells[j] = cells[j].replace(nums[0], f"{want:.{digits}f}", 1)
                    notes.append(f"{_plain(cells[0])}, {_plain(head[j])}: {nums[0]} is {want:g} in the log")
            lines[i] = "&".join(cells)
        return "".join(lines)
    return re.sub(r"\\begin\{tabular[x*]?\}.*?\\end\{tabular[x*]?\}", table, tex or "", flags=re.S), notes


def _plain(t: str) -> str:
    return " ".join(re.sub(r"\\[a-zA-Z]+\*?|[{}$]", " ", t).split())


def misplaced_values(spec: dict, log: str) -> list[str]:
    """Bars and points that show the value of another row or column of the log."""
    look, out = Lookup(log), []
    for name, vals in (spec.get("series") or {}).items():
        for c, v in zip(spec.get("categories") or [], vals if isinstance(vals, list) else [vals], strict=False):
            want = look.right(name, c, str(v)) if isinstance(v, (int, float)) else None
            if want is not None:
                out.append(f"{name}, {c} must be {want:g}, not {v:g}")
    return out


def weak_chart(spec: dict) -> list[str]:
    """Why a chart should not be drawn even if its numbers are right: different units on one axis, or almost no data."""
    series = {k: v if isinstance(v, list) else [v] for k, v in (spec.get("series") or {}).items()}
    out = []
    for names in (spec.get("categories") or [], series):
        units = {m.group(1).strip().lower() if (m := re.search(r"\(([^()]+)\)\s*$", str(n))) else "" for n in names}
        if len(units) > 1 and units & {"%", "x", "\u00d7", "ms", "s", "h", "hours", "min", "gb", "mb", "m", "tokens/s", "times"}:
            out.append(f"it puts different units on one axis ({', '.join(sorted(u or 'none' for u in units))}). "
                       "Plot one unit only")
    if re.fullmatch(r"\s*(values?|metrics?|numbers?|amount)?\s*", str(spec.get("ylabel") or ""), re.I):
        out.append("the y-axis does not say what is measured. If the bars measure different things, plot only one of them")
    if sum(isinstance(v, (int, float)) for vals in series.values() for v in vals) < 3:
        out.append("one or two numbers do not need a chart, a sentence says it better")
    return out


def wrong_gains(text: str, g: dict[str, dict[str, float]]) -> list[str]:
    """Phrases such as "+3.4 over full fine-tuning" where that gap is not in the results."""
    names = {_norm(r): r for r in g}
    out, text = [], re.sub(r"[$~]", "", text or "")
    for m in re.finditer(r"([-+]?\d+\.\d+)(?:\\?%| percentage points?| points?| pp)?\)? (?:over|above|ahead of|better than|"
                         r"higher than) ((?:the |all )?[A-Za-z][\w -]{1,30})", text):
        said = _norm(re.sub(r"^(?:the|all) ", "", m.group(2)))
        hit = next((names[n] for n in sorted(names, key=len, reverse=True) if said.startswith(n)), None)
        if not hit:
            continue
        before = re.split(r"\.\s", text[max(0, m.start() - 90):m.start()])[-1]  # which benchmark is this about?
        place = {c: before.rfind(c) for c in g[hit] if c in before}
        about = max(place, key=place.get) if place else None
        right = {abs(g[hit][about])} if about else {abs(v) for v in g[hit].values()}
        if abs(float(m.group(1))) not in right:
            out.append(f'"{m.group(0).strip()}"{f" ({about})" if about else ""} looks wrong. The gaps to {hit} are: '
                       + ", ".join(f"{c} {v:+g}" for c, v in g[hit].items()))
    return out
