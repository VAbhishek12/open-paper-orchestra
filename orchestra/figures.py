"""Deterministic figure renderers driven by small JSON specs.

Asking a (possibly small) LLM for a JSON *spec* and rendering it with fixed,
well-tested code is far more reliable than letting it write free-form
matplotlib. Two spec types:

chart:   {"type": "grouped_bar"|"bar"|"line"|"scatter", "categories": [...],
          "series": {"name": [values...]}, "xlabel": "", "ylabel": "",   (narrow ranges are drawn as dots)
          "highlight": "series name", "ylim": [lo, hi] (optional)}
diagram: {"nodes": [{"id": "a", "label": "Text", "group": "input|model|module|loss|output"}],
          "edges": [["a", "b", "optional label"]], "direction": "LR"|"TB"}
"""
from __future__ import annotations

import re
import textwrap
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch  # noqa: E402

# Okabe-Ito colorblind-safe palette
ACCENT = "#0B5CAD"
PALETTE = ["#0B5CAD", "#E69F00", "#009E73", "#CC79A7", "#56B4E9", "#D55E00", "#F0E442", "#000000"]
GROUP_COLORS = {"input": "#DCEBF7", "model": "#E8E8E8", "module": "#FCE9C8",
                "loss": "#F6D5D0", "output": "#D7EFE4", "data": "#DCEBF7"}

plt.rcParams.update({"font.size": 11, "axes.spines.top": False, "axes.spines.right": False,
                     "font.family": "DejaVu Sans", "savefig.dpi": 200})


def _size(aspect: str | None, width: float = 7.0) -> tuple[float, float]:
    try:
        w, h = (float(x) for x in (aspect or "16:9").split(":"))
        return width, max(2.5, min(width * h / w, 7))
    except ValueError:
        return width, width * 9 / 16


def _colors(names: list[str], hl: str | None) -> dict[str, str]:
    """Our method in strong blue and the others in quiet tones, so the eye goes to the comparison that matters."""
    if hl in names and len(names) > 1:
        quiet = iter(["#B8BEC6", "#8E969F", "#D9A441", "#5F6B76", "#C8A27A", "#6FA58F", "#A9A3B8"] * 3)
        return {n: ACCENT if n == hl else next(quiet) for n in names}
    return {n: PALETTE[i % len(PALETTE)] for i, n in enumerate(names)}


def _dots(ax, cats: list[str], series: dict[str, list[float]], hl: str | None) -> None:
    """Dot plot: one row per category. Bars must start at zero to be honest, and then 71.6 and 75.6 look the same;
    dots can use a zoomed axis without misleading the reader."""
    names = list(series)
    if len(cats) == 1 and len(names) > 1:  # one value per method: a row for each method
        cats, series, hl_row = names, {"value": [series[n][0] for n in names]}, hl
        names = ["value"]
    else:
        hl_row = hl if len(names) == 1 else None
    rows = list(range(len(cats)))[::-1]
    colors = _colors(names, hl)
    values = {n: series[n] + [float("nan")] * (len(cats) - len(series[n])) for n in names}
    for j, y in enumerate(rows):
        row = [values[n][j] for n in names if values[n][j] == values[n][j]]
        if len(row) > 1:
            ax.plot([min(row), max(row)], [y, y], color="#D5D9DE", lw=2.2, zorder=1, solid_capstyle="round")
    fmt = _fmt([v for vs in values.values() for v in vs if v == v])
    for n in sorted(names, key=lambda n: n == hl):
        if len(names) == 1:
            cs = [ACCENT if (hl_row is None or c == hl_row) else "#8E969F" for c in cats]
        else:
            cs = [colors[n]] * len(cats)
        ax.scatter(values[n], rows, s=95 if n == hl or len(names) == 1 else 58, c=cs, label=n, zorder=3,
                   edgecolors="white", linewidths=1)
        if n == hl or len(names) == 1:
            for x, y in zip(values[n], rows, strict=False):
                if x == x:
                    ax.annotate(fmt % x, (x, y), xytext=(8, 0), textcoords="offset points", va="center",
                                fontsize=10, fontweight="bold" if n == hl or cats[rows[0] - y] == hl_row else "normal")
    ax.set_yticks(rows, cats)
    ax.set_ylim(-0.6, len(cats) - 0.4)
    flat = [v for vs in values.values() for v in vs if v == v]
    pad = max(0.12 * (max(flat) - min(flat)), 0.3)
    ax.set_xlim(min(flat) - pad, max(flat) + 1.6 * pad)
    ax.grid(axis="x", alpha=0.3)
    ax.spines["left"].set_visible(False)
    ax.tick_params(axis="y", length=0)


def render_chart(spec: dict, out: Path, aspect: str | None = None) -> None:
    cats = [str(c) for c in spec.get("categories") or []]
    series = {str(k): [float(v) if v is not None else float("nan") for v in vals]
              for k, vals in (spec.get("series") or {}).items()}
    if not series:
        raise ValueError("chart spec has no series")
    n = max(len(v) for v in series.values())
    if len(cats) != n:
        cats = (cats + [str(i) for i in range(len(cats), n)])[:n]
    kind = spec.get("type", "grouped_bar")
    names = list(series)
    hl = spec.get("highlight")
    if hl not in names and hl not in cats:
        hl = None
    flat = [v for v in sum(series.values(), []) if v == v]
    if not flat:
        raise ValueError("chart spec has no numbers")
    lo, hi = min(flat), max(flat)
    xlabel, ylabel = spec.get("xlabel", ""), spec.get("ylabel", "")
    legend = len(names) > 1
    if kind in ("grouped_bar", "bar", "dot") and (kind == "dot" or n == 1 or (lo > 0 and (hi - lo) < 0.6 * hi)):
        n_rows = len(names) if n == 1 else n
        fig, ax = plt.subplots(figsize=(6.8, max(1.9, 0.42 * n_rows + 1.2)))
        _dots(ax, cats, series, hl)
        legend = legend and n > 1
        xlabel, ylabel = ylabel, ""
    elif kind in ("grouped_bar", "bar"):
        fig, ax = plt.subplots(figsize=_size(aspect))
        k, colors = len(names), _colors(names, hl)
        width = 0.8 / k
        for i, name in enumerate(names):
            xs = [j + (i - (k - 1) / 2) * width for j in range(n)]
            vals = series[name] + [float("nan")] * (n - len(series[name]))
            bars = ax.bar(xs, vals, width * 0.94, label=name, color=colors[name])
            if k <= 2 or name == hl:
                ax.bar_label(bars, fmt=_fmt(flat), fontsize=9, padding=2)
        long = max(map(len, cats)) > 8 and n > 4
        ax.set_xticks(range(n), cats, rotation=25 if long else 0, ha="right" if long else "center")
        ax.grid(axis="y", alpha=0.3)
        ax.set_axisbelow(True)
    else:
        fig, ax = plt.subplots(figsize=_size(aspect, 6.2))
        numeric = all(_isnum(c) for c in cats)
        xs = [float(c) for c in cats] if numeric else list(range(n))
        doubling = numeric and n > 2 and min(xs) > 0 and all(abs(b / a - 2) < 1e-9 for a, b in zip(xs, xs[1:], strict=False))
        if doubling:  # 2, 4, 8, 16: equal steps on a log axis, so the points are not squeezed together
            ax.set_xscale("log", base=2)
        colors = _colors(names, hl)
        for name in names:
            vals = series[name]
            if kind == "scatter":
                ax.scatter(xs[:len(vals)], vals, label=name, color=colors[name], s=50)
            else:
                ax.plot(xs[:len(vals)], vals, marker="o", ms=7, label=name, color=colors[name],
                        lw=2.6 if name == hl or len(names) == 1 else 1.8)
            if len(names) == 1:
                for x, v in zip(xs, vals, strict=False):
                    ax.annotate(_fmt(flat) % v, (x, v), xytext=(0, 9), textcoords="offset points", ha="center", fontsize=10)
        ax.margins(x=0.08, y=0.18)
        ax.set_xticks(xs, cats)
        ax.minorticks_off()
        ax.grid(alpha=0.3)
        if spec.get("ylim"):
            ax.set_ylim(*spec["ylim"])
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)
    if legend:
        handles, labels = ax.get_legend_handles_labels()
        order = [labels.index(x) for x in names]
        fig.legend([handles[i] for i in order], [labels[i] for i in order], frameon=False, ncol=min(len(names), 5),
                   loc="lower center", bbox_to_anchor=(0.5, 1.0), fontsize=10, handletextpad=0.4, columnspacing=1.4)
    fig.tight_layout()
    fig.savefig(out, bbox_inches="tight")
    plt.close(fig)


def _fmt(values: list[float]) -> str:
    """The same number of decimals on every label: 73.0 next to 75.6, not 73."""
    return "%.*f".replace("*", str(max((len(f"{v:g}".partition(".")[2]) for v in values), default=0)))


def _isnum(s) -> bool:
    try:
        float(s)
        return True
    except (TypeError, ValueError):
        return False


def render_diagram(spec: dict, out: Path, aspect: str | None = None) -> None:
    nodes = {n["id"]: n for n in spec.get("nodes") or [] if "id" in n}
    if not nodes:
        raise ValueError("diagram spec has no nodes")
    edges = [(e[0], e[1], e[2] if len(e) > 2 else "") for e in spec.get("edges") or []
             if isinstance(e, (list, tuple)) and len(e) >= 2 and e[0] in nodes and e[1] in nodes]
    edges = [(a, b, lab if len(str(lab)) <= 8 else "") for a, b, lab in edges]  # longer words run into the boxes
    # 1) find back edges with a DFS (starting from sources) so cycles don't wreck the layering
    succ: dict[str, list[str]] = {n: [] for n in nodes}
    indeg = {n: 0 for n in nodes}
    for a, b, _l in edges:
        succ[a].append(b)
        indeg[b] += 1
    state, back = {}, set()

    def dfs(u):
        state[u] = 1
        for v in succ[u]:
            if state.get(v) == 1:
                back.add((u, v))
            elif v not in state:
                dfs(v)
        state[u] = 2
    for n in sorted(nodes, key=lambda n: indeg[n]):
        if n not in state:
            dfs(n)
    fwd = [e for e in edges if (e[0], e[1]) not in back and e[0] != e[1]]
    # 2) layer = longest path over forward edges (a DAG now)
    layer = {nid: 0 for nid in nodes}
    for _ in range(len(nodes)):
        changed = False
        for a, b, _l in fwd:
            if layer[b] < layer[a] + 1:
                layer[b] = layer[a] + 1
                changed = True
        if not changed:
            break
    # 3) order nodes inside a column by the mean row of their predecessors (fewer crossings)
    cols: dict[int, list[str]] = {}
    for nid in sorted(nodes, key=lambda n: layer[n]):
        cols.setdefault(layer[nid], []).append(nid)
    row = {}
    for L in sorted(cols):
        orig = list(cols[L])

        def bary(n, orig=orig):
            preds = [row[a] for a, b, _l in fwd if b == n and a in row]
            return sum(preds) / len(preds) if preds else orig.index(n)
        cols[L].sort(key=bary)
        for i, n in enumerate(cols[L]):
            row[n] = i
    lr = spec.get("direction", "LR") != "TB"
    n_layers, max_rows = len(cols), max(len(v) for v in cols.values())
    bw, bh, gx, gy = 2.0, 1.2, 1.15, 0.45
    pos = {}
    for L, ids in cols.items():
        for r, nid in enumerate(ids):
            off = (max_rows - len(ids)) * (bh + gy) / 2
            main = L * (bw + gx)
            cross = off + r * (bh + gy)
            pos[nid] = (main, -cross) if lr else (cross * 1.6, -main * 0.9)
    W = (n_layers * (bw + gx)) if lr else max_rows * (bw + gx)
    H = (max_rows * (bh + gy)) if lr else n_layers * (bh + gy) * 1.4
    # Papers print figures about 6.5 inches wide. Drawing close to that size keeps the text readable on paper.
    unit = min(0.72, 9.0 / max(W, 1))
    fig, ax = plt.subplots(figsize=(max(4.5, W * unit), max(1.8, (H + 1.4) * unit)))
    fs = 9.5 if unit > 0.6 else 8.5
    for nid, (x, y) in pos.items():
        n = nodes[nid]
        color = GROUP_COLORS.get(n.get("group", "module"), "#FCE9C8")
        ax.add_patch(FancyBboxPatch((x, y - bh / 2), bw, bh, boxstyle="round,pad=0.05,rounding_size=0.15",
                                    fc=color, ec="#333333", lw=1.2))
        label = "\n".join(textwrap.wrap(str(n.get("label", nid)).replace("$", ""), 13)[:4])
        label = re.sub(r"\b([A-Za-z])_\{?(\w+)\}?", r"$\1_{\\mathrm{\2}}$", label)  # L_bal becomes a real subscript
        ax.text(x + bw / 2, y, label, ha="center", va="center", fontsize=fs)
    for a, b, lab in edges:
        (xa, ya), (xb, yb) = pos[a], pos[b]
        if lr:
            p1, p2 = (xa + bw + 0.05, ya), (xb - 0.05, yb)
        else:
            p1, p2 = (xa + bw / 2, ya - bh / 2 - 0.05), (xb + bw / 2, yb + bh / 2 + 0.05)
        ys_all = [p[1] for p in pos.values()]
        if (a, b) in back or layer[b] <= layer[a]:  # feedback edge: dashed loop under the diagram
            top, bot = max(ys_all), min(ys_all)
            def free(n, side):  # nothing stands between this box and the lane above (1) or below (-1) the diagram
                return not any(m != n and layer[m] == layer[n] and side * (pos[m][1] - pos[n][1]) > 0 for m in nodes)
            via_top = lr and free(a, 1) and free(b, 1)
            has_lane = via_top or (free(a, -1) and free(b, -1))
            if lr and not has_lane:
                # boxes are in the way on both sides: a direct dashed curve is clearer than a lane through them
                ax.add_patch(FancyArrowPatch((xa + bw / 2, ya + (bh / 2 if yb > ya else -bh / 2)),
                                             (xb + bw / 2, yb + (-bh / 2 if yb > ya else bh / 2)),
                                             arrowstyle="-|>", mutation_scale=12, lw=1.1, color="#666666",
                                             ls="--", connectionstyle="arc3,rad=0.35"))
                if lab:
                    ax.text((xa + xb) / 2 + bw / 2, (ya + yb) / 2, str(lab)[:28], ha="center", va="center",
                            fontsize=fs - 1, style="italic", color="#444444",
                            bbox=dict(fc="white", ec="none", pad=0.5))
                continue
            if lr:
                if via_top:
                    lane = top + bh / 2 + 0.75
                    s, t = (xa + bw / 2, ya + bh / 2), (xb + bw / 2, yb + bh / 2)
                else:
                    lane = bot - bh / 2 - 0.75
                    s, t = (xa + bw / 2, ya - bh / 2), (xb + bw / 2, yb - bh / 2)
                ax.plot([s[0], s[0], t[0]], [s[1], lane, lane], color="#666666", lw=1.1, ls="--")
                ax.add_patch(FancyArrowPatch((t[0], lane), t, arrowstyle="-|>", mutation_scale=12,
                                             lw=1.1, color="#666666", ls="--"))
                if lab:
                    ax.text((s[0] + t[0]) / 2, lane + (0.05 if via_top else -0.05), str(lab)[:28], ha="center", va="bottom" if via_top else "top",
                            fontsize=fs - 1, style="italic", color="#444444")
                continue
        span = abs(layer[b] - layer[a])
        if span > 1:  # skip-layer edge: arc around the intermediate boxes, routed above the top row
            if lr:
                ys_all = [p[1] for p in pos.values()]
                upper = p1[1] >= sum(ys_all) / len(ys_all)
                side = 1 if upper else -1
                lane = (max(ys_all) if upper else min(ys_all)) + side * (bh / 2 + 0.4)
                x1, x2 = xa + bw / 2, xb + bw / 2  # leave and enter through the top (or bottom) of the boxes
                ax.plot([x1, x1, x2], [ya + side * (bh / 2 + 0.05), lane, lane], color="#333333", lw=1.3)
                ax.add_patch(FancyArrowPatch((x2, lane), (x2, yb + side * (bh / 2 + 0.05)), arrowstyle="-|>",
                                             mutation_scale=14, lw=1.3, color="#333333", shrinkA=0, shrinkB=0))
                continue
        if lr and abs(p1[1] - p2[1]) > 0.01:  # right-angle line through the gap between the two columns
            xm = (p1[0] + p2[0]) / 2
            ax.plot([p1[0], xm, xm], [p1[1], p1[1], p2[1]], color="#333333", lw=1.3)
            ax.add_patch(FancyArrowPatch((xm, p2[1]), p2, arrowstyle="-|>", mutation_scale=14, lw=1.3,
                                         color="#333333", shrinkA=0, shrinkB=0))
            if lab:
                ax.text(xm, (p1[1] + p2[1]) / 2, str(lab), ha="center", va="center", fontsize=fs - 1, style="italic",
                        color="#333333", bbox=dict(fc="white", ec="none", pad=1.5))
            continue
        ax.add_patch(FancyArrowPatch(p1, p2, arrowstyle="-|>", mutation_scale=14, lw=1.3, color="#333333",
                                     connectionstyle="arc3,rad=0.0" if abs(p1[1] - p2[1]) < 0.01 else "arc3,rad=0.12"))
        if lab:
            # write under the line when another line leaves the same box upwards
            under = any(x == a and pos[y][1] > ya + 0.01 for x, y, _l in edges)
            ax.text((p1[0] + p2[0]) / 2 - 0.05, (p1[1] + p2[1]) / 2 + (-0.12 if under else 0.1), str(lab)[:28],
                    ha="center", va="top" if under else "bottom", fontsize=fs - 1, style="italic", color="#444444")
    xs = [p[0] for p in pos.values()]
    ys = [p[1] for p in pos.values()]
    ax.set_xlim(min(xs) - 0.4, max(xs) + bw + 0.4)
    ax.set_ylim(min(ys) - bh - 0.35, max(ys) + bh + 0.35)
    ax.set_aspect("equal")
    ax.axis("off")
    fig.savefig(out, bbox_inches="tight")
    plt.close(fig)


def render(spec: dict, kind: str, out: Path, aspect: str | None = None) -> None:
    if kind == "diagram" or "nodes" in spec:
        render_diagram(spec, out, aspect)
    else:
        render_chart(spec, out, aspect)


def preview(png: Path, max_px: int = 1024) -> Path:
    """Downscaled copy for vision models (small VLMs choke on 2-3k px images)."""
    img = plt.imread(png)
    step = max(1, -(-max(img.shape[:2]) // max_px))  # ceil division
    out = png.with_name(png.stem + "_preview.png")
    plt.imsave(out, img[::step, ::step])
    return out
