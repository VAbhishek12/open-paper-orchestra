# Open PaperOrchestra: API + dashboard + LaTeX, runs on any Docker host (Render, Cloud Run, a VPS)
FROM python:3.11-slim

# LaTeX for all paper formats. pdflatex is used here, not Tectonic, because it can be told to read no file outside the
# paper's folder, which matters on a server where strangers edit papers. cm-super holds the sharp (vector) form of the
# standard fonts; without it some formats get blurry letters or do not build with microtype.
RUN apt-get update && apt-get install -y --no-install-recommends \
        texlive-latex-base texlive-latex-recommended texlive-latex-extra \
        texlive-fonts-recommended texlive-publishers texlive-science lmodern cm-super \
    && rm -rf /var/lib/apt/lists/*

# Run as a normal user, not root
RUN useradd -m -u 1000 user
USER user
ENV HOME=/home/user PATH=/home/user/.local/bin:$PATH \
    PYTHONUNBUFFERED=1 MPLBACKEND=Agg \
    RUNS_DIR=/home/user/app/runs MAX_CONCURRENT_JOBS=1 LATEX_ENGINE=pdflatex
# There is no draw.io app in this image, to keep it small. Diagrams keep the same layout, are drawn by matplotlib, and
# still come with a .drawio file that opens in draw.io.
WORKDIR /home/user/app

COPY --chown=user requirements.txt .
RUN pip install --no-cache-dir --user -r requirements.txt

COPY --chown=user . .
RUN mkdir -p runs

EXPOSE 7860
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:%s/api/health' % __import__('os').environ.get('PORT', '7860'))"
# Hosts like Render pass the port in $PORT
CMD ["sh", "-c", "exec python -m uvicorn server.app:app --host 0.0.0.0 --port ${PORT:-7860}"]
