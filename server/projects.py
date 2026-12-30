"""Paper projects: an editable copy of a paper on disk, plus its versions, builds and the Overleaf zip.

A project is a normal LaTeX folder (main.tex, references.bib, figures/, the style files of the chosen format), so it
can be zipped and uploaded to Overleaf as it is, and a zip from Overleaf can be opened here.
"""
from __future__ import annotations

import difflib
import io
import json
import re
import shutil
import threading
import time
import uuid
import zipfile
from pathlib import Path

from orchestra import formats, latex
from orchestra.metrics import run_metrics

TEXT = {".tex", ".bib", ".sty", ".cls", ".bst", ".txt", ".md", ".drawio"}
EDITABLE = {".tex", ".bib", ".txt", ".md"}
PICTURES = {".png", ".jpg", ".jpeg", ".pdf"}
MAX_FILE, MAX_PROJECT, MAX_FILES = 20_000_000, 80_000_000, 400
NAME = re.compile(r"^(?:[A-Za-z0-9_][\w.\- ]*/){0,3}[A-Za-z0-9_][\w.\- ]*$")
# LaTeX can read any file it is pointed at. A paper only needs its own files, so other paths are refused.
OUTSIDE = re.compile(r"\\(?:input|include|openin|includegraphics|verbatiminput|lstinputlisting|bibliography|subfile|import|"
                     r"InputIfFileExists|includepdf)\b[^\n{]*\{\s*(?:/|~|[A-Za-z]:|\"?\|)|\.\.[/\\]|\\write18")


def safe_name(name: str) -> str:
    name = (name or "").replace("\\", "/").strip().lstrip("/")
    if not NAME.match(name) or Path(name).suffix.lower() not in TEXT | PICTURES:
        raise ValueError("Use a simple file name ending in .tex, .bib, .sty, .cls, .bst, .txt, .md, .png, .jpg, .pdf or .drawio")
    return name


class Project:
    def __init__(self, root: Path, pid: str):
        self.id, self.dir = pid, root / pid
        self.files_dir, self.history_dir = self.dir / "files", self.dir / "history"
        self.lock = threading.Lock()  # one build at a time

    # ----------------------------------------------------------- information
    @property
    def meta(self) -> dict:
        f = self.dir / "project.json"
        return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}

    def save_meta(self, **changes) -> dict:
        m = {**self.meta, **changes}
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / "project.json").write_text(json.dumps(m, indent=2, ensure_ascii=False), encoding="utf-8")
        return m

    def path(self, name: str) -> Path:
        return self.files_dir / safe_name(name)

    def files(self) -> list[dict]:
        out = []
        for p in sorted(self.files_dir.rglob("*")):
            if p.is_file():
                n = p.relative_to(self.files_dir).as_posix()
                out.append({"name": n, "size": p.stat().st_size, "editable": p.suffix.lower() in EDITABLE,
                            "picture": p.suffix.lower() in PICTURES})
        return out

    def texts(self) -> dict[str, str]:
        return {f["name"]: (self.files_dir / f["name"]).read_text(encoding="utf-8", errors="replace")
                for f in self.files() if f["editable"]}

    def title(self) -> str:
        return latex_title(self.texts().get("main.tex", "")) or self.meta.get("title") or self.id

    # ------------------------------------------------------------- versions
    def snapshot(self, label: str, who: str, files: dict[str, str] | None = None) -> dict | None:
        """Keep a copy of every text file. Nothing is stored when nothing changed since the last version."""
        files = files if files is not None else self.texts()
        self.history_dir.mkdir(parents=True, exist_ok=True)
        old = self.versions()
        if old and self.version(old[0]["id"])["files"] == files:
            return None
        v = {"id": time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4], "time": time.time(), "label": label[:120],
             "who": who[:40], "files": files}
        (self.history_dir / f"{v['id']}.json").write_text(json.dumps(v, ensure_ascii=False), encoding="utf-8")
        for extra in old[99:]:
            (self.history_dir / f"{extra['id']}.json").unlink(missing_ok=True)
        return {k: v[k] for k in ("id", "time", "label", "who")}

    def versions(self) -> list[dict]:
        out = []
        for f in sorted(self.history_dir.glob("*.json"), reverse=True) if self.history_dir.exists() else []:
            v = json.loads(f.read_text(encoding="utf-8"))
            out.append({k: v[k] for k in ("id", "time", "label", "who")})
        return sorted(out, key=lambda v: -v["time"])

    def version(self, vid: str) -> dict:
        if not re.fullmatch(r"[\w-]+", vid) or not (self.history_dir / f"{vid}.json").exists():
            raise ValueError("version not found")
        return json.loads((self.history_dir / f"{vid}.json").read_text(encoding="utf-8"))

    # ---------------------------------------------------------------- build
    def build(self) -> dict:
        """Build main.tex into a PDF. The last good PDF stays when a build fails."""
        t0 = time.time()
        with self.lock:
            for name, text in self.texts().items():
                bad = OUTSIDE.search("\n".join(line for line in text.splitlines() if not line.lstrip().startswith("%")))
                if bad:
                    line = text[:text.find(bad.group(0))].count("\n") + 1
                    return {"ok": False, "seconds": 0, "errors": [{"file": name, "line": line, "message":
                            "This points to a file outside the paper, or to a shell command. That is not allowed here."}]}
            work = self.dir / "build"
            shutil.rmtree(work, ignore_errors=True)
            shutil.copytree(self.files_dir, work)
            tex = "\n".join(t for n, t in self.texts().items() if n.endswith(".tex"))
            if not re.search(r"\\(?:no)?cite\w*\*?\s*[\[{]", tex, flags=re.I):
                main = work / "main.tex"  # an empty reference list is an error in some styles, so leave it out for now
                main.write_text(re.sub(r"\\bibliography\{[^}]*\}", "", main.read_text(encoding="utf-8")), encoding="utf-8")
            ok, err = latex.compile_pdf(work / "main.tex", timeout=180)
            log = (work / "main.log").read_text(errors="replace") if (work / "main.log").exists() else ""
            if ok:
                shutil.copy(work / "main.pdf", self.dir / "paper.pdf")
        res = {"ok": ok, "seconds": round(time.time() - t0, 1), "errors": [] if ok else parse_errors(err + "\n" + log),
               "warnings": warnings(log), "time": time.time()}
        fmt = formats.FORMATS.get(self.meta.get("format") or "")
        if ok:
            import pymupdf
            with pymupdf.open(self.dir / "paper.pdf") as doc:
                res["pages"] = doc.page_count
            res["main_pages"] = formats.main_pages(self.dir / "paper.pdf", fmt) if fmt else None
            res["limit"], res["rule"] = (fmt.pages, fmt.rule) if fmt else (None, "")
        elif not res["errors"]:
            res["errors"] = [{"file": "main.tex", "line": None, "message": err[:600]}]
        self.save_meta(build=res)
        return res

    def pdf(self) -> Path:
        return self.dir / "paper.pdf"


# --------------------------------------------------------------------- errors
def parse_errors(log: str) -> list[dict]:
    out, seen = [], set()

    def add(file, line, msg):
        key = (file, line, msg[:60])
        if key not in seen and len(out) < 20:
            seen.add(key)
            out.append({"file": Path(file).name if file else "main.tex", "line": line, "message": msg.strip()[:300]})
    for m in re.finditer(r"^error: ([^\s:]+\.(?:tex|bib|sty|cls)):(\d+): (.+)$", log, flags=re.M):  # Tectonic
        add(m.group(1), int(m.group(2)), m.group(3))
    lines = log.splitlines()
    for i, line in enumerate(lines):  # pdflatex
        if line.startswith("! "):
            where = next((re.match(r"l\.(\d+)", x) for x in lines[i:i + 12] if re.match(r"l\.(\d+)", x)), None)
            n = int(where.group(1)) if where else None
            if not any(e["line"] == n for e in out):
                add("", n, line[2:])
    return out


def warnings(log: str) -> list[dict]:
    flat = log.replace("\n", " ")
    out = [{"line": None, "message": f"The citation {k} is not in the .bib file"}
           for k in sorted(set(re.findall(r"Citation [`']([^']+)' .{0,40}?undefined", flat)))[:10]]
    out += [{"line": None, "message": f"The reference {k} points to nothing"}
            for k in sorted(set(re.findall(r"Reference [`']([^']+)' .{0,40}?undefined", flat)))[:10]]
    wide = {}
    for pt, a in re.findall(r"Overfull \\hbox \((\d+)\.\d+pt too wide\)[^\n]*?lines? (\d+)", log):
        if int(pt) > 15:
            wide.setdefault(int(a), int(pt))
    return out + [{"line": a, "message": f"Text or an equation here sticks out of the column by {pt} pt"}
                  for a, pt in list(wide.items())[:8]]


# ------------------------------------------------------- reading a LaTeX paper
def _braced(text: str, start: int) -> str:
    depth = 0
    for i in range(start, len(text)):
        if text[i] in "{}" and (i == 0 or text[i - 1] != "\\"):
            depth += 1 if text[i] == "{" else -1
            if depth == 0:
                return text[start + 1:i]
    return ""


def latex_title(tex: str) -> str:
    m = re.search(r"\\(?:icml)?title\*?\s*(?:\[[^\]]*\])?\s*\{", tex)
    t = _braced(tex, m.end() - 1) if m else ""
    return " ".join(re.sub(r"\\(?:LARGE|Large|large|bf|bfseries|\\)\b\s*|\\\\", " ", t).split())


def change_format(tex: str, new: formats.Format, papers: list[dict], figures: Path) -> str:
    """Move a paper to another conference format: its title, abstract and text go into the new template."""
    a = re.search(r"\\begin\{abstract\}(.*?)\\end\{abstract\}", tex, flags=re.S)
    first = re.search(r"\\section\*?\{", tex)
    if not a or not first:
        raise ValueError("The paper needs an abstract and at least one \\section to change its format")
    end = re.search(r"\\bibliographystyle|\\bibliography\{|\\begin\{thebibliography\}|\\end\{document\}", tex[first.start():])
    body = tex[first.start():first.start() + end.start()].rstrip() if end else tex[first.start():]
    body = re.sub(r"\{\s*\\small\s*$", "", body).rstrip()
    body = re.sub(r"\\(begin|end)\{(figure|table)\*\}", r"\\\1{\2}", body)
    body = re.sub(r",height=[\d.]*\\textheight,keepaspectratio", "", body)
    text = [a.group(1).strip(), body]
    if new.natbib:
        text = [re.sub(r"\\cite(?=\{|\[)", r"\\citep", t) for t in text]
    else:
        text = [formats.plain_cites(t, papers) for t in text]
    abstract, body = (formats.fit_floats(t, new, figures) for t in text)
    return (new.template.replace("<<TITLE>>", latex_title(tex) or "Untitled").replace("<<ABSTRACT>>", abstract)
            .replace("<<BODY>>", body))


def bib_entries(bib: str) -> list[dict]:
    out = []
    for m in re.finditer(r"@(\w+)\s*\{\s*([^,\s]+)\s*,", bib or ""):
        entry = _braced(bib, bib.index("{", m.start()))

        def field(name, entry=entry):
            f = re.search(rf"\b{name}\s*=\s*([{{\"])", entry, flags=re.I)
            if not f:
                n = re.search(rf"\b{name}\s*=\s*(\w+)", entry, flags=re.I)
                return n.group(1) if n else ""
            raw = _braced(entry, f.end() - 1) if f.group(1) == "{" else entry[f.end():].split('"')[0]
            return " ".join(re.sub(r"[{}]", "", raw).split())
        out.append({"bibkey": m.group(2), "title": field("title"), "year": field("year"),
                    "authors": [x.split(",")[0] if "," in x else x for x in field("author").split(" and ") if x.strip()],
                    "arxiv": (re.search(r"(\d{4}\.\d{4,5})", field("journal") + field("eprint")) or [None, None])[1],
                    "doi": field("doi")})
    return out


# ------------------------------------------------------------------ zip files
README = """How to open this paper in Overleaf
1. On overleaf.com choose New Project, then Upload Project (or Existing project .zip).
2. Choose this zip file. Overleaf finds main.tex by itself.
3. Keep the compiler on pdfLaTeX (the default) and press Recompile.
Figures with a .drawio file next to them can be changed in the free draw.io app.
"""
SKIP = {".log", ".aux", ".out", ".blg", ".bbl", ".gz", ".xdv"}


def overleaf_zip(files: Path) -> bytes:
    """Files at the top level and no main.pdf, because Overleaf asks for both."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(files.rglob("*")):
            n = p.relative_to(files).as_posix()
            if p.is_file() and p.suffix.lower() not in SKIP and n not in ("main.pdf", "README.txt"):
                z.write(p, n)
        z.writestr("README.txt", README)
    return buf.getvalue()


def from_run(run: Path, into: Path) -> dict:
    """Copy a finished paper into a clean LaTeX folder."""
    into.mkdir(parents=True, exist_ok=True)
    tex = (run / "paper_final.tex").read_text(encoding="utf-8")
    (into / "main.tex").write_text(tex, encoding="utf-8", newline="\n")
    if (run / "references.bib").exists():
        shutil.copy(run / "references.bib", into)
    for p in run.iterdir():
        if p.suffix.lower() in {".sty", ".cls", ".bst"} or p.name == "checklist.tex":
            shutil.copy(p, into)
    used = {Path(x).name for x in re.findall(r"\\includegraphics(?:\[[^\]]*\])?\{([^}]*)\}", tex)}
    (into / "figures").mkdir(exist_ok=True)
    for name in used:
        for p in (run / "figures" / name, (run / "figures" / name).with_suffix(".drawio")):
            if p.is_file():
                shutil.copy(p, into / "figures")
    cfg = run_metrics(run).get("config") or {}
    return {"title": latex_title(tex), "format": cfg.get("format") if "iclr2027" in tex or cfg.get("format") else "plain"}


def from_zip(data: bytes, into: Path) -> dict:
    """Open a zip, for example one downloaded from Overleaf. Only LaTeX files and pictures are taken out."""
    into.mkdir(parents=True, exist_ok=True)
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise ValueError("This is not a zip file") from e
    items = [i for i in z.infolist() if not i.is_dir() and not i.filename.startswith("__MACOSX")]
    if len(items) > MAX_FILES or sum(i.file_size for i in items) > MAX_PROJECT:
        raise ValueError("This zip is too big: at most 400 files and 80 MB")
    names = [i.filename.replace("\\", "/") for i in items]
    top = names[0].split("/")[0] + "/" if names and all(n.startswith(names[0].split("/")[0] + "/") for n in names) else ""
    total = 0
    for i, n in zip(items, names, strict=True):
        n = n[len(top):]
        if not NAME.match(n) or Path(n).suffix.lower() not in TEXT | PICTURES:
            continue
        with z.open(i) as f:
            content = f.read(MAX_FILE + 1)  # the size written in a zip can be false, so count what really comes out
        total += len(content)
        if len(content) > MAX_FILE or total > MAX_PROJECT:
            raise ValueError("A file in this zip is too big")
        (into / n).parent.mkdir(parents=True, exist_ok=True)
        (into / n).write_bytes(content)
    if not (into / "main.tex").exists():
        mains = [p for p in into.glob("*.tex") if "\\documentclass" in p.read_text(encoding="utf-8", errors="replace")]
        if len(mains) != 1:
            raise ValueError("The zip needs one main .tex file at the top level")
        mains[0].rename(into / "main.tex")
    tex = (into / "main.tex").read_text(encoding="utf-8", errors="replace")
    fmt = next((f.id for f in formats.FORMATS.values() if f.id != "plain" and any(
        re.search(rf"\\(?:documentclass|usepackage)(?:\[[^\]]*\])?\{{[^}}]*{re.escape(s.stem)}\b", tex)
        for s in f.folder.glob("*.[cs][lt][sy]"))), None)
    return {"title": latex_title(tex), "format": fmt}


def diff(old: dict[str, str], new: dict[str, str], context: int = 2) -> str:
    out = []
    for name in sorted(set(old) | set(new)):
        a, b = old.get(name, "").splitlines(), new.get(name, "").splitlines()
        out += difflib.unified_diff(a, b, f"{name} (before)", f"{name} (now)", lineterm="", n=context)
    return "\n".join(out)
