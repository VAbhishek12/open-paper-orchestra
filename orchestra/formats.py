"""Paper formats: the official style files of each conference or journal, its page limit, and how text must change for it.

The agents always write the same kind of LaTeX (\\citep and \\citet, normal figures and tables). This module turns that
into what the chosen format needs: two-column pages get wide figures and tables across both columns, formats without
natbib get plain \\cite, and the writer gets a word budget that fits the page limit. Rules change every year, so each
format says where its files came from. Always read the call for papers before submitting.
"""
from __future__ import annotations

import re
import shutil
from dataclasses import asdict, dataclass
from pathlib import Path

HERE = Path(__file__).parent / "paper_formats"


@dataclass(frozen=True)
class Format:
    id: str
    name: str
    about: str
    columns: int
    pages: int | None        # page limit, None if there is no fixed one
    refs_extra: bool         # True: references do not count towards the limit
    words_per_page: int
    natbib: bool             # False: only \\cite works
    blind: bool              # True: author names stay hidden for review
    source: str
    note: str = ""

    @property
    def folder(self) -> Path:
        return HERE / self.id

    @property
    def template(self) -> str:
        return (self.folder / "template.tex").read_text(encoding="utf-8")

    @property
    def rule(self) -> str:
        if not self.pages:
            return "No fixed page limit"
        return f"{self.pages} pages" + (", references extra" if self.refs_extra else ", references included")


FORMATS = {f.id: f for f in (
    Format("cvpr", "CVPR 2027", "Computer vision (also ICCV and WACV style)", 2, 8, True, 830, True, True,
           "github.com/cvpr-org/author-kit"),
    Format("icvgip", "ICVGIP 2026", "Indian conference on vision, graphics and image processing", 2, 8, True, 860, True, True,
           "icvgip.in/2026"),
    Format("icra", "ICRA / IROS", "Robotics", 2, 8, False, 900, False, True, "ras.papercept.net"),
    Format("ieee", "IEEE conference", "Most IEEE conferences", 2, 6, False, 900, False, False, "ctan.org/pkg/ieeetran",
           "The page limit differs between IEEE conferences. 6 is the usual one."),
    Format("ieee_journal", "IEEE journal", "IEEE Transactions and letters", 2, 12, False, 900, False, False,
           "ctan.org/pkg/ieeetran", "The page limit differs between IEEE journals."),
    Format("neurips", "NeurIPS 2026", "Machine learning", 1, 9, True, 560, True, True, "neurips.cc",
           "NeurIPS also asks for its checklist. The file is in the zip."),
    Format("icml", "ICML 2026", "Machine learning", 2, 8, True, 830, True, True, "icml.cc"),
    Format("iclr", "ICLR 2027", "Machine learning", 1, 9, True, 560, True, True, "github.com/ICLR/Master-Template"),
    Format("acl", "ACL / EMNLP", "Language processing", 2, 8, True, 740, True, True, "github.com/acl-org/acl-style-files",
           "ACL asks for a separate section called Limitations."),
    Format("lncs", "Springer LNCS", "ECCV, MICCAI, ICPR and others", 1, 14, True, 430, False, True, "ctan.org/pkg/llncs",
           "14 pages is the ECCV rule. MICCAI allows 8."),
    Format("acm", "ACM conference", "ACM sigconf style", 2, 8, True, 860, True, True, "ctan.org/pkg/acmart",
           "The page limit differs between ACM conferences."),
    Format("elsevier", "Elsevier journal", "Pattern Recognition, Neurocomputing and others", 1, None, True, 330, True, False,
           "ctan.org/pkg/elsarticle"),
    Format("plain", "Plain article", "Simple one-column paper, good for arXiv", 1, None, True, 560, True, True, "built in"),
)}
DEFAULT = "plain"


def get(fid: str | None) -> Format:
    fid = (fid or DEFAULT).lower()
    if fid not in FORMATS:
        raise ValueError(f"unknown paper format '{fid}'. Choose one of: {', '.join(FORMATS)}")
    return FORMATS[fid]


def public() -> list[dict]:
    return [{**asdict(f), "rule": f.rule} for f in FORMATS.values()]


def copy_files(fmt: Format, out: Path) -> None:
    """The style files travel with the paper, so it builds anywhere, Overleaf included."""
    for f in fmt.folder.iterdir():
        if f.name != "template.tex":
            shutil.copy(f, out / f.name)


# ------------------------------------------------------------- writing length
SHARE = {"introduction": 0.17, "related_work": 0.15, "method": 0.27, "experiments": 0.34, "conclusion": 0.07}


def word_budget(fmt: Format) -> dict[str, int]:
    """Words per section that fit the page limit, with about 30% of the space left for figures and tables."""
    if not fmt.pages:
        return {}
    pages = fmt.pages - (0 if fmt.refs_extra else 1)
    total = pages * fmt.words_per_page * 0.70 - 200  # 200 for the abstract
    return {k: int(round(total * v, -1)) for k, v in SHARE.items()}


def writing_rules(fmt: Format | None) -> str:
    if fmt is None:
        return ""
    rules = [f"FORMAT: {fmt.name}. {fmt.rule}."]
    if fmt.columns == 2:
        rules.append("The page has two narrow columns: break any display equation longer than about 50 characters with "
                     "aligned, keep tables to the columns that matter, and use short column names.")
    if fmt.blind:
        rules.append("Review is double-blind: never name the authors, their institute or a personal code link.")
    return " ".join(rules)


# ------------------------------------------------- change the text for a format
def _surname(p: dict) -> str:
    names = [a.split()[-1] for a in p.get("authors") or [] if a.strip()]
    if not names:
        return "The authors"
    return names[0] if len(names) == 1 else f"{names[0]} and {names[1]}" if len(names) == 2 else f"{names[0]} et al."


def plain_cites(text: str, papers: list[dict]) -> str:
    """\\citet{a} becomes "Smith et al.~\\cite{a}" for formats that do not use natbib."""
    by_key = {p["bibkey"]: p for p in papers if p.get("bibkey")}

    def one(m):
        cmd, keys = m.group(1).rstrip("*").lower(), [k.strip() for k in m.group(2).split(",") if k.strip()]
        if cmd in ("citet", "citealt", "citeauthor"):  # \Citet is \citet at the start of a sentence
            tail = (lambda k: "") if cmd == "citeauthor" else (lambda k: f"~\\cite{{{k}}}")
            return " and ".join(_surname(by_key.get(k, {})) + tail(k) for k in keys)
        if cmd in ("citeyear", "citeyearpar"):
            return ", ".join(str(by_key.get(k, {}).get("year") or "") for k in keys)
        return f"\\cite{{{', '.join(keys)}}}"
    return re.sub(r"\\([Cc]ite(?:p|t|alp|alt|author|yearpar|year)?\*?)(?:\[[^\]]*\]){0,2}\{([^}]*)\}", one, text)


def _aspect(path: Path) -> float:
    try:
        from PIL import Image
        with Image.open(path) as im:
            return im.width / im.height
    except Exception:
        return 1.5


def fit_floats(text: str, fmt: Format, figures: Path) -> str:
    """Wide figures and tables go across both columns, tall pictures get a height limit, wide tables are scaled down."""
    def figure(m):
        body = m.group(0)
        files = re.findall(r"\\includegraphics(?:\[[^\]]*\])?\{([^}]*)\}", body)
        if fmt.columns == 2 and "figure*" not in body and files and _aspect(figures / Path(files[0]).name) >= 2.2:
            body = body.replace(r"\begin{figure}", r"\begin{figure*}").replace(r"\end{figure}", r"\end{figure*}")
        return body
    text = re.sub(r"\\begin\{figure\*?\}.*?\\end\{figure\*?\}", figure, text, flags=re.S)
    text = re.sub(r"\\includegraphics\[width=(?:[\d.]*)\\(?:linewidth|textwidth|columnwidth)\]",
                  lambda m: m.group(0)[:-1] + r",height=0.38\textheight,keepaspectratio]", text)

    def table(m):
        body = re.sub(r"\\resizebox\{\\(?:linewidth|textwidth|columnwidth)\}\{!\}\{%?\s*"
                      r"(\\begin\{(tabularx?)\}.*?\\end\{\2\})\s*%?\s*\}", r"\1", m.group(0), flags=re.S)
        rows = re.findall(r"[^\n]*&[^\n]*", body)
        cols = max((len(re.findall(r"(?<!\\)&", r)) + 1 for r in rows), default=0)
        if "adjustbox" not in body:
            body = re.sub(r"\\begin\{tabular\}.*?\\end\{tabular\}",
                          lambda t: "\\begin{adjustbox}{max width=\\linewidth}\n" + t.group(0) + "\n\\end{adjustbox}",
                          body, flags=re.S)
        if fmt.columns == 2 and cols >= 7 and "table*" not in body:
            body = body.replace(r"\begin{table}", r"\begin{table*}").replace(r"\end{table}", r"\end{table*}")
        return body
    return re.sub(r"\\begin\{table\*?\}.*?\\end\{table\*?\}", table, text, flags=re.S)


# --------------------------------------------------------------- page counting
def main_pages(pdf: Path, fmt: Format) -> float | None:
    """Pages that count towards the limit, as a number like 8.4. References are left out when the rules say so."""
    try:
        import pymupdf
        with pymupdf.open(pdf) as doc:
            if not fmt.refs_extra:
                return float(doc.page_count)
            for i, page in enumerate(doc):
                for b in page.get_text("blocks"):
                    first = b[4].strip().split("\n")[0].strip()
                    if re.fullmatch(r"(?:\d+\.?\s*)?references", first, flags=re.I):
                        h, w = page.rect.height, page.rect.width
                        part = min(max((b[1] - 0.08 * h) / (0.84 * h), 0), 1)
                        if fmt.columns == 2:
                            part = part / 2 + (0.5 if b[0] > w / 2 - 5 else 0)
                        return round(i + part, 2)
            return float(doc.page_count)
    except Exception:
        return None
