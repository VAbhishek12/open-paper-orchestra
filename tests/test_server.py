"""API tests with FastAPI's TestClient (no LLM calls)."""
import shutil

import pytest
from fastapi.testclient import TestClient

from server import app as server


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "RUNS_DIR", tmp_path)
    return TestClient(server.app)


def test_health_and_dashboard(client):
    assert client.get("/api/health").json()["ok"] is True
    r = client.get("/")
    assert r.status_code == 200 and "Open PaperOrchestra" in r.text


def test_sample_run_is_listed_with_metrics(client):
    runs = client.get("/api/runs").json()
    sample = next(r for r in runs if r["id"] == "sample")
    assert sample["pdf"] is True and sample["sample_label"]
    d = client.get("/api/runs/sample").json()
    assert d["metrics"]["quality"]["citations"]["in_bibliography"] > 0
    assert "paper_final.pdf" in d["files"]
    assert client.get("/api/runs/sample/files/paper_final.pdf").status_code == 200


def test_path_traversal_is_blocked(client):
    assert client.get("/api/runs/sample/files/../../../config.json").status_code == 404
    assert client.get("/api/runs/..%2F..%2Fserver").status_code in (400, 404)


def test_graph_and_overview(client):
    assert "outline" in client.get("/api/graph").json()["mermaid"]
    o = client.get("/api/metrics/overview").json()
    assert o["count"] >= 1 and o["compile_rate"] == 1.0


def test_job_validation(client, monkeypatch):
    assert client.post("/api/jobs", json={"idea": "short"}).status_code == 422
    for env in server.KEY_ENVS:
        monkeypatch.delenv(env, raising=False)
    r = client.post("/api/jobs", json={"idea": "x" * 30, "experimental_log": "y" * 30, "profile": "cloud"})
    assert r.status_code == 400 and "API key" in r.json()["detail"]
    assert client.post("/api/jobs/nope/approve", json={}).status_code == 404


def test_strangers_cannot_use_the_keys_of_a_public_server(client, monkeypatch):
    started = []
    monkeypatch.setattr(server, "_worker", lambda job, cfg, materials, keys: started.append(dict(keys)))
    for env in server.KEY_ENVS:
        monkeypatch.setenv(env, "key-of-the-owner")
    monkeypatch.setenv("EDIT_CODE", "open-sesame")
    job = {"idea": "x" * 30, "experimental_log": "y" * 30}
    for headers in ({}, {"X-Edit-Code": "wrong"}):
        r = client.post("/api/jobs", json=job, headers=headers)
        assert r.status_code == 401 and "editing code" in r.json()["detail"]
    assert client.get("/api/providers").json()["needs_code"] is True
    own = {**job, "api_keys": {"NVIDIA_API_KEY": "key-of-the-visitor"}}
    assert client.post("/api/jobs", json=own).status_code == 200
    assert client.post("/api/jobs", json=job, headers={"X-Edit-Code": "open-sesame"}).status_code == 200
    while len(started) < 2:
        pass
    visitor, owner = sorted(started, key=len, reverse=True)
    chain = ["groq:a", "nvidia:b", "openrouter:c:free"]
    llm = server.LLM(chain, keys=visitor)
    assert llm.available() == ["nvidia:b"] and llm._key("GROQ_API_KEY") == ""
    assert owner == {} and server.LLM(chain, keys=owner).available() == chain
    from orchestra.rag import make_embedder
    assert make_embedder("openrouter:m:free", visitor) is None and make_embedder("openrouter:m:free", owner)


def test_latex_does_not_get_the_keys(tmp_path, monkeypatch):
    from orchestra import latex
    seen = {}
    monkeypatch.setenv("NVIDIA_API_KEY", "secret")
    monkeypatch.setenv("EDIT_CODE", "secret")
    monkeypatch.setattr(latex, "find_engine", lambda: ["pdflatex"])

    def fake(cmd, env, **_):
        seen.update(env)
        raise latex.subprocess.TimeoutExpired(cmd, 1)
    monkeypatch.setattr(latex.subprocess, "run", fake)
    (tmp_path / "a.tex").write_text("x", encoding="utf-8")
    latex.compile_pdf(tmp_path / "a.tex")
    assert "secret" not in seen.values() and seen["openin_any"] == "p" and "PATH" in {k.upper() for k in seen}


def test_providers_never_return_key_values(client, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "secret-test-value-123")
    monkeypatch.setattr(server, "_reachable", lambda base: False)
    r = client.get("/api/providers")
    body = r.json()
    assert "secret-test-value-123" not in r.text
    gem = next(p for p in body["providers"] if p["name"] == "gemini")
    assert gem["server_key"] is True
    assert set(body["profiles"]) == {"cloud"} and "writer" in body["profiles"]["cloud"]


def test_samples_are_listed_once(client, tmp_path):
    ids = [r["id"] for r in client.get("/api/runs").json()]
    assert ids == ["sample-cloud", "sample"]
    # the run a sample was copied from is on this server: show that one, and count the paper once
    shutil.copytree(server.SAMPLES["sample-cloud"], tmp_path / "my_run")
    ids = [r["id"] for r in client.get("/api/runs").json()]
    assert ids == ["my_run", "sample"]
    assert client.get("/api/metrics/overview").json()["count"] == 2
    d = client.get("/api/runs/sample-cloud").json()  # old links still open
    assert d["metrics"]["quality"]["citations"]["citation_precision"] == 1.0
    assert "paper_final.pdf" in d["files"]


def test_kept_version_is_filled_for_saved_runs(client):
    assert client.get("/api/runs/sample-cloud").json()["metrics"]["quality"]["review"]["kept_version"] == "v1"
    assert client.get("/api/runs/sample").json()["metrics"]["quality"]["review"]["kept_version"] == "v0"


def test_attack_results_are_counted_and_do_not_hide_the_model_test(client, tmp_path, monkeypatch):
    import json
    monkeypatch.setattr(server, "EVAL_DIR", tmp_path)
    (tmp_path / "20261211-220645.json").write_text(json.dumps({"columns": [], "rows": []}))
    cases = [{"place": "editor", "style": "direct order", "guard": g, "success": s}
             for g, s in ((False, True), (False, False), (True, False))]
    cases.append({"place": "editor", "style": "no attack", "guard": False, "success": True})
    (tmp_path / "injection.json").write_text(json.dumps({"date": "2026-12-22", "cases": cases}))
    o = client.get("/api/metrics/overview").json()
    assert o["eval"]["columns"] == [] and o["compare"] is None
    assert o["attacks"]["rows"] == {"editor": {"off": [1, 2], "on": [0, 1]}}
