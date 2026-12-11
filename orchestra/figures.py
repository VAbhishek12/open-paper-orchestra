"""Deterministic figure renderers driven by small JSON specs.

Asking a (possibly small) LLM for a JSON *spec* and rendering it with fixed,
well-tested code is far more reliable than letting it write free-form
matplotlib. Two spec types:

chart:   {"type": "grouped_bar"|"bar"|"line"|"scatter", "categories": [...],
          "series": {"name": [values...]}, "xlabel": "", "ylabel": "",
          "highlight": "series name", "ylim": [lo, hi] (optional)}
diagram: {"nodes": [{"id": "a", "label": "Text", "group": "input|model|module|loss|output"}],
          "edges": [["a", "b", "optional label"]], "direction": "LR"|"TB"}
"""
from __future__ import annotations

import textwrap
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch  # noqa: E402

# Okabe-Ito colorblind-safe palette
PALETTE = ["#0072B2", "#E69F00", "#009E73", "#CC79A7", "#56B4E9", "#D55E00", "#F0E442", "#000000"]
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
    hl = spec.get("highlight")
    fig, ax = plt.subplots(figsize=_size(aspect))
    names = list(series)
    if kind in ("grouped_bar", "bar"):
        k = len(names)
        width = 0.8 / k
        for i, name in enumerate(names):
            xs = [j + (i - (k - 1) / 2) * width for j in range(n)]
            vals = series[name] + [float("nan")] * (n - len(series[name]))
            bars = ax.bar(xs, vals, width * 0.95, label=name, color=PALETTE[i % len(PALETTE)],
                          edgecolor="black" if name == hl else "none", linewidth=1.2 if name == hl else 0)
            if k <= 2 or name == hl:
                ax.bar_label(bars, fmt="%.1f", fontsize=7, padding=1)
        ax.set_xticks(range(n), cats, rotation=30 if max(map(len, cats)) > 6 else 0,
                      ha="right" if max(map(len, cats)) > 6 else "center")
        vals_all = [v for v in sum(series.values(), []) if v == v]
        lo, hi = min(vals_all), max(vals_all)
        if lo > 0 and (hi - lo) < 0.5 * hi:  # zoom so differences are visible
            ax.set_ylim(max(0, lo - 0.15 * (hi - lo) - 2), hi + 0.12 * (hi - lo) + 1)
        ax.grid(axis="y", alpha=0.3)
    else:
        numeric = all(_isnum(c) for c in cats)
        xs = [float(c) for c in cats] if numeric else list(range(n))
        for i, name in enumerate(names):
            vals = series[name]
            style = dict(marker="o", label=name, color=PALETTE[i % len(PALETTE)],
                         linewidth=2.5 if name == hl else 1.6)
            if kind == "scatter":
                ax.scatter(xs[:len(vals)], vals, label=name, color=PALETTE[i % len(PALETTE)], s=40)
            else:
                ax.plot(xs[:len(vals)], vals, **style)
        if not numeric:
            ax.set_xticks(xs, cats)
        ax.grid(alpha=0.3)
    if spec.get("ylim"):
        ax.set_ylim(*spec["ylim"])
    ax.set_xlabel(spec.get("xlabel", ""))
    ax.set_ylabel(spec.get("ylabel", ""))
    if len(names) > 1:
        ax.legend(frameon=False, ncol=min(len(names), 5), loc="upper center",
                  bbox_to_anchor=(0.5, 1.13), fontsize=9)
    fig.tight_layout()
    fig.savefig(out, bbox_inches="tight")
    plt.close(fig)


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
    bw, bh, gx, gy = 2.2, 1.0, 1.0, 0.5
    pos = {}
    for L, ids in cols.items():
        for r, nid in enumerate(ids):
            off = (max_rows - len(ids)) * (bh + gy) / 2
            main = L * (bw + gx)
            cross = off + r * (bh + gy)
            pos[nid] = (main, -cross) if lr else (cross * 1.6, -main * 0.9)
    W = (n_layers * (bw + gx)) if lr else max_rows * (bw + gx)
    H = (max_rows * (bh + gy)) if lr else n_layers * (bh + gy) * 1.4
    fig, ax = plt.subplots(figsize=(min(16, max(6, W * 0.95)), min(10, max(3, (H + 1.6) * 0.95))))
    for nid, (x, y) in pos.items():
        n = nodes[nid]
        color = GROUP_COLORS.get(n.get("group", "module"), "#FCE9C8")
        ax.add_patch(FancyBboxPatch((x, y - bh / 2), bw, bh, boxstyle="round,pad=0.05,rounding_size=0.15",
                                    fc=color, ec="#333333", lw=1.2))
        label = "\n".join(textwrap.wrap(str(n.get("label", nid)), 17)[:4])
        ax.text(x + bw / 2, y, label, ha="center", va="center", fontsize=8.5)
    for a, b, lab in edges:
        (xa, ya), (xb, yb) = pos[a], pos[b]
        if lr:
            p1, p2 = (xa + bw + 0.05, ya), (xb - 0.05, yb)
        else:
            p1, p2 = (xa + bw / 2, ya - bh / 2 - 0.05), (xb + bw / 2, yb + bh / 2 + 0.05)
        ys_all = [p[1] for p in pos.values()]
        if (a, b) in back or layer[b] <= layer[a]:  # feedback edge: dashed loop under the diagram
            top, bot = max(ys_all), min(ys_all)
            same_outer_row = (abs(ya - yb) < 1e-6) and (abs(ya - top) < 1e-6 or abs(ya - bot) < 1e-6)
            if lr and not same_outer_row:
                # different rows: a direct dashed curve is clearer than a lane through other boxes
                ax.add_patch(FancyArrowPatch((xa + bw / 2, ya + (bh / 2 if yb > ya else -bh / 2)),
                                             (xb + bw / 2, yb + (-bh / 2 if yb > ya else bh / 2)),
                                             arrowstyle="-|>", mutation_scale=12, lw=1.1, color="#666666",
                                             ls="--", connectionstyle="arc3,rad=0.35"))
                if lab:
                    ax.text((xa + xb) / 2 + bw / 2, (ya + yb) / 2, str(lab)[:28], ha="center", va="center",
                            fontsize=7.5, style="italic", color="#444444",
                            bbox=dict(fc="white", ec="none", pad=0.5))
                continue
            if lr:
                via_top = abs(ya - top) < 1e-6 and top != bot
                if via_top:
                    lane = max(ys_all) + bh / 2 + 0.55
                    s, t = (xa + bw / 2, ya + bh / 2), (xb + bw / 2, yb + bh / 2)
                else:
                    lane = min(ys_all) - bh / 2 - 0.55
                    s, t = (xa + bw / 2, ya - bh / 2), (xb + bw / 2, yb - bh / 2)
                ax.plot([s[0], s[0], t[0]], [s[1], lane, lane], color="#666666", lw=1.1, ls="--")
                ax.add_patch(FancyArrowPatch((t[0], lane), t, arrowstyle="-|>", mutation_scale=12,
                                             lw=1.1, color="#666666", ls="--"))
                if lab:
                    ax.text((s[0] + t[0]) / 2, lane + (0.05 if via_top else -0.05), str(lab)[:28], ha="center", va="bottom" if via_top else "top",
                            fontsize=7.5, style="italic", color="#444444")
                continue
        span = abs(layer[b] - layer[a])
        if span > 1:  # skip-layer edge: arc around the intermediate boxes, routed above the top row
            if lr:
                ys_all = [p[1] for p in pos.values()]
                upper = p1[1] >= sum(ys_all) / len(ys_all)
                lane = (max(ys_all) + bh / 2 + 0.3) if upper else (min(ys_all) - bh / 2 - 0.3)
                xs_ = [p1[0], p1[0] + 0.3, p2[0] - 0.3, p2[0]]
                ys_ = [p1[1], lane, lane, p2[1]]
                ax.plot(xs_[:3], ys_[:3], color="#333333", lw=1.3)
                ax.add_patch(FancyArrowPatch((xs_[2], ys_[2]), p2, arrowstyle="-|>", mutation_scale=14,
                                             lw=1.3, color="#333333"))
                continue
        ax.add_patch(FancyArrowPatch(p1, p2, arrowstyle="-|>", mutation_scale=14, lw=1.3, color="#333333",
                                     connectionstyle="arc3,rad=0.0" if abs(p1[1] - p2[1]) < 0.01 else "arc3,rad=0.12"))
        if lab:
            ax.text((p1[0] + p2[0]) / 2, (p1[1] + p2[1]) / 2 + 0.12, str(lab)[:28], ha="center",
                    va="bottom", fontsize=7.5, style="italic", color="#444444")
    xs = [p[0] for p in pos.values()]
    ys = [p[1] for p in pos.values()]
    ax.set_xlim(min(xs) - 0.4, max(xs) + bw + 0.4)
    ax.set_ylim(min(ys) - bh - 0.8, max(ys) + bh + 0.8)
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
