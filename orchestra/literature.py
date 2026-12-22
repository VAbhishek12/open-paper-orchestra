"""Free scholarly search + verification: Semantic Scholar, OpenAlex, arXiv.

Replaces the paper's "Gemini + Google Search grounding" discovery with free
APIs. Every candidate is *verified* against a real index (fuzzy title match,
must have an abstract, must predate the cutoff), exactly like the original
anti-hallucination step.
"""
from __future__ import annotations

import os
import re
import threading
import time
import unicodedata
import xml.etree.ElementTree as ET
from difflib import SequenceMatcher

import requests

UA = {"User-Agent": "open-paper-orchestra/0.1"}


class _RateLimiter:
    def __init__(self, min_interval: float):
        self.min_interval = min_interval
        self._last = 0.0
        self._lock = threading.Lock()

    def wait(self):
        with self._lock:
            delta = time.time() - self._last
            if delta < self.min_interval:
                time.sleep(self.min_interval - delta)
            self._last = time.time()


_s2_rl = _RateLimiter(1.1)
_oa_rl = _RateLimiter(0.15)
_arxiv_rl = _RateLimiter(3.0)


def _norm(t: str) -> str:
    t = unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9 ]", "", t.lower()).strip()


def title_ratio(a: str, b: str) -> float:
    return SequenceMatcher(None, _norm(a), _norm(b)).ratio() * 100


def _get(url, params=None, headers=None, rl=None, tries=3):
    for i in range(tries):
        if rl:
            rl.wait()
        try:
            r = requests.get(url, params=params, headers={**UA, **(headers or {})}, timeout=30)
        except requests.RequestException:
            time.sleep(2 * (i + 1))
            continue
        if r.status_code == 429:
            time.sleep(3 * (i + 1))
            continue
        if r.ok:
            return r
        return None
    return None


# ----------------------------------------------------------- Semantic Scholar
S2_FIELDS = "paperId,title,abstract,year,venue,authors,externalIds,publicationDate,citationCount"
_s2_disabled = False  # set when unauthenticated S2 keeps rate-limiting us


def _s2_paper(p: dict) -> dict:
    ext = p.get("externalIds") or {}
    return {
        "id": "s2:" + p["paperId"], "title": p.get("title") or "",
        "abstract": p.get("abstract") or "", "year": p.get("year"),
        "date": p.get("publicationDate") or (f"{p['year']}-01-01" if p.get("year") else None),
        "venue": p.get("venue") or "", "authors": [a.get("name", "") for a in p.get("authors") or []],
        "doi": ext.get("DOI"), "arxiv": ext.get("ArXiv"), "citations": p.get("citationCount") or 0,
        "source": "semantic_scholar",
    }


def s2_search(query: str, limit: int = 10) -> list[dict]:
    global _s2_disabled
    if _s2_disabled:
        return []
    key = os.environ.get("SEMANTIC_SCHOLAR_API_KEY")
    r = _get("https://api.semanticscholar.org/graph/v1/paper/search",
             params={"query": query, "limit": limit, "fields": S2_FIELDS},
             headers={"x-api-key": key} if key else None, rl=_s2_rl, tries=2 if not key else 4)
    if r is None:
        if not key:
            _s2_disabled = True  # shared unauthenticated pool is saturated; use OpenAlex
        return []
    return [_s2_paper(p) for p in r.json().get("data") or [] if p.get("paperId")]


# ------------------------------------------------------------------ OpenAlex
def _oa_abstract(inv: dict | None) -> str:
    if not inv:
        return ""
    pos = {}
    for word, idxs in inv.items():
        for i in idxs:
            pos[i] = word
    return " ".join(pos[i] for i in sorted(pos))


def _oa_paper(w: dict) -> dict:
    doi = (w.get("doi") or "").replace("https://doi.org/", "") or None
    arxiv = None
    for loc in w.get("locations") or []:
        url = ((loc.get("landing_page_url") or "") + " " + (loc.get("pdf_url") or ""))
        m = re.search(r"arxiv\.org/(?:abs|pdf)/(\d{4}\.\d{4,5})", url)
        if m:
            arxiv = m.group(1)
            break
    venue = ((w.get("primary_location") or {}).get("source") or {}).get("display_name") or ""
    return {
        "id": "oa:" + w["id"].rsplit("/", 1)[-1], "title": w.get("title") or "",
        "abstract": _oa_abstract(w.get("abstract_inverted_index")), "year": w.get("publication_year"),
        "date": w.get("publication_date"), "venue": venue,
        "authors": [a["author"]["display_name"] for a in w.get("authorships") or [] if a.get("author")],
        "doi": doi, "arxiv": arxiv, "citations": w.get("cited_by_count") or 0, "source": "openalex",
    }


def openalex_search(query: str, limit: int = 10) -> list[dict]:
    params = {"search": query, "per-page": limit}
    if os.environ.get("OPENALEX_MAILTO"):
        params["mailto"] = os.environ["OPENALEX_MAILTO"]
    r = _get("https://api.openalex.org/works", params=params, rl=_oa_rl)
    if r is None:
        return []
    return [_oa_paper(w) for w in r.json().get("results") or [] if w.get("title")]


# --------------------------------------------------------------------- arXiv
def arxiv_search(query: str, limit: int = 10) -> list[dict]:
    r = _get("http://export.arxiv.org/api/query",
             params={"search_query": f"all:{query}", "max_results": limit}, rl=_arxiv_rl)
    if r is None:
        return []
    ns = {"a": "http://www.w3.org/2005/Atom"}
    out = []
    for e in ET.fromstring(r.text).findall("a:entry", ns):
        aid = e.findtext("a:id", "", ns).rsplit("/", 1)[-1].split("v")[0]
        pub = e.findtext("a:published", "", ns)[:10]
        out.append({
            "id": "arxiv:" + aid, "title": " ".join(e.findtext("a:title", "", ns).split()),
            "abstract": " ".join(e.findtext("a:summary", "", ns).split()),
            "year": int(pub[:4]) if pub else None, "date": pub, "venue": "arXiv",
            "authors": [a.findtext("a:name", "", ns) for a in e.findall("a:author", ns)],
            "doi": None, "arxiv": aid, "citations": 0, "source": "arxiv",
        })
    return out


# ------------------------------------------------------------------- unified
def search(query: str, limit: int = 8) -> list[dict]:
    """Ask all three indexes and merge the answers. Each one misses papers the others have: OpenAlex is strong on
    published work, arXiv on the newest preprints."""
    found = []
    for fn in (s2_search, openalex_search, arxiv_search):
        try:
            found.append(fn(query, limit))
        except Exception:
            found.append([])
    return merge(p for res in found for p in res)


def merge(papers) -> list[dict]:
    """Drop repeats. The same paper often has a DOI in one index and only an arXiv id in another, so match on DOI,
    arXiv id or title, and fill gaps in the first copy from the later ones."""
    out: list[dict] = []
    seen: dict[str, dict] = {}
    for p in papers:
        ids = [k for k in ("doi:" + p["doi"].lower() if p.get("doi") else "",
                           "arxiv:" + p["arxiv"] if p.get("arxiv") else "",
                           "t:" + _norm(p["title"])[:80] if p.get("title") else "") if k]
        first = next((seen[k] for k in ids if k in seen), None)
        if first is None:
            first = p
            out.append(p)
        else:
            for f in ("doi", "arxiv", "abstract", "venue", "year", "date"):
                if not first.get(f) and p.get(f):
                    first[f] = p[f]
            first["citations"] = max(first.get("citations") or 0, p.get("citations") or 0)
        for k in ids:
            seen[k] = first
    return out


def verify_title(title: str, min_ratio: float = 70.0) -> dict | None:
    """Look a (possibly LLM-recalled) title up in real indexes."""
    best, best_r = None, 0.0
    for fn in (s2_search, openalex_search):
        try:
            cands = fn(title, 5)
        except Exception:
            cands = []
        for c in cands:
            r = title_ratio(title, c["title"])
            if r > best_r:
                best, best_r = c, r
        if best_r >= 90:
            break
    return best if best and best_r >= min_ratio else None


def passes_filters(p: dict, cutoff: str | None) -> bool:
    if not p.get("title") or len(p.get("abstract") or "") < 50:
        return False
    if cutoff and p.get("date") and p["date"] > cutoff:
        return False
    return True


def dedup_key(p: dict) -> str:
    if p.get("doi"):
        return "doi:" + p["doi"].lower()
    if p.get("arxiv"):
        return "arxiv:" + p["arxiv"]
    return "t:" + _norm(p["title"])[:80]


# ------------------------------------------------------------------- BibTeX
def make_bibkey(p: dict, used: set) -> str:
    last = _norm((p.get("authors") or ["anon"])[0].split()[-1] if p.get("authors") else "anon").replace(" ", "") or "anon"
    word = next((w for w in _norm(p["title"]).split() if len(w) > 3), "paper")
    base = f"{last}{p.get('year') or ''}{word}"
    key, i = base, 1
    while key in used:
        i += 1
        key = f"{base}{chr(ord('a') + i - 1)}"
    used.add(key)
    return key


def _bib_escape(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode()
    return s.replace("&", r"\&").replace("%", r"\%").replace("#", r"\#").replace("_", r"\_")


def to_bibtex(p: dict) -> str:
    authors = " and ".join(_bib_escape(a) for a in (p.get("authors") or [])[:20]) or "Anonymous"
    fields = [f"  title = {{{{{_bib_escape(p['title'])}}}}}", f"  author = {{{authors}}}"]
    if p.get("year"):
        fields.append(f"  year = {{{p['year']}}}")
    venue = p.get("venue") or ("arXiv" if p.get("arxiv") else "")
    if p.get("arxiv") and (not venue or "arxiv" in venue.lower()):
        fields.append(f"  journal = {{arXiv preprint arXiv:{p['arxiv']}}}")
        etype = "article"
    elif venue:
        fields.append(f"  booktitle = {{{_bib_escape(venue)}}}")
        etype = "inproceedings"
    else:
        etype = "misc"
    if p.get("doi"):
        fields.append(f"  doi = {{{_bib_escape(p['doi'])}}}")
    return f"@{etype}{{{p['bibkey']},\n" + ",\n".join(fields) + "\n}\n"
