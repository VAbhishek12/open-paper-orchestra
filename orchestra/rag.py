"""Retrieval-augmented generation (RAG) over the papers the system is about to cite.

fetch full text (arXiv) -> chunk -> index (BM25, plus embeddings if available)
-> retrieve the best passages for each section -> put them in the writer's prompt.

Everything works with keyword search alone. Embeddings are an optional upgrade:
set cfg["rag"]["embeddings"] to a list such as ["nvidia:nvidia/nemotron-3.5-embed-8b"]; the first one that answers is used.
Both rankings are merged with Reciprocal Rank Fusion (RRF).
"""
from __future__ import annotations

import json
import math
import re
import threading
import time
from collections import Counter
from pathlib import Path

import requests

from . import guard
from .literature import UA, _RateLimiter
from .llm import PROVIDERS, costs_money

DEFAULTS = {"enabled": True, "fulltext_papers": 12, "top_k": 4, "chunk_words": 180,
            "overlap_words": 40, "max_per_paper": 2, "embeddings": None}

_pdf_rl = _RateLimiter(3.0)  # arXiv asks for at most one request every 3 seconds
_MAX_PDF_BYTES = 12_000_000
_STOP = set("the a an and or of to in on for with is are was were be by as at it its this that these those we our "
            "from can which not has have but also into than then such their they".split())


def settings(cfg: dict) -> dict:
    return {**DEFAULTS, **(cfg.get("rag") or {})}


def tokenize(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(w) > 1 and w not in _STOP]


def chunk_text(text: str, size: int = 180, overlap: int = 40) -> list[str]:
    """Overlapping word windows, so a sentence cut at one border is whole in the next chunk."""
    words = (text or "").split()
    step = max(1, size - overlap)
    chunks = []
    for start in range(0, len(words), step):
        chunks.append(" ".join(words[start:start + size]))
        if start + size >= len(words):
            break
    return chunks


def clean_fulltext(text: str) -> str:
    """Join hyphenated line breaks and drop the reference list (it pollutes keyword search)."""
    text = re.sub(r"-\n(?=[a-z])", "", text)
    heads = [m.start() for m in re.finditer(r"\n\s*(?:\d+\.?\s*)?(?:References|REFERENCES|Bibliography)\s*\n", text)]
    if heads and heads[-1] > len(text) * 0.4:
        text = text[:heads[-1]]
    return re.sub(r"\s+", " ", text).strip()


def fetch_fulltext(paper: dict, cache_dir: Path) -> str:
    """Full text of an arXiv paper, cached on disk. Returns "" if it is not on arXiv or fails."""
    aid = paper.get("arxiv")
    if not aid or not re.fullmatch(r"\d{4}\.\d{4,5}", str(aid)):
        return ""
    cached = cache_dir / f"{aid}.txt"
    if cached.exists():
        return cached.read_text(encoding="utf-8")
    _pdf_rl.wait()
    try:
        r = requests.get(f"https://arxiv.org/pdf/{aid}", headers=UA, timeout=60)
        if not r.ok or not r.content.startswith(b"%PDF") or len(r.content) > _MAX_PDF_BYTES:
            return ""
        import pymupdf
        with pymupdf.open(stream=r.content, filetype="pdf") as doc:
            text = clean_fulltext("\n".join(page.get_text() for page in doc))
    except Exception:  # network or broken PDF: the abstract is still indexed
        return ""
    cache_dir.mkdir(parents=True, exist_ok=True)
    cached.write_text(text, encoding="utf-8")
    return text


class BM25:
    """Okapi BM25, the standard keyword ranking function."""

    def __init__(self, docs: list[list[str]], k1: float = 1.5, b: float = 0.75):
        self.k1, self.b = k1, b
        self.tf = [Counter(d) for d in docs]
        self.len = [len(d) for d in docs]
        self.avg = sum(self.len) / len(docs) if docs else 0.0
        df = Counter(w for d in docs for w in set(d))
        self.idf = {w: math.log(1 + (len(docs) - n + 0.5) / (n + 0.5)) for w, n in df.items()}

    def rank(self, query: list[str]) -> list[int]:
        scores = []
        for i, tf in enumerate(self.tf):
            norm = self.k1 * (1 - self.b + self.b * self.len[i] / (self.avg or 1))
            s = sum(self.idf.get(w, 0) * tf[w] * (self.k1 + 1) / (tf[w] + norm) for w in query if w in tf)
            if s > 0:
                scores.append((s, i))
        return [i for _, i in sorted(scores, key=lambda x: (-x[0], x[1]))]


def make_embedders(specs: str | list | None, keys: dict | None = None) -> list:
    """One embedder for every "provider:model" that can be used here, in order of preference."""
    specs = [specs] if isinstance(specs, str) else specs or []
    return [e for e in (make_embedder(s, keys) for s in specs) if e]


def make_embedder(spec: str | None, keys: dict | None = None):
    """Return `texts -> vectors` for "provider:model", or None if that provider has no key."""
    if not spec:
        return None
    import os
    provider, _, model = spec.partition(":")
    if provider not in PROVIDERS or not model:
        return None
    base, env = PROVIDERS[provider]
    key = (keys or {}).get(env) or os.environ.get(env or "") if env else "ollama"
    if not key or costs_money(spec):
        return None
    url = base.rstrip("/") + "/embeddings"

    def embed(texts: list[str]) -> list[list[float]]:
        out = []
        for i in range(0, len(texts), 32):
            for attempt in range(3):  # a dropped connection or a busy server should not switch RAG off for the run
                try:
                    r = requests.post(url, headers={"Authorization": f"Bearer {key}"},
                                      json={"model": model, "input": texts[i:i + 32]}, timeout=60)
                    if r.status_code == 429 or r.status_code >= 500:
                        raise requests.HTTPError(f"retryable {r.status_code}", response=r)
                    r.raise_for_status()
                    break
                except (requests.ConnectionError, requests.Timeout, requests.HTTPError) as e:
                    code = getattr(getattr(e, "response", None), "status_code", None)
                    if attempt == 2 or (code is not None and code < 500 and code != 429):
                        raise
                    time.sleep(2 * (attempt + 1))
            out += [d["embedding"] for d in r.json()["data"]]
        return out
    embed.spec = spec
    return embed


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    return dot / ((math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))) or 1.0)


def rrf(rankings: list[list[int]], k: int = 60) -> list[int]:
    """Reciprocal Rank Fusion: a chunk scores 1/(k+rank) in every list it appears in."""
    score: dict[int, float] = {}
    for ranking in rankings:
        for pos, i in enumerate(ranking):
            score[i] = score.get(i, 0.0) + 1.0 / (k + pos + 1)
    return sorted(score, key=lambda i: (-score[i], i))


class Index:
    def __init__(self, chunks: list[dict], embedder=None, log=print):
        self.chunks = chunks  # [{"key": bibkey, "title": ..., "text": ...}]
        self.bm25 = BM25([tokenize(c["title"] + " " + c["text"]) for c in chunks])
        self.embedder, self.vectors = None, None
        self.queries: list[dict] = []
        self._lock = threading.Lock()
        for emb in (embedder if isinstance(embedder, list) else [embedder] if embedder else []) if chunks else []:
            name = getattr(emb, "spec", "embeddings")
            try:
                self.vectors, self.embedder = emb([c["text"] for c in chunks]), emb
                log(f"   [rag] keyword and meaning search ready ({len(chunks)} passages, {name})")
                break
            except Exception as e:
                log(f"   [rag] {name} unavailable: {str(e)[:80]}")
        if chunks and not self.vectors:
            log("   [rag] using keyword search only")

    @property
    def mode(self) -> str:
        return "hybrid" if self.vectors else "bm25"

    def search(self, query: str, k: int = 4, max_per_paper: int = 2) -> list[dict]:
        rankings = [self.bm25.rank(tokenize(query))[:50]]
        if self.vectors:
            try:
                q = self.embedder([query])[0]
                order = sorted(range(len(self.chunks)), key=lambda i: -_cosine(q, self.vectors[i]))
                rankings.append(order[:50])
            except Exception:
                pass
        hits, per_paper = [], Counter()
        for i in rrf(rankings):
            key = self.chunks[i]["key"]
            if per_paper[key] >= max_per_paper:  # keep the evidence varied
                continue
            per_paper[key] += 1
            hits.append(self.chunks[i])
            if len(hits) == k:
                break
        with self._lock:
            self.queries.append({"query": query[:300], "hits": [h["key"] for h in hits]})
        return hits


def build_corpus(papers: list[dict], cfg: dict, cache_dir: Path, log=print) -> tuple[list[dict], dict]:
    """Chunk every selected paper: abstract for all, full text for the closest arXiv ones."""
    s = settings(cfg)
    arxiv = sorted((p for p in papers if p.get("arxiv")),
                   key=lambda p: (-(p.get("relevance") or 0), -(p.get("citations") or 0)))
    full = {}
    for p in arxiv[:s["fulltext_papers"]]:
        text = fetch_fulltext(p, cache_dir)
        if text and cfg.get("guard", True):
            text, gone = guard.clean(text)
            if gone:
                log(f"   [guard] {p['title'][:50]}: {len(gone)} sentences spoke to an AI and were taken out")
        if text:
            full[p["bibkey"]] = text
            log(f"   [rag] full text: {p['title'][:60]}")
    chunks = []
    for p in papers:
        parts = [p.get("abstract") or ""] if p.get("abstract") else []
        if p["bibkey"] in full:
            parts += chunk_text(full[p["bibkey"]], s["chunk_words"], s["overlap_words"])
        chunks += [{"key": p["bibkey"], "title": p["title"], "text": t} for t in parts]
    return chunks, {"papers_indexed": len(papers), "papers_fulltext": len(full), "chunks": len(chunks)}


def save_corpus(chunks: list[dict], path: Path) -> None:
    path.write_text(json.dumps(chunks, ensure_ascii=False), encoding="utf-8")


def evidence_block(index: Index | None, query: str, cfg: dict) -> str:
    """Prompt text with retrieved passages, or "" when RAG is off."""
    if index is None or not index.chunks:
        return ""
    s = settings(cfg)
    hits = index.search(query, s["top_k"], s["max_per_paper"])
    if not hits:
        return ""
    body = "\n".join(f"[{h['key']}] {' '.join(h['text'].split()[:s['chunk_words']])}" for h in hits)
    return ("\n## EVIDENCE PASSAGES retrieved from the cited papers\n"
            "These describe OTHER people's work. Use them to describe that work accurately and cite the key in "
            "brackets. Their numbers are not our results.\n"
            f"{guard.fence(body, 'passages from published papers', cfg.get('guard', True))}\n")
