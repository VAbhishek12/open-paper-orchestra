"""API tests with FastAPI's TestClient (no LLM calls)."""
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
    assert runs[0]["id"] == "sample" and runs[0]["pdf"] is True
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
