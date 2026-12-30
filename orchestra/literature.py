"""Free scholarly search + verification: Semantic Scholar, OpenAlex, arXiv.

Replaces the paper's "Gemini + Google Search grounding" discovery with free
APIs. Every candidate is *verified* against a real index (fuzzy title match,
must have an abstract, must predate the cutoff), exactly like the original
anti-hallucination step.
"""
from __future__ import annotations

import html
import os
import re
import threading
import time
import unicodedata
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, wait
from difflib import SequenceMatcher

import requests

from .net import wait_online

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
_cr_rl = _RateLimiter(1.1)
_closed: dict[str, float] = {}  # index -> time from which it may be asked again


def _norm(t: str) -> str:
    t = unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9 ]", "", t.lower()).strip()


def title_ratio(a: str, b: str) -> float:
    return SequenceMatcher(None, _norm(a), _norm(b)).ratio() * 100


def _get(url, params=None, headers=None, rl=None, tries=3, index=""):
    for i in range(tries):
        if _closed.get(index, 0) > time.time():
            return None  # it refused us a moment ago; the other indexes answer meanwhile
        if rl:
            rl.wait()
        try:
            r = requests.get(url, params=params, headers={**UA, **(headers or {})}, timeout=30)
        except requests.RequestException as e:
            if not (isinstance(e, requests.ConnectionError) and wait_online()):
                time.sleep(2 * (i + 1))
            continue
        if r.status_code == 429:
            if index and ("budget" in r.text or i == tries - 1):  # today's free amount is used up, or a shared limit is full
                _closed[index] = time.time() + (3600 if "budget" in r.text else 90)
                return None
            time.sleep(3 * (i + 1))
            continue
        if r.ok:
            return r
        return None
    return None


# ----------------------------------------------------------- Semantic Scholar
S2_FIELDS = "paperId,title,abstract,year,venue,authors,externalIds,publicationDate,citationCount"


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
    key = os.environ.get("SEMANTIC_SCHOLAR_API_KEY")
    r = _get("https://api.semanticscholar.org/graph/v1/paper/search",
             params={"query": query, "limit": limit, "fields": S2_FIELDS},
             headers={"x-api-key": key} if key else None, rl=_s2_rl, tries=2 if not key else 4, index="" if key else "s2")
    if r is None:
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


def _oa_key() -> dict:
    """A free key gives this project its own daily amount. Without one, everybody behind the same address shares one."""
    return {name: os.environ[env] for env, name in (("OPENALEX_API_KEY", "api_key"), ("OPENALEX_MAILTO", "mailto"))
            if os.environ.get(env)}


def openalex_search(query: str, limit: int = 10) -> list[dict]:
    r = _get("https://api.openalex.org/works", rl=_oa_rl, index="openalex",
             params={"search": query, "per-page": limit, **_oa_key()})
    if r is None:
        return []
    return [_oa_paper(w) for w in r.json().get("results") or [] if w.get("title")]


# ------------------------------------------------------------------ Crossref
def _cr_paper(w: dict) -> dict:
    parts = ((w.get("issued") or {}).get("date-parts") or [[None]])[0]
    date = "-".join(f"{int(x):02d}" for x in (parts + [1, 1])[:3]) if parts and parts[0] else None
    doi = w.get("DOI")
    arx = re.match(r"10\.48550/arxiv\.(\d{4}\.\d{4,5})", doi or "", flags=re.I)
    clean = lambda t: " ".join(html.unescape(re.sub(r"<[^>]+>", " ", t or "")).split())  # noqa: E731
    return {
        "id": "cr:" + str(doi), "title": clean((w.get("title") or [""])[0]),
        "abstract": re.sub(r"^Abstract\s+", "", clean(w.get("abstract"))), "year": parts[0] if parts else None, "date": date,
        "venue": clean((w.get("container-title") or [""])[0]),
        "authors": [" ".join(x for x in (a.get("given"), a.get("family")) if x) for a in w.get("author") or []],
        "doi": doi, "arxiv": arx.group(1) if arx else None, "citations": w.get("is-referenced-by-count") or 0,
        "source": "crossref",
    }


CR_TYPES = {"journal-article", "proceedings-article", "posted-content", "book-chapter", "book", "monograph"}


def crossref_search(query: str, limit: int = 10) -> list[dict]:
    """The register behind most DOIs: IEEE, ACM, Springer, Elsevier. No key needed. Many records have no abstract."""
    r = _get("https://api.crossref.org/works", rl=_cr_rl, index="crossref", params={
        "query.bibliographic": query, "rows": limit * 2,
        "select": "DOI,title,author,issued,container-title,abstract,is-referenced-by-count,type"})
    if r is None:
        return []
    items = [w for w in r.json()["message"]["items"] if w.get("type") in CR_TYPES and w.get("title") and w.get("author")]
    return [_cr_paper(w) for w in items[:limit]]


# --------------------------------------------------------------------- arXiv
def arxiv_search(query: str, limit: int = 10, field: str = "all", newest: bool = False) -> list[dict]:
    """field: "all", "ti" (title) or "id" (arXiv numbers). newest: latest papers first instead of best match."""
    params = {"id_list": query} if field == "id" else {"search_query": f"{field}:{query}"}
    if newest:
        words = [w for w in re.findall(r"[A-Za-z0-9-]+", query) if len(w) > 3][:4]
        params = {"search_query": " AND ".join(f"abs:{w}" for w in words), "sortBy": "submittedDate",
                  "sortOrder": "descending"}
    r = _get("http://export.arxiv.org/api/query", params={**params, "max_results": limit}, rl=_arxiv_rl)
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
def search(query: str, limit: int = 8, patience: float | None = None) -> list[dict]:
    """Ask all four indexes at the same time and merge the answers. Each one misses papers the others have: OpenAlex is
    strong on published work, Crossref on IEEE and ACM, arXiv on the newest preprints. With `patience`, answers that need
    longer are left out, so that a person at the screen does not wait for the slowest index."""
    pool = ThreadPoolExecutor(4)
    jobs = [pool.submit(fn, query, limit) for fn in (s2_search, openalex_search, arxiv_search, crossref_search)]
    done, _late = wait(jobs, timeout=patience)
    if not any(j.result() for j in done if not j.exception()):
        done, _late = wait(jobs, timeout=patience and patience * 2)  # nothing yet: better late than empty
    pool.shutdown(wait=False)
    return merge(p for j in jobs if j in done and not j.exception() for p in j.result())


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
    best, best_r, same = None, 0.0, []
    in_title = re.sub(r'["\\]', " ", title)
    for fn in (s2_search, openalex_search, lambda _t, n: arxiv_search(f'"{in_title}"', n, field="ti"),
               crossref_search):
        try:
            cands = fn(title, 5)
        except Exception:
            cands = []
        for c in cands:
            r = title_ratio(title, c["title"])
            if r > best_r:
                best, best_r = c, r
            if r >= 90:
                same.append(c)
        if any(len(c.get("abstract") or "") >= 50 for c in same):
            break  # a record without a summary is not enough: nothing could be checked against it
    if same:
        same.sort(key=lambda c: -len(c.get("abstract") or "") if best_r < 98 else -title_ratio(title, c["title"]))
        best = merge([{**c, "title": same[0]["title"]} for c in same])[0]
    return best if best and best_r >= min_ratio else None


# ------------------------------------------------- references the author brings
def parse_references(text: str) -> list[dict]:
    """Read BibTeX (what Google Scholar gives under Cite > BibTeX) or one title, DOI or arXiv link per line."""
    out = []
    if re.search(r"^\s*@\w+\s*\{", text or "", flags=re.M):
        for entry in re.split(r"(?m)^\s*(?=@\w+\s*\{)", text):
            def field(name, entry=entry):
                m = re.search(rf"\b{name}\s*=\s*", entry, flags=re.I)
                if not m:
                    return ""
                rest = entry[m.end():]
                if rest[:1] == "{":
                    depth = 0
                    for i, ch in enumerate(rest):
                        depth += (ch == "{") - (ch == "}")
                        if depth == 0:
                            return " ".join(re.sub(r"[{}]", "", rest[1:i]).split())
                m = re.match(r'"([^"]*)"|(\w+)', rest)
                return " ".join((m.group(1) or m.group(2) or "").split()) if m else ""
            if field("title"):
                ids = " ".join(field(f) for f in ("journal", "eprint", "url", "note", "howpublished"))
                arx = re.search(r"(?<!\d)(\d{4}\.\d{4,5})(?!\d)", ids)
                out.append({"title": field("title"), "doi": field("doi") or None, "arxiv": arx.group(1) if arx else None})
        return out
    for line in (text or "").splitlines():
        line = line.strip(" -*\t")
        doi, arx = re.search(r"\b10\.\d{4,9}/\S+", line), re.search(r"arxiv\S*?(\d{4}\.\d{4,5})", line, flags=re.I)
        if doi or arx:
            out.append({"title": "", "doi": doi.group(0).rstrip(".,)") if doi else None, "arxiv": arx.group(1) if arx else None})
        elif len(line) > 12:
            out.append({"title": line, "doi": None, "arxiv": None})
    return out


def find_reference(ref: dict) -> dict | None:
    """The indexed record of a paper the author named. Without one we have no abstract, so nothing to check a claim against."""
    p = None
    if ref.get("arxiv"):
        p = next(iter(arxiv_search(ref["arxiv"], 1, field="id")), None)
    if p is None and ref.get("doi"):
        r = _get(f"https://api.openalex.org/works/doi:{ref['doi']}", params=_oa_key(), rl=_oa_rl, index="openalex")
        p = _oa_paper(r.json()) if r is not None else None
        if p is None:
            r = _get(f"https://api.crossref.org/works/{ref['doi']}", rl=_cr_rl, index="crossref")
            p = _cr_paper(r.json()["message"]) if r is not None else None
    if p is not None and ref.get("title") and title_ratio(ref["title"], p["title"]) < 60:
        p = None  # the number belongs to another paper
    if (p is None or len(p.get("abstract") or "") < 50) and (ref.get("title") or p):
        p = verify_title(ref.get("title") or p["title"], 85) or p
    return p


def scholar_url(title: str) -> str:
    """A link for people. Google Scholar has no API and its rules do not allow programs to search it."""
    from urllib.parse import quote_plus
    return "https://scholar.google.com/scholar?q=" + quote_plus(f'"{title}"')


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
