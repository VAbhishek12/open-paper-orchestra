Open PaperOrchestra - LaTeX documents (IEEE format, single column)

Files
  project_documentation.tex   project documentation
  study_guide.tex             study guide: LLMs, agents, LangGraph, RAG, backend, evaluation, deployment,
                              Forward Deployed Engineering, interview questions, labs, research, source code appendix
  guide/                      the study guide's chapters (g01 ... g15)
  preamble.tex                shared packages, boxes and flowchart styles used by both documents
  code/                       copies of the key source files, shown in the study guide's appendix
  results_table.tex           measured results (generated from real runs)
  metrics_macros.tex          headline numbers used in the documents (generated)
  figures/                    dashboard screenshots
  compiled/                   ready-made PDFs of both documents

Overleaf
  1. New Project -> Upload Project -> choose the zip.
  2. Menu -> Compiler: pdfLaTeX.
  3. Menu -> Main document: study_guide.tex (or project_documentation.tex). Recompile.
  The flowcharts are drawn with TikZ, so they are built from source; no extra image files are needed.
  Both documents use IEEEtran with the "onecolumn" option.

Regenerating (from the repository root)
  python docs/make_results_table.py examples/sample_run runs/<your run>
  python docs/make_overleaf_zip.py
