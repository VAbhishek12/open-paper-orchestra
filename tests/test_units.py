"""Unit tests for the deterministic parts: LaTeX repair, JSON parsing, LLM fallback, literature, figures, metrics."""
import json

import pytest

from orchestra import figures as figmod
from orchestra import latex
from orchestra import literature as lit
from orchestra.llm import LLM, LLMError, extract_json, strip_fences
from orchestra.metrics import Tracker, quality_metrics


# ----------------------------------------------------------------- LaTeX
def test_sanitize_removes_unknown_citations_and_missing_figures():
    txt = r"See \citep{good2020, fake2099} and \citet{fake2099}. \includegraphics[width=1in]{figures/missing.png} 95% done"
    out = latex.sanitize(txt, {"good2020"}, {"real.png"})
    assert r"\citep{good2020}" in out and "fake2099" not in out
    assert "Figure unavailable" in out
    assert r"95\%" in out


def test_repair_tables_inserts_tabular():
    broken = "\\begin{table}[t]\n\\centering\n\\toprule\nA & B & C \\\\\n\\midrule\n1 & 2 & 3 \\\\\n\\end{table}"
    fixed = latex.repair_tables(broken)
    assert r"\begin{tabular}{lcc}" in fixed and r"\end{tabular}" in fixed and r"\bottomrule" in fixed


def test_markdown_bullets_and_bold_become_latex():
    out = latex.markdown_to_latex("Intro\n- **Fast**: yes\n- Cheap\nEnd")
    assert r"\begin{itemize}" in out and r"\item \textbf{Fast}: yes" in out and r"\end{itemize}" in out


def test_clean_headings_drops_duplicate_title():
    out = latex.clean_headings("\\subsection{Method}\nText\n\\subsubsection{Router}\nMore", "Method")
    assert out.startswith("Text") and r"\subsection{Router}" in out


def test_assemble_keeps_preamble_and_sections():
    tpl = "\\documentclass{article}\n\\usepackage{natbib}\n\\title{X}\n\\begin{document}\nold\n\\end{document}"
    tex = latex.assemble(tpl, "New Title", "Abs", {"method": "M text", "introduction": "I text"})
    assert "\\title{New Title}" in tex and "old" not in tex
    assert tex.index("Introduction") < tex.index("Method")
    assert "plainnat" in tex


# ----------------------------------------------------------------- LLM utils
@pytest.mark.parametrize("raw,expected", [
    ('{"a": 1}', {"a": 1}),
    ('```json\n{"a": 2}\n```', {"a": 2}),
    ('Sure! Here it is: {"a": 3} hope that helps', {"a": 3}),
    ("no json here", None),
])
def test_extract_json(raw, expected):
    assert extract_json(raw) == expected


def test_strip_fences():
    assert strip_fences("```latex\n\\section{A}\n```") == "\\section{A}"


def test_llm_falls_back_to_next_model_and_tracks(monkeypatch):
    tr = Tracker()
    llm = LLM(["groq:bad", "ollama:good"], role="writer", tracker=tr, keys={"GROQ_API_KEY": "x"})

    def fake_post(spec, *a, **k):
        if spec == "groq:bad":
            raise LLMError("fatal 404: model not found")
        return "hello", {"prompt_tokens": 10, "completion_tokens": 2}
    monkeypatch.setattr(llm, "_post", fake_post)
    assert llm.chat("hi") == "hello"
    s = tr.summary()
    assert s["llm_calls"] == 2 and s["llm_failures"] == 1 and s["fallbacks"] == 1
    assert s["per_agent"]["writer"]["prompt_tokens"] == 10


def test_llm_available_respects_keys(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    llm = LLM(["gemini:x", "ollama:y"])
    assert llm.available() == ["ollama:y"]
    assert LLM(["gemini:x"], keys={"GEMINI_API_KEY": "k"}).available() == ["gemini:x"]


# ----------------------------------------------------------------- literature
PAPER = {"title": "Attention Is All You Need", "abstract": "x" * 80, "year": 2017,
         "authors": ["Ashish Vaswani", "Noam Shazeer"], "venue": "NeurIPS", "doi": "10.5555/3295222",
         "date": "2017-06-12"}


def test_filters_and_dedup():
    assert lit.passes_filters(PAPER, None)
    assert not lit.passes_filters(PAPER, "2016-01-01")             # after the cutoff
    assert not lit.passes_filters({**PAPER, "abstract": "short"}, None)
    assert lit.dedup_key(PAPER) == lit.dedup_key({**PAPER, "title": "different"})  # same DOI


def test_bibkey_and_bibtex():
    used = set()
    k1, k2 = lit.make_bibkey(PAPER, used), lit.make_bibkey(PAPER, used)
    assert k1 == "vaswani2017attention" and k2 != k1
    bib = lit.to_bibtex({**PAPER, "bibkey": k1})
    assert bib.startswith("@inproceedings{vaswani2017attention") and "doi = {10.5555/3295222}" in bib


def test_verify_title_uses_fuzzy_match(monkeypatch):
    monkeypatch.setattr(lit, "s2_search", lambda q, n: [PAPER])
    for other in ("openalex_search", "crossref_search"):
        monkeypatch.setattr(lit, other, lambda q, n: [])
    monkeypatch.setattr(lit, "arxiv_search", lambda q, n, field="all": [])
    assert lit.verify_title("attention is all you need")["year"] == 2017
    assert lit.verify_title("A totally unrelated paper about frogs") is None


# ----------------------------------------------------------------- figures
def test_render_chart_and_diagram(tmp_path):
    chart = {"type": "grouped_bar", "categories": ["A", "B"], "series": {"ours": [1, 2], "base": [0.5, 1.5]},
             "xlabel": "x", "ylabel": "y", "highlight": "ours"}
    figmod.render(chart, "chart", tmp_path / "c.png", "16:9")
    diag = {"nodes": [{"id": "a", "label": "Input"}, {"id": "b", "label": "Model"}, {"id": "c", "label": "Loss"}],
            "edges": [["a", "b"], ["b", "c"], ["c", "b", "grad"]]}
    figmod.render(diag, "diagram", tmp_path / "d.png", "16:9")
    assert (tmp_path / "c.png").stat().st_size > 1000 and (tmp_path / "d.png").stat().st_size > 1000


# ----------------------------------------------------------------- metrics
def test_quality_metrics_on_fake_run(tmp_path):
    (tmp_path / "citations.json").write_text(json.dumps([{"bibkey": "a2020x", "abstract": "y", "source": "openalex"},
                                                          {"bibkey": "b2021y", "abstract": "y", "source": "arxiv"}]))
    (tmp_path / "paper_final.tex").write_text("\\begin{document} words here \\citep{a2020x} \\end{document}")
    (tmp_path / "draft_v0.json").write_text(json.dumps({"abstract": "", "sections": {"i": "\\citep{a2020x,zz}"}}))
    (tmp_path / "reviews").mkdir()
    (tmp_path / "reviews" / "review_v0.json").write_text(json.dumps({"overall": 6, "scores": {}, "weaknesses": []}))
    q = quality_metrics(tmp_path)
    assert q["citations"]["in_bibliography"] == 2 and q["citations"]["cited_in_paper"] == 1
    assert q["citations"]["citation_coverage"] == 0.5
    assert q["citations"]["hallucinated_keys_removed"] == 1 and q["citations"]["citation_precision"] == 0.5
    assert q["review"]["history"] == [6]


def test_tracker_stage_timing():
    tr = Tracker()
    with tr.stage("outline"):
        pass
    with pytest.raises(ValueError):
        with tr.stage("writing"):
            raise ValueError("boom")
    s = tr.summary()["stages"]
    assert s["outline"]["status"] == "done" and s["writing"]["status"] == "error"


def test_mcp_server_exposes_tools():
    import asyncio

    from orchestra.mcp_server import mcp
    names = {t.name for t in asyncio.run(mcp.list_tools())}
    assert {"search_literature", "verify_citation", "render_figure", "write_paper", "paper_status"} <= names



def test_fix_column_counts_widens_spec():
    t = "\\begin{tabular}{lcc}\nA & B & C & D \\\\\n1 & 2 & 3 & 4 \\\\\n\\end{tabular}"
    assert "\\begin{tabular}{lccc}" in latex.fix_column_counts(t)
    ok = "\\begin{tabular}{p{2cm}c}\na & b \\\\\n\\end{tabular}"
    assert latex.fix_column_counts(ok) == ok



def test_clean_abstract_drops_heading_the_model_added():
    assert latex.clean_abstract("\\subsection{Abstract}\nWe propose X.") == "We propose X."
    assert latex.clean_abstract("\\textbf{Abstract:} We propose X.") == "We propose X."
    assert latex.clean_abstract("Abstract: We propose X.") == "We propose X."
    assert latex.clean_abstract("Abstractions help. We propose X.") == "Abstractions help. We propose X."


def test_a_missing_equation_label_is_put_on_the_right_equation():
    from orchestra.editor import add_equation_labels, check_labels
    draft = {"abstract": "", "sections": {
        "method": "\\begin{equation}\na=b\n\\end{equation}\nBy \\eqref{eq:route} it holds.\n"
                  "\\begin{equation}\nc=d\n\\end{equation}\n"
                  "See \\eqref{eq:loss} and \\eqref{eq:route}.",
        "conclusion": "As \\eqref{eq:route} says."}}
    assert add_equation_labels(draft) == ["eq:route", "eq:loss"]
    text = draft["sections"]["method"]
    assert text.index("\\label{eq:route}") < text.index("a=b") < text.index("\\label{eq:loss}") < text.index("c=d")
    assert not check_labels(draft) and add_equation_labels(draft) == []


LOG_TABLE = """| Method | PIQA | GSM8K | Avg |
|---|---|---|---|
| Full FT | 82.4 | 35.2 | 73.1 |
| LoRA | 79.9 | 31.6 | 71.6 |
| RouteLoRA | 83.8 | 36.8 | 75.6 |"""


def test_real_numbers_in_the_wrong_row_are_put_right():
    from orchestra import facts
    tex = r"""\begin{tabular}{lccc}
\toprule
\textbf{Method} & PIQA & GSM8K & Average (\%) \\
\midrule
Full fine-tuning & 79.9 & 35.2 & 73.1 \\
LoRA \citep{hu2021lora} & 82.4 & 31.60 & 71.6 \\
\cmidrule(lr){2-4}
RouteLoRA (ours) & \textbf{83.8} & \textbf{31.6} & \textbf{75.6} \\
Other & 79.9 & 1.0 & 2.0 \\
\end{tabular}"""
    new, notes = facts.fix_tables(tex, LOG_TABLE)
    assert len(notes) == 3 and "Full fine-tuning & 82.4 &" in new and "lora} & 79.9 & 31.60" in new
    assert r"\textbf{36.8}" in new and "Other & 79.9 & 1.0 & 2.0" in new
    assert facts.fix_tables(new, LOG_TABLE) == (new, [])


def test_tables_with_rows_and_columns_swapped_and_unclear_names():
    from orchestra import facts
    tex = r"\begin{tabular}{lcc} Task & Full FT & LoRA \\ PIQA & 79.9 & 79.9 \\ GSM8K & 35.2 & 31.6 \\ \end{tabular}"
    new, notes = facts.fix_tables(tex, LOG_TABLE)
    assert notes and "PIQA & 82.4 & 79.9" in new
    twice = LOG_TABLE + "\n\n" + LOG_TABLE.replace("82.4", "50.0")  # the same names with other values: leave it alone
    assert "PIQA & 79.9 & 79.9" in facts.fix_tables(tex, twice)[0]


def test_a_chart_with_values_of_another_row_is_refused():
    from orchestra import facts
    spec = {"categories": ["PIQA", "GSM8K"], "series": {"Full FT": [79.9, 35.2], "LoRA": [79.9, 31.6]}}
    assert facts.misplaced_values(spec, LOG_TABLE) == ["Full FT, PIQA must be 82.4, not 79.9"]


def test_a_number_from_a_sentence_of_the_log_is_left_alone():
    from orchestra import facts
    log = LOG_TABLE + "\n\n## Second model\n- LoRA 76.2, RouteLoRA 78.9. One expert gets 80% of the tokens."
    tex = r"\begin{tabular}{lc} Method & Avg \\ LoRA & 76.2 \\ RouteLoRA & 78.9 \\ \end{tabular}"
    assert facts.fix_tables(tex, log) == (tex, [])
    assert facts.misplaced_values({"categories": ["LoRA"], "series": {"Avg": [76.2]}}, log) == []
    assert "& 71.6" in facts.fix_tables(tex.replace("76.2", "80.0"), log)[0]


def test_headings_have_no_full_stop():
    out = latex.clean_headings("\\subsection{Routed computation.}\nText.", "Related Work")
    assert out == "\\subsection{Routed computation}\nText."


def test_a_rewrite_cannot_lose_figures_or_tables():
    from orchestra.agents import keep_floats
    fig = "\\begin{figure}[t]\n\\includegraphics[width=1cm]{figures/a.png}\n\\label{fig:a}\n\\end{figure}"
    tab = "\\begin{table*}[t]\n\\label{tab:b}\n\\begin{tabular}{l}x\\end{tabular}\n\\end{table*}"
    old = f"See Figure~\\ref{{fig:a}}.\n\n{fig}\n\n{tab}\n\nEnd."
    assert keep_floats(old, old) == (old, [])
    new, back = keep_floats(old, "Better, see Figure~\\ref{fig:a}.\n\nLast words.")
    assert back == ["fig:a", "tab:b"] and new.count(fig) == 1 and new.count(tab) == 1
    assert new.index("Better") < new.index(fig) < new.index("Last words") < new.index(tab)
    moved = f"{tab}\n\nText.\n\n{fig}"
    assert keep_floats(old, moved) == (moved, [])


def test_every_citation_command_is_checked_and_changed():
    r"""\Citet (start of a sentence) and notes like \citep[see][]{x} were once missed by the check and by the format change."""
    from orchestra import editor, formats, metrics
    text = r"\Citet{a} say. So \citep[see][p. 2]{a,b}, \citealp{b}, \Citeauthor{a}, \cite{a}."
    papers = [{"bibkey": "a", "authors": ["Ann Lee"], "year": 2024}]
    assert editor.cite_keys(text) == metrics._cite_keys(text) == {"a", "b"}
    clean = latex.sanitize(text, {"a"}, set())
    assert "b}" not in clean and r"\Citet{a}" in clean and r"\citep[see][p. 2]{a}" in clean
    plain = formats.plain_cites(clean, papers)
    assert plain.startswith(r"Lee~\cite{a} say") and "itet" not in plain and "itep" not in plain and "iteauthor" not in plain
