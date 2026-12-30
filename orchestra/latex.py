"""LaTeX assembly, sanitising and compilation (tectonic / latexmk / pdflatex)."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

SECTION_ORDER = ["introduction", "related_work", "method", "experiments", "conclusion"]
SECTION_TITLES = {
    "introduction": "Introduction", "related_work": "Related Work", "method": "Method",
    "experiments": "Experiments", "conclusion": "Conclusion",
}


def assemble(template: str, title: str, abstract: str, sections: dict[str, str],
             bib_name: str = "references") -> str:
    """Insert generated content into the user's template.

    The template's preamble is kept as-is (venue style files etc.).
    Everything between \\begin{document} and \\end{document} is replaced. The built-in formats (formats.py) mark
    the places with <<TITLE>>, <<ABSTRACT>> and <<BODY>> instead, because each venue orders its first page differently.
    """
    if "<<BODY>>" in template:
        body = "\n\n".join(_section_blocks(sections))
        return (template.replace("<<TITLE>>", title).replace("<<ABSTRACT>>", clean_abstract(abstract))
                .replace("<<BODY>>", body))
    body_parts = [r"\maketitle", "", r"\begin{abstract}", clean_abstract(abstract), r"\end{abstract}", ""]
    for block in _section_blocks(sections):
        body_parts += [block, ""]
    style = "plainnat" if "natbib" in template else "plain"
    if r"\bibliographystyle" in template:
        body_parts += [rf"\bibliography{{{bib_name}}}"]
    else:
        body_parts += [rf"\bibliographystyle{{{style}}}", rf"\bibliography{{{bib_name}}}"]
    body = "\n".join(body_parts)

    tpl = template
    safe_title = title.replace("\\", r"\\")
    if r"\title{" in tpl:
        tpl = re.sub(r"\\title\{.*?\}\s*\n", lambda m: f"\\title{{{title}}}\n", tpl, count=1, flags=re.S)
    else:
        tpl = tpl.replace(r"\begin{document}", f"\\title{{{safe_title}}}\n\\begin{{document}}", 1)
    pre, _, rest = tpl.partition(r"\begin{document}")
    if not rest:
        raise ValueError("template has no \\begin{document}")
    # keep any \bibliographystyle the template had inside the document body
    bst = re.search(r"\\bibliographystyle\{[^}]*\}", rest)
    if bst:
        body = body.replace(rf"\bibliography{{{bib_name}}}", bst.group(0) + f"\n\\bibliography{{{bib_name}}}")
    return pre + "\\begin{document}\n" + body + "\n\\end{document}\n"


def _section_blocks(sections: dict[str, str]) -> list[str]:
    out = []
    for key in SECTION_ORDER:
        if sections.get(key, "").strip():
            text = clean_headings(sections[key].strip(), SECTION_TITLES[key])
            if not re.match(r"\\section\*?\{", text):
                text = f"\\section{{{SECTION_TITLES[key]}}}\n" + text
            out.append(text)
    return out + [t.strip() for k, t in sections.items() if k not in SECTION_ORDER and t.strip()]


def clean_abstract(text: str) -> str:
    """Drop a heading the model put inside the abstract; the template already prints "Abstract"."""
    text = text.strip()
    text = re.sub(r"^\\(?:sub)*section\*?\{\s*abstract\s*\}\s*", "", text, flags=re.I)
    text = re.sub(r"^\\(?:paragraph|textbf)\{\s*abstract[.:]?\s*\}\s*[.:]?\s*", "", text, flags=re.I)
    text = re.sub(r"^abstract\s*[.:]\s*", "", text, flags=re.I)
    return text.strip()


def clean_headings(text: str, title: str) -> str:
    """Drop a redundant leading \\section/\\subsection equal to the section title and
    promote the remaining levels (small models often write \\subsection{Method} under Method)."""
    def same(h):
        a, b = re.sub(r"[^a-z]", "", h.lower()), re.sub(r"[^a-z]", "", title.lower())
        return a == b or a in b or b in a
    m = re.match(r"\s*\\(sub)*section\*?\{([^}]*)\}\s*", text)
    if m and same(m.group(2)):
        text = text[m.end():]
        if not re.search(r"\\subsection\*?\{", text):  # nothing at subsection level left: promote
            text = re.sub(r"\\subsubsection(\*?)\{", r"\\subsection\1{", text)
    text = re.sub(r"\\section(\*?)\{", r"\\subsection\1{", text)  # no nested top-level sections
    text = re.sub(r"(\\(?:sub)+section\*?\{[^{}]*?)[.:]\s*\}", r"\1}", text)  # a heading has no full stop
    return text.strip()


def markdown_to_latex(text: str) -> str:
    """Convert Markdown that small models leak into LaTeX."""
    text = re.sub(r"\*\*(.+?)\*\*", r"\\textbf{\1}", text)
    text = re.sub(r"^#{1,6}\s+(.+)$", r"\\paragraph{\1}", text, flags=re.M)
    out, in_list = [], False
    for line in text.split("\n"):
        m = re.match(r"\s*(?:[-*•]|\d+[.)])\s+(.*)", line)
        if m and not line.lstrip().startswith("\\"):
            if not in_list:
                out.append(r"\begin{itemize}")
                in_list = True
            out.append(r"  \item " + m.group(1))
        else:
            if in_list:
                out.append(r"\end{itemize}")
                in_list = False
            out.append(line)
    if in_list:
        out.append(r"\end{itemize}")
    text = "\n".join(out)
    # bullets glued in one paragraph: " - \textbf{X}: ... - \textbf{Y}: ..."
    if text.count(r" - \textbf{") >= 2:
        text = re.sub(r"(?:^|\s)- (\\textbf\{)", r"\n  \\item \1", text)
        text = re.sub(r"((?:\n  \\item [^\n]*)+)", r"\n\\begin{itemize}\1\n\\end{itemize}\n", text, count=1)
    return text


def sanitize(text: str, valid_keys: set[str], valid_figs: set[str]) -> str:
    """Remove hallucinated citations / figures so the paper always compiles."""
    def fix_cite(m):
        cmd, keys = m.group(1), [k.strip() for k in m.group(2).split(",")]
        keep = [k for k in keys if k in valid_keys]
        return f"\\{cmd}{{{', '.join(keep)}}}" if keep else ""
    text = re.sub(r"\\([Cc]ite[a-z]*\*?(?:\[[^\]]*\]){0,2})\{([^}]*)\}", fix_cite, text)

    def fix_fig(m):
        name = Path(m.group(2)).name
        stem = Path(name).stem
        if name in valid_figs or stem in {Path(f).stem for f in valid_figs}:
            match = next(f for f in valid_figs if Path(f).stem == stem)
            return f"\\includegraphics{m.group(1)}{{figures/{match}}}"
        return r"\fbox{\parbox{0.8\linewidth}{\centering Figure unavailable}}"
    text = re.sub(r"\\includegraphics(\[[^\]]*\])?\{([^}]*)\}",
                  fix_fig, text)
    text = text.replace("```latex", "").replace("```", "")
    text = repair_tables(markdown_to_latex(text))
    # unescaped percent signs in numbers like "95%" break LaTeX
    text = re.sub(r"(?<=\d)(?<!\\)%", r"\\%", text)
    return text


def repair_tables(text: str) -> str:
    """Insert a missing tabular environment (a common small-model mistake)."""
    def fix(m):
        body = m.group(0)
        if r"\begin{tabular" in body:
            return body
        lines = body.splitlines()
        rows = [l for l in lines if "&" in l]
        if not rows:
            return body
        ncol = rows[0].count("&") + 1
        is_row = lambda l: "&" in l or any(t in l for t in (r"\toprule", r"\midrule", r"\bottomrule", r"\hline"))
        first = next(i for i, l in enumerate(lines) if is_row(l))
        last = max(i for i, l in enumerate(lines) if is_row(l))
        closing = ([] if r"\bottomrule" in body else [r"\bottomrule"]) + [r"\end{tabular}}"]
        lines[last + 1:last + 1] = closing
        lines.insert(first, r"\resizebox{\linewidth}{!}{\begin{tabular}{" + "l" + "c" * (ncol - 1) + "}")
        return "\n".join(lines)
    text = re.sub(r"\\begin\{table\*?\}.*?\\end\{table\*?\}", fix, text, flags=re.S)
    return fix_column_counts(text)


_COL_RE = re.compile(r"[lcrX]|[pmb]\{[^}]*\}")


def fix_column_counts(text: str) -> str:
    """Widen a tabular's column spec when rows have more cells than declared
    ("Extra alignment tab has been changed to \\cr")."""
    def fix(m):
        spec, body = m.group(1), m.group(2)
        declared = len(_COL_RE.findall(re.sub(r"@\{[^}]*\}", "", spec)))
        rows = [r for r in re.split(r"\\\\", body) if "&" in r]
        needed = max((len(re.findall(r"(?<!\\)&", r)) + 1 for r in rows), default=0)
        if declared and needed > declared:
            spec = spec + "c" * (needed - declared)
        return f"\\begin{{tabular}}{{{spec}}}{body}\\end{{tabular}}"
    return re.sub(r"\\begin\{tabular\}\{((?:[^{}]|\{[^{}]*\})*)\}(.*?)\\end\{tabular\}", fix, text, flags=re.S)


TOOLS = Path(__file__).resolve().parent.parent / "tools"


def find_engine() -> list[str] | None:
    """The LaTeX program to use: LATEX_ENGINE, then Tectonic from the project's tools folder, then what is installed.
    pdflatex with bibtex comes before latexmk, because MiKTeX's latexmk needs a working Perl."""
    asked = os.environ.get("LATEX_ENGINE", "").strip()
    if asked and shutil.which(asked):
        return [asked]
    local = next((p for p in (TOOLS / "tectonic" / "tectonic.exe", TOOLS / "tectonic" / "tectonic") if p.is_file()), None)
    if local:
        return [str(local)]
    if shutil.which("pdflatex"):
        return ["pdflatex"]
    if shutil.which("tectonic"):
        return ["tectonic"]
    if shutil.which("latexmk") and shutil.which("perl"):
        return ["latexmk"]
    return None


def compile_pdf(tex_path: Path, timeout: int = 240) -> tuple[bool, str]:
    """Compile; return (success, error excerpt)."""
    tex_path = Path(tex_path)
    cwd, name = tex_path.parent, tex_path.name
    stem = tex_path.stem
    eng = find_engine()
    if eng is None:
        return False, "No LaTeX engine found (install tectonic, MiKTeX or TeX Live)."
    # The text comes from a model or from people typing in the editor: no shell commands, no files outside the paper.
    # LaTeX does not need the API keys, so it does not get them.
    env = {k: v for k, v in os.environ.items() if not re.search(r"KEY|TOKEN|SECRET|PASSWORD|EDIT_CODE", k)}
    env |= {"openin_any": "p", "openout_any": "p"}
    if (TOOLS / "tectonic").exists():
        env.setdefault("TECTONIC_CACHE_DIR", str(TOOLS / "cache" / "tectonic"))

    def run(cmd):
        try:
            p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout, errors="replace", env=env)
            return p.returncode, p.stdout + p.stderr
        except subprocess.TimeoutExpired:
            return 1, "LaTeX timed out"
    pdf, log_file = cwd / f"{stem}.pdf", cwd / f"{stem}.log"
    before = pdf.stat().st_mtime_ns if pdf.exists() else 0
    tool = Path(eng[0]).stem
    if tool == "tectonic":
        code, out = run([eng[0], "-X", "compile", "--untrusted", "--keep-logs", "--synctex", name])
    elif tool == "latexmk":
        code, out = run(["latexmk", "-pdf", "-no-shell-escape", "-interaction=nonstopmode", "-halt-on-error", name])
    else:
        opts = ["-interaction=nonstopmode", "-halt-on-error", "-no-shell-escape", "-synctex=1"]
        code, out = run([eng[0], *opts, name])
        if code == 0:
            run(["bibtex", stem])
            run([eng[0], *opts, name])
            code, out = run([eng[0], *opts, name])
    if code == 0 and pdf.exists() and pdf.stat().st_mtime_ns != before:
        return True, ""
    log = log_file.read_text(errors="replace") if log_file.exists() and "timed out" not in out else out
    return False, extract_errors(log if "\n!" in log or tool != "tectonic" else out + log)


def extract_errors(log: str, max_chars: int = 2500) -> str:
    lines = log.splitlines()
    chunks = []
    for i, line in enumerate(lines):
        if line.startswith(("!", "error:")) or "Error" in line:
            chunks.append("\n".join(lines[i:i + 6]))
    text = "\n---\n".join(chunks) or log[-max_chars:]
    return text[:max_chars]
