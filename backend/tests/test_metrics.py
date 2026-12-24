"""Metrics record numbers for every question and never break the answer itself."""

import time
from dataclasses import replace
import pytest
from botocore.exceptions import EndpointConnectionError
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from test_security import client, schema, signup, login
from app import indexer, metrics, rag
from app.db import AnswerMetric, SessionLocal

VECTOR = [1.0] + [0.0] * 1023
USAGE = {"inputTokens": 1000, "outputTokens": 200}


@pytest.fixture
def ready(client, monkeypatch):
    monkeypatch.setattr(indexer, "embed", lambda _: VECTOR)
    monkeypatch.setattr(rag, "embed", lambda _: VECTOR)
    monkeypatch.setattr(rag, "generate", lambda q, s: ("November [1]", USAGE))
    signup(client)
    login(client)
    client.post(
        "/api/documents",
        json={"title": "Notes", "text": "Our launch is planned for November."},
    )
    assert indexer.run_once()
    return client


def ask(client, question="When is the launch?"):
    return client.post("/api/chat", json={"question": question})


def rate_answer(client, answer_id, rating):
    return client.put(f"/api/answers/{answer_id}/feedback", json={"rating": rating})


def test_success_is_measured_without_text(ready):
    answer = ask(ready).json()
    with SessionLocal() as db:
        row = db.scalar(select(AnswerMetric))
        assert row.id == answer["id"] and row.status == "ok" and row.kind == "library"
        assert (row.input_tokens, row.output_tokens) == (1000, 200)
        assert None not in (row.embed_ms, row.search_ms, row.generate_ms)
        stored = [str(getattr(row, c.name)) for c in AnswerMetric.__table__.columns]
        assert not any("launch" in v or "November" in v for v in stored)


def test_provider_failure_counts_but_user_mistake_does_not(ready, monkeypatch):
    def down(*_):
        raise EndpointConnectionError(endpoint_url="https://example.invalid")

    monkeypatch.setattr(rag, "generate", down)
    assert ask(ready).status_code == 503
    document = ready.get("/api/documents").json()[0]["id"]
    ready.delete("/api/documents/" + document)
    assert ask(ready).status_code == 400
    summary = ready.get("/api/metrics").json()["summary"]
    assert (summary["questions"], summary["errors"]) == (1, 1)


def test_rating_can_change_and_be_removed(ready):
    answer = ask(ready).json()["id"]
    assert rate_answer(ready, answer, "down").status_code == 200
    report = ready.get("/api/metrics").json()
    assert report["summary"]["down"] == 1
    assert report["disliked"] == [{"id": answer, "question": "When is the launch?"}]
    assert ready.get("/api/history").json()[0]["rating"] == "down"
    rate_answer(ready, answer, "up")
    rate_answer(ready, answer, None)
    summary = ready.get("/api/metrics").json()["summary"]
    assert (summary["up"], summary["down"]) == (0, 0)
    assert rate_answer(ready, answer, "maybe").status_code == 422


def test_other_users_cannot_rate_or_see_metrics(ready):
    answer = ask(ready).json()["id"]
    ready.post("/api/auth/logout")
    signup(ready, "other@example.com")
    login(ready, "other@example.com")
    assert rate_answer(ready, answer, "down").status_code == 404
    assert ready.get("/api/metrics").json()["summary"]["questions"] == 0


def test_lost_metric_does_not_lose_answer(ready, monkeypatch):
    def broken(_):
        raise OperationalError("insert", {}, Exception("down"))

    monkeypatch.setattr(metrics, "user_transaction", broken)
    assert ask(ready).json()["answer"] == "November [1]"


def test_cost_needs_prices(ready, monkeypatch):
    ask(ready)
    assert ready.get("/api/metrics").json()["summary"]["cost_usd"] is None
    monkeypatch.setattr(
        metrics, "settings", replace(metrics.settings, input_price=3, output_price=15)
    )
    assert ready.get("/api/metrics").json()["summary"]["cost_usd"] == 0.006


def test_old_rows_are_left_out(ready):
    ask(ready)
    with SessionLocal.begin() as db:
        db.scalar(select(AnswerMetric)).created = time.time() - 31 * 86400
    assert ready.get("/api/metrics").json()["summary"]["questions"] == 0


def test_percentile_uses_nearest_rank():
    assert metrics.percentile([], 0.5) is None
    assert metrics.percentile([5, None, 1, 3], 0.5) == 3
    assert metrics.percentile(range(1, 101), 0.95) == 95
