"""Builds docs/Open_PaperOrchestra_Overleaf.zip: upload it to Overleaf (New Project -> Upload Project).

    python docs/make_results_table.py    # results table + metric macros from real runs
    python docs/make_overleaf_zip.py     # copies key source files, then zips everything

Overleaf: set the compiler to pdfLaTeX and the main document to study_guide.tex or project_documentation.tex.
"""
import unicodedata
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = Path(__file__).parent / "overleaf"
OUT = Path(__file__).parent / "Open_PaperOrchestra_Overleaf.zip"
KEEP = {".tex", ".png", ".jpg", ".pdf", ".bib", ".txt", ".py"}
CODE = ["orchestra/graph.py", "orchestra/rag.py", "orchestra/llm.py", "orchestra/agents.py",
        "orchestra/pipeline.py", "orchestra/metrics.py", "server/app.py"]
ASCII = {"→": "->", "←": "<-", "↔": "<->", "≤": "<=", "≥": ">=", "—": "-", "–": "-",
         "‘": "'", "’": "'", "“": '"', "”": '"', "…": "...", "×": "x", "∥": "||",
         "│": "|", "┐": "+", "┘": "+", "┌": "+", "└": "+", "─": "-", "⇄": "<->"}


def to_ascii(text: str) -> str:
    """pdfLaTeX listings cannot show most Unicode; replace it with plain ASCII."""
    text = "".join(ASCII.get(ch, ch) for ch in text)
    return unicodedata.normalize("NFKD", text).encode("ascii", "replace").decode()


def copy_code() -> None:
    dst = SRC / "code"
    dst.mkdir(exist_ok=True)
    for rel in CODE:
        (dst / Path(rel).name).write_text(to_ascii((ROOT / rel).read_text(encoding="utf-8")), encoding="ascii")


def build() -> None:
    copy_code()
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(SRC.rglob("*")):
            if not p.is_file() or p.suffix not in KEEP:
                continue
            # compiled PDFs go in a separate folder so Overleaf compiles from source
            arc = ("compiled/" + p.name) if p.suffix == ".pdf" and p.parent == SRC else p.relative_to(SRC).as_posix()
            z.write(p, arc)
    print(OUT, f"{OUT.stat().st_size // 1024} KB")
    with zipfile.ZipFile(OUT) as z:
        for n in z.namelist():
            print("  ", n)


if __name__ == "__main__":
    import sys
    if sys.argv[1:] == ["--code-only"]:
        copy_code()
    else:
        build()
