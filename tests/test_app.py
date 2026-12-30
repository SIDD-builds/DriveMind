import shutil
from dataclasses import replace

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.api.main import create_app
from app.config import ROOT, AppError, Settings
from app.embedding.models import UNKNOWN
from app.processing.text import chunks, clean
from app.search.index import Index, normalize
from app.service import Knowledge


@pytest.fixture
def setup(tmp_path):
    samples = tmp_path / "docs"
    shutil.copytree(ROOT / "sample_docs", samples)
    cfg = Settings(mode="demo", data=tmp_path / "db", samples=samples)
    service = Knowledge(cfg)
    with TestClient(create_app(service)) as client:
        yield client, service, samples


def test_smoke(setup):
    client, svc, _ = setup
    for path in ["/", "/docs", "/openapi.json", "/static/style.css", "/static/app.js", "/health"]:
        assert client.get(path).status_code == 200
    assert client.post("/ask", json={"query": "refund"}).status_code == 409
    assert client.post("/sync-drive").json()["added"] == 3
    assert client.get("/stats").json()["chunks"] == 3
    result = client.post("/ask", json={"query": "What is our refund policy?"}).json()
    assert "14 calendar days" in result["answer"]
    assert result["sources"] == ["Refunds.pdf"]
    assert result["citations"][0]["page"] == 1
    assert "vector" not in result["citations"][0]
    assert client.post("/ask", json={"query": "How long do approved refunds take?"}).json()[
        "sources"
    ] == ["Payments.txt"]
    assert (
        client.post("/ask", json={"query": "What is the CEO salary?"}).json()["answer"] == UNKNOWN
    )
    assert Knowledge(svc.cfg).ask("What is our refund policy?", 5)["sources"] == ["Refunds.pdf"]


def test_changes_and_filters(setup):
    c, _, folder = setup
    c.post("/sync-drive")
    q = {"query": "casual leave", "doc_id": "Leave.txt"}

    def ask():
        return c.post("/ask", json=q).json()

    assert "2 consecutive" in ask()["answer"]
    assert ask()["cached"]
    assert c.post("/sync-drive").json()["skipped"] == 3
    assert ask()["cached"]
    (folder / "Leave.txt").write_text("Casual leave requires 30 days of notice.")
    job = c.post("/sync-drive").json()
    assert (job["updated"], job["skipped"]) == (1, 2)
    assert "30 days" in ask()["answer"]
    assert not c.post("/ask", json=q | {"file_name": "Payments.txt"}).json()["sources"]
    (folder / "Leave.txt").unlink()
    assert c.post("/sync-drive").json()["removed"] == 1
    assert ask()["sources"] == []
    assert c.post("/sync-drive?force=true").json()["updated"] == 2


def test_partial_and_invalid_files(setup):
    c, _, folder = setup
    c.post("/sync-drive")
    (folder / "Leave.txt").write_text(" ")
    (folder / "bad.pdf").write_bytes(b"broken file")
    (folder / "ignored.jpg").write_bytes(b"test")
    job = c.post("/sync-drive").json()
    assert job["status"] == "partial"
    assert job["quarantined"] == 1
    assert len(job["failed"]) == 2
    assert len(c.get("/documents").json()) == 2


def test_failed_listing_preserves_last_good_snapshot(setup, monkeypatch):
    c, svc, _ = setup
    c.post("/sync-drive")

    def fail():
        raise AppError("Drive unavailable", 502)

    monkeypatch.setattr(svc.source, "list", fail)
    assert c.post("/sync-drive").status_code == 502
    assert c.get("/sync-status").json()["status"] == "failed"
    assert len(svc.documents()) == 3


def test_failed_snapshot_rolls_back(setup, monkeypatch):
    c, svc, folder = setup
    c.post("/sync-drive")
    (folder / "Payments.txt").unlink()

    def fail(db):
        raise AppError("Bad index")

    monkeypatch.setattr(svc.store, "snapshot", fail)
    assert c.post("/sync-drive").status_code == 503
    assert len(Knowledge(svc.cfg).documents()) == 3


def test_async_and_single_writer(setup):
    c, svc, _ = setup
    r = c.post("/sync-drive?background=true")
    assert r.status_code == 202
    job = c.get("/sync-status").json()
    assert job["status"] == "completed" and job["job_id"] == r.json()["job_id"]
    svc.reserve()
    assert c.post("/sync-drive").status_code == 409


@pytest.mark.parametrize(
    "body", [{"query": "   "}, {"query": "x", "top_k": 9}, {"query": "x", "junk": 1}, {}]
)
def test_validation(setup, body):
    assert setup[0].post("/ask", json=body).status_code == 422


def test_chunks():
    text = clean("Hello   all\r\n\n\n\nworld\x00")
    assert text == "Hello all\n\nworld"
    parts = list(chunks([(1, "a" * 240), (2, "end")], size=100, overlap=20))
    assert [len(t) for p, t in parts] == [100, 100, 80, 3]
    assert parts[-1] == (2, "end")
    assert list(chunks([(1, "a" * 55 + "\n\n" + "b" * 60)], 100, 0))[0] == (1, "a" * 55)


def test_setup_error(tmp_path):
    c = TestClient(create_app(Knowledge(Settings(data=tmp_path))))
    assert "DRIVE_FOLDER_ID" in c.post("/sync-drive").json()["detail"]


def test_model_namespace(setup):
    c, svc, _ = setup
    c.post("/sync-drive")
    assert Knowledge(replace(svc.cfg, embed="new")).documents() == []


@pytest.mark.parametrize("bad", [[[0, 0]], [[np.nan, 1]], [[1, 2], [1]], []])
def test_malformed_vectors(bad):
    with pytest.raises(AppError):
        normalize(bad)


def test_real_faiss():
    pytest.importorskip("faiss")
    rows = [
        {"doc_id": str(i), "vector": np.array(v, dtype="<f4").tobytes()}
        for i, v in enumerate([[0, 1], [3, 0]])
    ]
    index = Index(rows)
    assert index.search([1, 0], 5, 0.2) == [{"doc_id": "1", "score": 1.0}]
    assert index.search([1, 0], 5, 0.2, doc_id="0") == []
