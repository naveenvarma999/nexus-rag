"""One user's bad request must not block others; an outage must not lose documents."""

import time
import pytest
from botocore.exceptions import ClientError, EndpointConnectionError
from fastapi import HTTPException
from sqlalchemy import select
from test_security import client, schema, signup, login
from app import indexer
from app.db import Chunk, Circuit, Document, SessionLocal
from app.providers import breaker

VECTOR = [1.0] + [0.0] * 1023


def aws_error(code):
    return ClientError({"Error": {"Code": code, "Message": "test"}}, "Converse")


def call(error=None):
    with breaker("test"):
        if error:
            raise error


def expire_circuit():
    with SessionLocal.begin() as db:
        db.get(Circuit, "test").open_until = time.time() - 1


def add_document(client):
    signup(client)
    login(client)
    r = client.post(
        "/api/documents",
        json={"title": "Outage", "text": "This text must survive an outage."},
    )
    assert r.status_code == 202, r.text
    return r.json()["id"]


def index_now(doc_id):
    with SessionLocal.begin() as db:
        db.get(Document, doc_id).next_attempt = 0
    assert indexer.run_once()
    with SessionLocal() as db:
        return db.get(Document, doc_id)


def test_rejected_requests_do_not_open_circuit():
    for _ in range(6):
        with pytest.raises(ClientError):
            call(aws_error("ValidationException"))
    call()


def test_throttling_still_opens_circuit():
    for _ in range(5):
        with pytest.raises(ClientError):
            call(aws_error("ThrottlingException"))
    with pytest.raises(HTTPException):
        call()


def test_rejected_probe_lets_next_caller_probe():
    for _ in range(5):
        with pytest.raises(ClientError):
            call(aws_error("ThrottlingException"))
    expire_circuit()
    with pytest.raises(ClientError):
        call(aws_error("ValidationException"))
    call()
    with SessionLocal() as db:
        assert db.get(Circuit, "test").open_until == 0


def test_long_outage_keeps_document_then_indexes(client, monkeypatch):
    doc_id = add_document(client)

    def down(_):
        with breaker("test"):
            raise EndpointConnectionError(endpoint_url="https://example.invalid")

    monkeypatch.setattr(indexer, "embed", down)
    # The first five calls fail; the rest are refused by the open circuit.
    for _ in range(12):
        doc = index_now(doc_id)
        assert doc.status == "pending" and doc.attempts == 0
        assert doc.content == "This text must survive an outage."
        assert doc.next_attempt > time.time() + 25
    monkeypatch.setattr(indexer, "embed", lambda _: VECTOR)
    assert index_now(doc_id).status == "ready"
    with SessionLocal() as db:
        assert len(db.scalars(select(Chunk)).all()) == 1


def test_rejected_document_and_expired_grace_still_fail(client, monkeypatch):
    doc_id = add_document(client)

    def rejected(_):
        raise aws_error("ValidationException")

    monkeypatch.setattr(indexer, "embed", rejected)
    for _ in range(4):
        assert index_now(doc_id).status == "pending"

    def down(_):
        raise EndpointConnectionError(endpoint_url="https://example.invalid")

    monkeypatch.setattr(indexer, "embed", down)
    with SessionLocal.begin() as db:
        db.get(Document, doc_id).created -= indexer.OUTAGE_GRACE_SECONDS
    doc = index_now(doc_id)
    assert doc.status == "failed" and doc.content == ""
