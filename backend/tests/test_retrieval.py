"""Chunking and search behaviour. Search tests need PostgreSQL."""

from dataclasses import replace
import pytest
from sqlalchemy import insert
from test_security import client, schema, signup, login
from app import rag, retrieval
from app.chunking import split_text
from app.db import Chunk, Document, SessionLocal, User, engine, user_transaction

postgres = pytest.mark.skipif(
    engine.dialect.name != "postgresql", reason="Requires isolated PostgreSQL database"
)
NEAR = [1.0] + [0.0] * 1023
FAR = [0.0, 1.0] + [0.0] * 1022


def test_chunks_are_exact_slices_and_lose_nothing():
    text = "First sentence here. Second one follows! A third?\n\n" * 60
    chunks = split_text(text)
    covered = set()
    for start, chunk in chunks:
        assert text[start : start + len(chunk)] == chunk and len(chunk) <= 800
        assert chunk.rstrip()[-1] in ".!?"
        covered.update(range(start, start + len(chunk)))
    assert all(text[i].isspace() for i in range(len(text)) if i not in covered)


def test_long_sentence_is_cut_and_no_chunk_repeats_another():
    text = "Short one. " + "word " * 700 + "End. Tail."
    chunks = split_text(text)
    assert all(len(chunk) <= 800 for _, chunk in chunks)
    ends = [start + len(chunk) for start, chunk in chunks]
    assert ends == sorted(set(ends)) and ends[-1] == len(text)


def test_fusion_rewards_agreement():
    assert retrieval.fuse(["a", "b", "c"], ["b", "d"])[0] == "b"
    assert retrieval.fuse(["a", "b"], []) == ["a", "b"]


def store(user, document, chunks, status="ready"):
    with SessionLocal.begin() as db:
        if not db.get(User, user):
            db.add(User(id=user, email=user + "@example.com", name=user))
            db.flush()
        db.add(
            Document(
                id=document, user_id=user, title=document,
                content_hash=document, status=status,
            )
        )
        db.flush()
        db.execute(
            insert(Chunk),
            [
                dict(document_id=document, user_id=user, text=t, ordinal=i, embedding=v)
                for i, (t, v) in enumerate(chunks)
            ],
        )


def found(user, question, monkeypatch, mode):
    monkeypatch.setattr(
        retrieval, "settings", replace(retrieval.settings, retrieval_mode=mode)
    )
    with user_transaction(user) as db:
        return [c.text for c, _ in retrieval.search(db, user, question, NEAR)]


@postgres
def test_hybrid_finds_exact_term_that_vectors_miss(monkeypatch):
    noise = [(f"General filler paragraph number {i}.", NEAR) for i in range(60)]
    target = "Error code ZX-4471 means the pump is blocked."
    store("ann", "manual", noise + [(target, FAR)])
    question = "What does ZX-4471 mean?"
    assert target not in found("ann", question, monkeypatch, "vector")
    assert target in found("ann", question, monkeypatch, "hybrid")


@postgres
def test_search_never_crosses_users_or_unready_documents(monkeypatch):
    store("ann", "mine", [("My budget is ten.", NEAR)])
    store("ann", "draft", [("Draft budget is twenty.", NEAR)], status="processing")
    store("bob", "theirs", [("Bob budget is thirty.", NEAR)])
    assert found("ann", "budget", monkeypatch, "hybrid") == ["My budget is ten."]


@postgres
@pytest.mark.parametrize("question", ["the of and", "'; DROP TABLE chunks; -- :* & |", "预算"])
def test_unusual_questions_fall_back_to_vectors(monkeypatch, question):
    store("ann", "mine", [("My budget is ten.", NEAR)])
    assert found("ann", question, monkeypatch, "hybrid") == ["My budget is ten."]
