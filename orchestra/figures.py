"""Deterministic figure renderers driven by small JSON specs.

Asking a (possibly small) LLM for a JSON *spec* and rendering it with fixed,
well-tested code is far more reliable than letting it write free-form
matplotlib. Two spec types:

chart:   {"type": "grouped_bar"|"bar"|"line"|"scatter", "categories": [...],
          "series": {"name": [values...]}, "xlabel": "", "ylabel": "",   (narrow ranges are drawn as dots)
          "highlight": "series name", "ylim": [lo, hi] (optional)}
diagram: see drawio.py. Diagrams become real .drawio files; the draw.io app draws them when it is installed.
"""
from __future__ import annotations

import re
import textwrap
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch, Polygon  # noqa: E402

from orchestra import drawio  # noqa: E402

# Okabe-Ito colorblind-safe palette
ACCENT = "#0B5CAD"
PALETTE = ["#0B5CAD", "#E69F00", "#009E73", "#CC79A7", "#56B4E9", "#D55E00", "#F0E442", "#000000"]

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
    if isinstance(spec.get("series"), list):  # some models write [{"name": ..., "values": [...]}]
        spec = {**spec, "series": {s.get("name", f"series {i}"): s.get("values") or s.get("data") or []
                                   for i, s in enumerate(spec["series"], 1) if isinstance(s, dict)}}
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
                for i, (x, v) in enumerate(zip(xs, vals, strict=False)):
                    # the label goes to the side the line does not come from
                    below = kind != "scatter" and all(w > v for w in [*vals[max(i - 1, 0):i], *vals[i + 1:i + 2]]) and len(vals) > 1
                    ax.annotate(_fmt(flat) % v, (x, v), xytext=(0, -18 if below else 9), textcoords="offset points",
                                ha="center", fontsize=10)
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
    """Backup drawing of a diagram, used when the draw.io app is not on the machine. Same layout, same colours."""
    plan = drawio.layout(spec)
    x0, y0, x1, y1 = plan["bounds"]
    # Papers print figures about 6.5 inches wide. Drawing close to that size keeps the text readable on paper.
    unit = min(0.72, 9.2 / max(x1 - x0, 1))
    fig, ax = plt.subplots(figsize=((x1 - x0 + 0.5) * unit, (y1 - y0 + 0.5) * unit))
    fs = 9.5 if unit > 0.6 else 8.5

    def text(label, width):
        lines = textwrap.wrap(label, width)[:4]
        return re.sub(r"\b([A-Za-z])_\{?(\w+)\}?", r"$\1_{\\mathrm{\2}}$", "\n".join(lines))  # L_bal as a subscript
    for f in plan["frames"]:
        ax.add_patch(FancyBboxPatch((f["x"], f["y"]), f["w"], f["h"], boxstyle="round,pad=0,rounding_size=0.12",
                                    fc="#FAFAF7", ec="#8A8A8A", lw=1, ls="--"))
        ax.text(f["x"] + f["w"] / 2, f["y"] + 0.27, text(f["label"], 60), ha="center", va="center", fontsize=fs - 0.5,
                weight="bold", color="#444444")
    for ln in plan["lines"]:
        color = "#777777" if ln["dashed"] else "#333333"
        pts = ln["points"]
        if len(pts) > 2:
            ax.plot(*zip(*pts[:-1], strict=True), color=color, lw=1.3, ls="--" if ln["dashed"] else "-")
        ax.add_patch(FancyArrowPatch(pts[-2], pts[-1], arrowstyle="-|>", mutation_scale=13, lw=1.3, color=color,
                                     shrinkA=0, shrinkB=0))
        if ln["label"]:
            k = max(range(len(pts) - 1), key=lambda i: abs(pts[i + 1][0] - pts[i][0]) + abs(pts[i + 1][1] - pts[i][1])) \
                if len(pts) > 4 or len(pts) == 2 else 1
            mx, my = (pts[k][0] + pts[k + 1][0]) / 2, (pts[k][1] + pts[k + 1][1]) / 2
            dy, va = {"over": (-0.1, "bottom"), "under": (0.1, "top"), "on": (0, "center")}[ln["where"]]
            ax.text(mx, my + dy, text(ln["label"], 20), ha="center", va=va, fontsize=fs - 1, style="italic",
                    color="#333333", bbox=dict(fc="white", ec="none", pad=1.2) if va == "center" else None)
    for b in plan["boxes"].values():
        x, y, w, h = b["x"], b["y"], b["w"], b["h"]
        style = dict(fc=drawio.FILL[b["group"]], ec=drawio.STROKE[b["group"]], lw=1.3)
        if b["shape"] == "decision":
            ax.add_patch(Polygon([(x, y + h / 2), (x + w / 2, y), (x + w, y + h / 2), (x + w / 2, y + h)], **style))
        elif b["shape"] == "io":
            ax.add_patch(Polygon([(x + 0.2, y), (x + w, y), (x + w - 0.2, y + h), (x, y + h)], **style))
        else:
            r = h / 2 if b["shape"] == "start" else 0.13
            ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle=f"round,pad=0,rounding_size={r}", **style))
            if b["shape"] == "data":  # the lid of a cylinder
                ax.plot([x + 0.05, x + w - 0.05], [y + 0.2, y + 0.2], color=style["ec"], lw=1.1)
        ax.text(x + w / 2, y + h / 2, text(b["label"], round((5.5 if b["shape"] in ("decision", "io") else 6.2) * w)), ha="center", va="center",
                fontsize=fs - (1 if b["shape"] == "decision" else 0.5))
    ax.set_xlim(x0 - 0.2, x1 + 0.2)
    ax.set_ylim(y1 + 0.2, y0 - 0.2)  # y grows downwards, as in draw.io
    ax.set_aspect("equal")
    ax.axis("off")
    fig.savefig(out, bbox_inches="tight")
    plt.close(fig)


def render(spec: dict, kind: str, out: Path, aspect: str | None = None) -> str:
    """Draw the figure and return the tool that drew it. Every diagram also gets an editable .drawio file."""
    if kind != "diagram" and "nodes" not in spec:
        render_chart(spec, out, aspect)
        return "matplotlib"
    source = out.with_suffix(".drawio")
    source.write_text(drawio.to_xml(spec), encoding="utf-8")
    if drawio.export(source, out):
        return "draw.io"
    render_diagram(spec, out, aspect)
    return "matplotlib (draw.io layout)"


def preview(png: Path, max_px: int = 768) -> Path:
    """A small copy for the vision model. Wide pictures get white space above and below: some services cut a wide
    image into tiles, and the model then believes it is looking at several cropped figures."""
    from PIL import Image
    out = png.with_name(png.stem + "_preview.png")
    with Image.open(png) as im:
        im = im.convert("RGB")
        im.thumbnail((max_px, max_px))
        w, h = im.size
        side = max(w, h)
        page = Image.new("RGB", (max(w, side), max(h, side)), "white")
        page.paste(im, ((page.width - w) // 2, (page.height - h) // 2))
        page.save(out)
    return out
