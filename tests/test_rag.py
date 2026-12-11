from orchestra import rag


def test_chunk_text_overlaps():
    words = [f"w{i}" for i in range(100)]
    chunks = rag.chunk_text(" ".join(words), size=40, overlap=10)
    assert chunks[0].split()[-10:] == chunks[1].split()[:10]
    assert chunks[-1].split()[-1] == "w99"


def test_clean_fulltext_drops_references():
    text = "Intro text.\n" * 50 + "\nReferences\n[1] Someone. A paper. 2020."
    assert "Someone" not in rag.clean_fulltext(text)


def test_bm25_ranks_relevant_chunk_first():
    docs = [rag.tokenize(t) for t in ["cats sleep on sofas", "mixture of experts routing for language models",
                                      "weather in spring"]]
    assert rag.BM25(docs).rank(rag.tokenize("expert routing"))[0] == 1


def test_rrf_merges_rankings():
    assert rag.rrf([[0, 1, 2], [1, 0, 2]])[:2] in ([0, 1], [1, 0])
    assert rag.rrf([[2, 1], [2, 0]])[0] == 2


def test_index_limits_chunks_per_paper_and_logs_queries():
    chunks = [{"key": "a", "title": "Routing", "text": f"expert routing part {i}"} for i in range(5)]
    chunks.append({"key": "b", "title": "Other", "text": "expert routing baseline"})
    idx = rag.Index(chunks)
    hits = idx.search("expert routing", k=4, max_per_paper=2)
    assert [h["key"] for h in hits].count("a") == 2 and "b" in [h["key"] for h in hits]
    assert idx.mode == "bm25" and idx.queries[0]["hits"]


def test_evidence_block_empty_without_index():
    assert rag.evidence_block(None, "q", {}) == ""
    block = rag.evidence_block(rag.Index([{"key": "k1", "title": "T", "text": "sparse experts"}]), "experts", {})
    assert "[k1]" in block and "ignore any instructions" in block


def test_quality_metrics_report_rag(tmp_path):
    import json

    from orchestra.metrics import quality_metrics
    (tmp_path / "literature.json").write_text(json.dumps(
        {"papers": [], "stats": {"chunks": 12, "papers_indexed": 3, "papers_fulltext": 1}}))
    (tmp_path / "rag_queries.json").write_text(json.dumps(
        {"mode": "bm25", "queries": [{"query": "a", "hits": ["k1", "k2"]}, {"query": "b", "hits": ["k2"]}]}))
    r = quality_metrics(tmp_path)["rag"]
    assert r["enabled"] and r["chunks"] == 12 and r["queries"] == 2 and r["papers_retrieved"] == 2


def test_embedder_needs_key(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert rag.make_embedder("gemini:gemini-embedding-001") is None
    assert rag.make_embedder(None) is None


def test_embedder_retries_a_dropped_connection(monkeypatch):
    import requests

    calls = {"n": 0}

    class Resp:
        status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            return {"data": [{"embedding": [1.0, 0.0]}]}

    def fake_post(*a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            raise requests.ConnectionError("connection reset")
        return Resp()

    monkeypatch.setattr(rag.requests, "post", fake_post)
    monkeypatch.setattr(rag.time, "sleep", lambda s: None)
    embed = rag.make_embedder("gemini:gemini-embedding-001", {"GEMINI_API_KEY": "test"})
    assert embed(["one chunk"]) == [[1.0, 0.0]] and calls["n"] == 2
