import json
import os
from dataclasses import replace
from unittest.mock import MagicMock

import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.api.main import create_app
from app.config import ROOT, AppError, Settings
from app.connectors.drive import DOC, DOCX, FOLDER, PDF, TXT, Drive
from app.embedding.models import UNKNOWN, Ollama
from app.search.index import Index
from app.service import Knowledge


def drive_response(data, code=200):
    r = MagicMock()
    r.__enter__.return_value = r
    r.status_code = code
    r.json.return_value = data
    r.iter_content.return_value = [data]
    return r


def test_drive_to_ask_with_simulated_transports(tmp_path):
    cfg = Settings(mode="demo", folder="root", data=tmp_path)
    drive = MagicMock()
    drive.get.side_effect = [
        drive_response({"mimeType": FOLDER, "driveId": "shared"}),
        drive_response(
            {
                "files": [
                    {"name": "Policies", "id": "sub", "mimeType": FOLDER},
                    {"name": "Refunds.pdf", "id": "a", "mimeType": PDF, "version": "1"},
                ],
                "nextPageToken": "p2",
            }
        ),
        drive_response({"files": [{"name": "Payout", "id": "b", "mimeType": DOC, "version": "3"}]}),
        drive_response(
            {
                "files": [
                    {"name": "Leave.txt", "id": "c", "mimeType": TXT, "version": "2"},
                    {"id": "x", "mimeType": "image/jpeg"},
                ]
            }
        ),
        drive_response((ROOT / "sample_docs/Refunds.pdf").read_bytes()),
        drive_response(b"Approved refunds take 7 business days."),
        drive_response(b"Annual leave is 12 days."),
    ]

    def handle(request):
        payload = json.loads(request.content)
        if request.url.path == "/api/embed":
            text = payload["input"][0]
            if text.startswith("search_query: "):
                assert "refund" in text
                vector = [1, 0]
            else:
                assert text.startswith("search_document: ")
                vector = [0, 1] if "Leave" in text else [1, 0]
            return httpx.Response(200, json={"embeddings": [vector]})
        assert request.url.path == "/api/chat"
        context = json.loads(payload["messages"][1]["content"])
        assert {p["file"] for p in context["passages"]} == {"Refunds.pdf", "Payout"}
        content = json.dumps(
            {
                "answer": "Apply within 14 calendar days. Approved refunds take 7 business days.",
                "citations": [1, 2],
            }
        )
        return httpx.Response(200, json={"message": {"content": content}})

    models = Ollama(
        cfg, httpx.Client(base_url="http://test", transport=httpx.MockTransport(handle))
    )
    service = Knowledge(cfg, Drive(cfg, drive), models)
    with TestClient(create_app(service)) as c:
        assert c.post("/sync-drive").json()["added"] == 3
        answer = c.post("/ask", json={"query": "What are the refund deadlines?"}).json()
        assert sorted(answer["sources"]) == ["Payout", "Refunds.pdf"]
        assert all(x["source"] == "gdrive" for x in answer["citations"])
        calls = drive.get.call_args_list
        assert calls[2].kwargs["params"]["pageToken"] == "p2"
        assert "'sub'" in calls[3].kwargs["params"]["q"]
        assert calls[4].kwargs["params"]["alt"] == "media"
        assert calls[5].args[0].endswith("/b/export")
        assert calls[5].kwargs["params"]["mimeType"] == DOCX


def test_drive_listing_fails_closed():
    s = MagicMock()
    s.get.side_effect = [
        drive_response({"mimeType": FOLDER}),
        drive_response({"incompleteSearch": True, "files": []}),
        drive_response({}, 403),
    ]
    d = Drive(Settings(folder="root"), s)
    with pytest.raises(AppError, match="Incomplete"):
        d.list()
    with pytest.raises(AppError, match="403"):
        d.list()


def test_embedding_batches():
    batches = []

    def handle(req):
        inputs = json.loads(req.content)["input"]
        batches.append(len(inputs))
        return httpx.Response(200, json={"embeddings": [[1, 0]] * len(inputs)})

    models = Ollama(
        Settings(), httpx.Client(base_url="http://test", transport=httpx.MockTransport(handle))
    )
    assert len(models.embed(["text"] * 65)) == 65
    assert batches == [32, 32, 1]


@pytest.mark.parametrize(
    "refs,answer",
    [([1], "99 days"), ([2], "14 days"), ([], "14 days"), ([0], "14 days"), ([True], "14 days")],
)
def test_unverified_citations(refs, answer):
    mock = MagicMock()
    mock.post.return_value.json.return_value = {
        "message": {"content": json.dumps({"answer": answer, "citations": refs})}
    }
    assert Ollama(Settings(), mock).answer(
        "Deadline?", [{"file_name": "A", "text": "14 days"}]
    ) == (UNKNOWN, [])


@pytest.mark.live
@pytest.mark.skipif(
    os.getenv("LIVE_TEST") not in ("drive", "samples"),
    reason="Opt in with LIVE_TEST=drive or samples",
)
def test_live_rag(tmp_path):
    """Use the documented sample corpus in a dedicated folder."""
    cfg = replace(Settings.env(), mode=os.environ["LIVE_TEST"], data=tmp_path)
    with TestClient(create_app(Knowledge(cfg))) as c:
        health = c.get("/health").json()
        assert health["status"] == "ok", health
        job = c.post("/sync-drive").json()
        assert job.get("added", 0) >= 3 and not job["failed"], job
        result = c.post(
            "/ask",
            json={"query": "Within how many calendar days of delivery can I request a refund?"},
        ).json()
        assert "14" in result["answer"] and "Refunds.pdf" in result["sources"], result
        assert c.post("/sync-drive").json()["skipped"] == job["added"]


def test_short_verdict_keeps_policy_exception():
    mock = MagicMock()
    mock.post.return_value.json.return_value = {
        "message": {"content": json.dumps({"answer": "No", "citations": [1]})}
    }
    text = "Two days are allowed. Longer requests need written approval."
    answer, refs = Ollama(Settings(), mock).answer(
        "Can I request more than two days?", [{"file_name": "Leave.txt", "text": text}]
    )
    assert answer == text and refs[0]["text"] == text


@pytest.mark.parametrize(
    "question,reply",
    [
        ("what is todays date", "No"),
        ("What time is it?", "No information available."),
        ("Is an office address listed?", "No, the passages do not mention this."),
    ],
)
def test_refusal_cannot_expand_into_an_unrelated_passage(question, reply):
    mock = MagicMock()
    mock.post.return_value.json.return_value = {
        "message": {"content": json.dumps({"answer": reply, "citations": [1]})}
    }
    hit = {"file_name": "Leave.txt", "text": "Two days of casual leave are allowed."}
    assert Ollama(Settings(), mock).answer(question, [hit]) == (UNKNOWN, [])


def test_weak_matches_skip_generation_even_on_repeat(tmp_path):
    pytest.importorskip("faiss")
    models = MagicMock()
    models.embed.return_value = [[1.0, 0.0]]
    service = Knowledge(Settings(data=tmp_path), models=models)

    service.index = Index(
        [
            {
                "text": "Casual leave during probation.",
                "vector": np.asarray([score, (1 - score**2) ** 0.5], dtype="<f4").tobytes(),
            }
            for score in (0.5194, 0.5096, 0.5042)
        ]
    )
    with TestClient(create_app(service)) as c:
        for cached in (False, True):
            result = c.post("/ask", json={"query": "what is todays date"}).json()
            assert result["answer"] == UNKNOWN
            assert result["sources"] == result["citations"] == []
            assert result["cached"] is cached
    models.answer.assert_not_called()


def test_negative_policy_is_a_valid_answer():
    mock = MagicMock()
    rule = "No refunds are available for gift cards."
    mock.post.return_value.json.return_value = {
        "message": {"content": json.dumps({"answer": rule, "citations": [1]})}
    }
    hit = {"file_name": "Refunds.pdf", "text": rule}
    assert Ollama(Settings(), mock).answer("What is the gift card policy?", [hit]) == (rule, [hit])
