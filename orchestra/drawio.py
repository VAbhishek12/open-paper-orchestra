"""Method diagrams and flowcharts, made by the agent as real draw.io files.

The plotting agent describes a diagram as a small JSON spec (boxes, arrows, frames). This module works out where
everything goes and writes an editable .drawio file. If the free draw.io app is on the machine, it exports the picture
for the paper. If not, figures.py draws the same layout with matplotlib, so a run never depends on the app.

spec: {"nodes": [{"id", "label", "group": "input|model|module|loss|output|data",
                  "shape": "box|decision|data|io|start|document"}],
       "edges": [["from", "to", "short label"]],
       "frames": [{"label": "Trainable part", "nodes": ["id", ...]}],   (optional)
       "direction": "LR"|"TB"}
"""
from __future__ import annotations

import html
import os
import re
import shutil
import subprocess
import sys
import threading
import xml.etree.ElementTree as ET
from pathlib import Path

FILL = {"input": "#DCEBF7", "model": "#E8E8E8", "module": "#FCE9C8", "loss": "#F6D5D0", "output": "#D7EFE4",
        "data": "#DCEBF7"}
STROKE = {"input": "#2F6EA5", "model": "#666666", "module": "#B07A1E", "loss": "#B4473A", "output": "#2E7D5B",
          "data": "#2F6EA5"}
SHAPES = {"box": "rounded=1;arcSize=12;", "decision": "rhombus;", "start": "rounded=1;arcSize=50;",
          "data": "shape=cylinder3;boundedLbl=1;backgroundOutline=1;size=8;",
          "io": "shape=parallelogram;perimeter=parallelogramPerimeter;fixedSize=1;size=12;",
          "document": "shape=document;boundedLbl=1;size=0.18;"}
UNIT = 62  # pixels per layout unit in the .drawio file
_LOCK = threading.Lock()


# -------------------------------------------------------------------- layout
def _layers(ids: list[str], edges: list) -> tuple[dict, set]:
    """Column of each box (longest path from a source) and the set of arrows that point backwards."""
    succ = {n: [b for a, b, _l in edges if a == n] for n in ids}
    indeg = {n: sum(1 for _a, b, _l in edges if b == n) for n in ids}
    state, back = {}, set()

    def dfs(u):
        state[u] = 1
        for v in succ[u]:
            if state.get(v) == 1:
                back.add((u, v))
            elif v not in state:
                dfs(v)
        state[u] = 2
    for n in sorted(ids, key=lambda n: indeg[n]):
        if n not in state:
            dfs(n)
    layer = dict.fromkeys(ids, 0)
    for _ in ids:
        for a, b, _l in edges:
            if (a, b) not in back:
                layer[b] = max(layer[b], layer[a] + 1)
    return layer, back


def layout(spec: dict) -> dict:
    """Places for every box, arrow and frame. Units: one box is about 2 x 1.2; y grows downwards."""
    nodes = {str(n["id"]): n for n in spec.get("nodes") or [] if isinstance(n, dict) and n.get("id")}
    if not nodes:
        raise ValueError("diagram spec has no nodes")
    edges, seen = [], set()
    for e in spec.get("edges") or []:
        if isinstance(e, (list, tuple)) and len(e) >= 2:
            a, b, lab = str(e[0]), str(e[1]), str(e[2] or "") if len(e) > 2 else ""
            if a in nodes and b in nodes and a != b and (a, b) not in seen:
                seen.add((a, b))
                edges.append((a, b, lab if len(lab) <= 9 else ""))  # longer words run into the boxes
    layer, back = _layers(list(nodes), edges)
    lr = spec.get("direction", "LR") != "TB"
    # "m" is the main direction of the flow, "c" goes across it
    lm, lc, gm, gc = (2.1, 1.2, 1.4, 0.5) if lr else (0.9, 3.1, 0.6, 0.6)

    cols: dict[int, list[str]] = {}
    for n in nodes:
        cols.setdefault(layer[n], []).append(n)
    row: dict[str, float] = {}
    for depth in sorted(cols):  # order a column by where its inputs are, so fewer arrows cross
        order = {n: i for i, n in enumerate(cols[depth])}

        def place(n, order=order):
            prev = [row[a] for a, b, _l in edges if b == n and a in row and (a, b) not in back]
            return (sum(prev) / len(prev) if prev else order[n], order[n])
        cols[depth].sort(key=place)
        for i, n in enumerate(cols[depth]):
            row[n] = i - (len(cols[depth]) - 1) / 2
    # A frame only works if its boxes stand together: move the other boxes of those columns into a row above it
    for f in spec.get("frames") or []:
        inside = {str(n) for n in (f.get("nodes") or [])} & set(nodes) if isinstance(f, dict) else set()
        if len(inside) < 2:
            continue
        span = range(min(layer[n] for n in inside), max(layer[n] for n in inside) + 1)
        groups = {d: ([n for n in cols[d] if n in inside], [n for n in cols[d] if n not in inside]) for d in span}
        if any(others for _own, others in groups.values()):
            top = -(max(len(own) for own, _others in groups.values()) - 1) / 2
            for d, (own, others) in groups.items():
                for i, n in enumerate(own):
                    row[n] = i - (len(own) - 1) / 2
                for i, n in enumerate(others):
                    row[n] = top - 1.35 - (len(others) - 1 - i)
                cols[d] = others + own
        break  # one frame decides the rows; the others are drawn if they happen to fit
    pos = {n: (layer[n] * (lm + gm), row[n] * (lc + gc)) for n in nodes}  # (start along m, centre along c)
    lo, hi = min(c for _m, c in pos.values()) - lc / 2, max(c for _m, c in pos.values()) + lc / 2

    frames = []
    for f in spec.get("frames") or []:
        inside = [str(n) for n in (f.get("nodes") or []) if str(n) in nodes] if isinstance(f, dict) else []
        if len(inside) < 2:
            continue
        # room for the frame's name: above the boxes, which is "across" for LR and "along" for TB
        m0 = min(pos[n][0] for n in inside) - (0.28 if lr else 0.5)
        m1 = max(pos[n][0] for n in inside) + lm + (0.28 if lr else 0.2)
        c0 = min(pos[n][1] for n in inside) - lc / 2 - (0.55 if lr else 0.28)
        c1 = max(pos[n][1] for n in inside) + lc / 2 + 0.28
        others = [pos[n] for n in nodes if n not in inside]
        if any(m < m1 and m + lm > m0 and c - lc / 2 < c1 and c + lc / 2 > c0 for m, c in others):
            continue  # it would also surround a box that is not part of it
        if any(m0 < g[1] and m1 > g[0] and c0 < g[3] and c1 > g[2] for g in frames):
            continue
        frames.append((m0, m1, c0, c1, str(f.get("label") or "")[:40]))
        lo, hi = min(lo, c0), max(hi, c1)

    def free(n, side):  # nothing stands between this box and the space above (-1) or below (1) the diagram
        return not any(layer[k] == layer[n] and side * (pos[k][1] - pos[n][1]) > 0 for k in nodes if k != n)

    # each box with a bent arrow gets its own track in the gap to its right, so two lines never lie on each other
    bent = {}
    for depth in cols:
        turning = [n for n in cols[depth] if any(a == n and (layer[b] != depth + 1 or abs(pos[b][1] - pos[n][1]) > 0.01)
                                                 for a, b, _l in edges)]
        for i, n in enumerate(turning):
            bent[n] = pos[n][0] + lm + gm * (i + 1) / (len(turning) + 1)
    lanes, ports, lines = {-1: 0, 1: 0}, {}, []

    def port(n, side):  # middle of the top or bottom edge; a second line gets its own spot
        k = ports[(n, side)] = ports.get((n, side), -1) + 1
        return pos[n][0] + lm / 2 + (0, 0.35, -0.35, 0.6)[k % 4]

    for a, b, lab in sorted(edges, key=lambda e: abs(layer[e[1]] - layer[e[0]])):
        (ma, ca), (mb, cb) = pos[a], pos[b]
        is_back = (a, b) in back or layer[b] <= layer[a]
        where = "on"
        if not is_back and layer[b] == layer[a] + 1:
            if abs(ca - cb) < 0.01:
                pts = [(ma + lm, ca), (mb, cb)]
                up = any(x == a and pos[y][1] < ca - 0.01 for x, y, _l in edges)
                where = "on" if not lr else "under" if up else "over"
            else:
                pts = [(ma + lm, ca), (bent[a], ca), (bent[a], cb), (mb, cb)]
        else:
            prefer = (1, -1) if is_back else (-1, 1)
            side = next((s for s in prefer if free(a, s) and free(b, s)), 0)
            direct = side != 0
            side = side or prefer[0]
            lane = (lo - 0.45 - 0.4 * lanes[side]) if side < 0 else (hi + 0.45 + 0.4 * lanes[side])
            lanes[side] += 1
            if direct:
                pa, pb = port(a, side), port(b, side)
                pts = [(pa, ca + side * lc / 2), (pa, lane), (pb, lane), (pb, cb + side * lc / 2)]
            else:  # a box is in the way: go round through the gaps
                enter = mb - 0.32
                pts = [(ma + lm, ca), (bent[a], ca), (bent[a], lane), (enter, lane), (enter, cb), (mb, cb)]
        lines.append({"from": a, "to": b, "label": lab, "points": pts, "dashed": is_back, "where": where})

    def xy(m, c):
        return (m, c) if lr else (c, m)
    boxes = {}
    for n, (m, c) in pos.items():
        x, y = xy(m, c - lc / 2)
        w, h = (lm, lc) if lr else (lc, lm)
        kind = str(nodes[n].get("shape") or "box").lower()
        group = str(nodes[n].get("group") or "module").lower()
        boxes[n] = {"x": x, "y": y, "w": w, "h": h, "label": str(nodes[n].get("label") or n).replace("$", ""),
                    "shape": kind if kind in SHAPES else "box", "group": group if group in FILL else "module"}
    for ln in lines:
        ln["points"] = [xy(m, c) for m, c in ln["points"]]
    out_frames = []
    for m0, m1, c0, c1, lab in frames:
        (x0, y0), (x1, y1) = xy(m0, c0), xy(m1, c1)
        out_frames.append({"x": x0, "y": y0, "w": x1 - x0, "h": y1 - y0, "label": lab})
    xs = [p[0] for ln in lines for p in ln["points"]] + [v for b in boxes.values() for v in (b["x"], b["x"] + b["w"])] \
        + [v for f in out_frames for v in (f["x"], f["x"] + f["w"])]
    ys = [p[1] for ln in lines for p in ln["points"]] + [v for b in boxes.values() for v in (b["y"], b["y"] + b["h"])] \
        + [v for f in out_frames for v in (f["y"], f["y"] + f["h"])]
    return {"boxes": boxes, "lines": lines, "frames": out_frames, "bounds": (min(xs), min(ys), max(xs), max(ys))}


def problems(spec: dict) -> list[str]:
    """What would make this diagram hard to read, said so that the agent can fix it. Empty means it is fine."""
    plan, out = layout(spec), []
    boxes, lines = plan["boxes"], plan["lines"]
    lr = spec.get("direction", "LR") != "TB"
    along, across = ("x", "y") if lr else ("y", "x")
    steps = {round(b[along], 2) for b in boxes.values()}
    if len(boxes) > 10:
        out.append(f"{len(boxes)} boxes are too many. Show only the main idea with at most 9 boxes, and leave out settings and "
                   "initialisation")
    if len(steps) > (6 if lr else 8):
        out.append(f"{len(steps)} steps in a row make the text too small in print. Use at most {6 if lr else 8}: join steps "
                   "that belong together")
    if max(sum(1 for b in boxes.values() if round(b[along], 2) == s) for s in steps) > 4:
        out.append("more than 4 boxes stand side by side. Join similar ones, such as all experts in one box")
    long = [b["label"] for b in boxes.values() if len(b["label"]) > 30]
    if long:
        out.append(f"these labels are too long: {'; '.join(long[:3])}. Use 2 to 4 words and no equations")
    alone = [b["label"] for n, b in boxes.items() if not any(n in (ln["from"], ln["to"]) for ln in lines)]
    if alone:
        out.append(f"no arrow touches: {'; '.join(alone[:3])}")
    straight = sum(1 for ln in lines if len(ln["points"]) == 2 or not _far(ln, boxes, along))
    if len(lines) - straight > 2:
        out.append(f"{len(lines) - straight} arrows jump over other boxes. Keep at most 2 such arrows")
    n = _crossings(lines)
    if n > 1:
        out.append(f"arrows cross each other {n} times. Remove arrows that are not needed or change the order of the boxes")
    return out


def _far(ln: dict, boxes: dict, along: str) -> bool:
    a, b = boxes[ln["from"]], boxes[ln["to"]]
    return any(min(a[along], b[along]) + 0.1 < o[along] < max(a[along], b[along]) - 0.1 for o in boxes.values())


def _crossings(lines: list[dict]) -> int:
    n = 0
    for i, p in enumerate(lines):
        for q in lines[i + 1:]:
            if p["from"] == q["from"] or p["to"] == q["to"]:
                continue
            for (ax, ay), (bx, by) in zip(p["points"], p["points"][1:], strict=False):
                for (cx, cy), (dx, dy) in zip(q["points"], q["points"][1:], strict=False):
                    flat1, flat2 = abs(ay - by) < 1e-6, abs(cy - dy) < 1e-6
                    if flat1 == flat2:
                        continue
                    (x1, x2, y), (y1, y2, x) = ((ax, bx, ay), (cy, dy, cx)) if flat1 else ((cx, dx, cy), (ay, by, ax))
                    n += min(x1, x2) + 0.05 < x < max(x1, x2) - 0.05 and min(y1, y2) + 0.05 < y < max(y1, y2) - 0.05
    return n


# -------------------------------------------------------------- .drawio file
def _text(label: str) -> str:
    """Safe HTML, with L_bal shown as a real subscript."""
    return re.sub(r"\b([A-Za-z])_\{?(\w+)\}?", r"\1<sub>\2</sub>", html.escape(label, quote=False))


def to_xml(spec: dict) -> str:
    plan = layout(spec)
    x0, y0, _x1, _y1 = plan["bounds"]

    def px(v, base):
        return str(round((v - base) * UNIT + 40))
    mxfile = ET.Element("mxfile", host="Open PaperOrchestra")
    model = ET.SubElement(ET.SubElement(mxfile, "diagram", name="Figure"), "mxGraphModel", grid="1", gridSize="10",
                          guides="1", connect="1", arrows="1", page="0", math="0", shadow="0", background="#ffffff")
    root = ET.SubElement(model, "root")
    ET.SubElement(root, "mxCell", id="0")
    ET.SubElement(root, "mxCell", id="1", parent="0")

    def vertex(cid, value, style, b):
        cell = ET.SubElement(root, "mxCell", id=cid, value=value, style=style, vertex="1", parent="1")
        ET.SubElement(cell, "mxGeometry", {"x": px(b["x"], x0), "y": px(b["y"], y0), "width": str(round(b["w"] * UNIT)),
                                           "height": str(round(b["h"] * UNIT)), "as": "geometry"})
    for i, f in enumerate(plan["frames"]):
        vertex(f"frame{i}", _text(f["label"]), "rounded=1;arcSize=4;html=1;whiteSpace=wrap;dashed=1;fillColor=#FAFAF7;"
               "strokeColor=#8A8A8A;verticalAlign=top;fontSize=14;fontStyle=1;fontColor=#444444;spacingTop=4;", f)
    ids = {n: f"box{i}" for i, n in enumerate(plan["boxes"])}
    for n, b in plan["boxes"].items():
        vertex(ids[n], _text(b["label"]), f"{SHAPES[b['shape']]}html=1;whiteSpace=wrap;fillColor={FILL[b['group']]};"
               f"strokeColor={STROKE[b['group']]};strokeWidth=1.5;fontSize=15;fontColor=#1A1A1A;spacing=4;", b)
    for i, ln in enumerate(plan["lines"]):
        a, b, pts = plan["boxes"][ln["from"]], plan["boxes"][ln["to"]], ln["points"]

        def side(box, p, name):
            return f"{name}X={(p[0] - box['x']) / box['w']:.3f};{name}Y={(p[1] - box['y']) / box['h']:.3f};" \
                   f"{name}Dx=0;{name}Dy=0;"
        align = {"over": "verticalAlign=bottom;", "under": "verticalAlign=top;",
                 "on": "labelBackgroundColor=#ffffff;"}[ln["where"]]
        style = ("edgeStyle=orthogonalEdgeStyle;rounded=1;arcSize=8;html=1;endArrow=block;endFill=1;strokeWidth=1.6;"
                 f"strokeColor={'#777777' if ln['dashed'] else '#333333'};fontSize=13;fontStyle=2;fontColor=#333333;"
                 + ("dashed=1;" if ln["dashed"] else "") + align + side(a, pts[0], "exit") + side(b, pts[-1], "entry"))
        cell = ET.SubElement(root, "mxCell", id=f"line{i}", value=_text(ln["label"]), style=style, edge="1", parent="1",
                             source=ids[ln["from"]], target=ids[ln["to"]])
        geo = ET.SubElement(cell, "mxGeometry", {"relative": "1", "as": "geometry"})
        if len(pts) > 2:
            arr = ET.SubElement(geo, "Array", {"as": "points"})
            for x, y in pts[1:-1]:
                ET.SubElement(arr, "mxPoint", x=px(x, x0), y=px(y, y0))
    ET.indent(mxfile)
    return ET.tostring(mxfile, encoding="unicode")


# ------------------------------------------------------------ the draw.io app
def find_app() -> str | None:
    """DRAWIO_PATH, then the project's tools folder, then a normal installation. "off" switches the app off."""
    asked = os.environ.get("DRAWIO_PATH", "")
    if asked.lower() == "off":
        return None
    here = Path(__file__).resolve().parent.parent / "tools" / "drawio"
    places = [asked, here / "draw.io.exe", here / "drawio", r"C:\Program Files\draw.io\draw.io.exe",
              Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "draw.io" / "draw.io.exe",
              "/Applications/draw.io.app/Contents/MacOS/draw.io"]
    found = next((str(p) for p in places if p and Path(p).is_file()), None)
    return found or shutil.which("drawio") or shutil.which("draw.io")


def export(src: Path, out: Path, scale: float = 3, timeout: int = 90) -> bool:
    """Ask the draw.io app to turn the .drawio file into a picture. False if there is no app or it failed."""
    app = find_app()
    if not app:
        return False
    cmd = [app, "-x", "-f", "png", "-s", str(scale), "-b", "8", "-o", str(out.resolve()), str(src.resolve())]
    if sys.platform.startswith("linux"):
        cmd += ["--no-sandbox", "--disable-gpu"]
        if not os.environ.get("DISPLAY") and shutil.which("xvfb-run"):
            cmd = ["xvfb-run", "-a", *cmd]
    tmp_before = out.stat().st_mtime_ns if out.exists() else 0
    with _LOCK:  # the app allows one export at a time
        try:
            subprocess.run(cmd, capture_output=True, timeout=timeout, check=True)
        except (OSError, subprocess.SubprocessError):
            return False
    return out.exists() and out.stat().st_size > 0 and out.stat().st_mtime_ns != tmp_before
