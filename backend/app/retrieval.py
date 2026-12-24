"""Find the chunks that best match a question, always within one user's documents."""

from collections import defaultdict
from sqlalchemy import select, text
from .config import settings
from .db import Chunk, Document

TOP_K = 8
CANDIDATES = 50
RRF_K = 60

# Score = sum over question words of (how often it appears here) x (how rare it is).
# ts_rank gives the first part; the ln(...) is the BM25 rarity (IDF) formula.
KEYWORD_SQL = text(
    """
    WITH mine AS MATERIALIZED (
        SELECT c.id, to_tsvector('english', c.text) AS words
        FROM chunks c JOIN documents d ON d.id = c.document_id
        WHERE c.user_id = :user_id AND d.user_id = :user_id AND d.status = 'ready'
    ), terms AS (
        SELECT DISTINCT plainto_tsquery('simple', lexeme) AS term
        FROM (SELECT lexeme FROM unnest(to_tsvector('english', :question)) LIMIT 64) w
    ), hits AS (
        SELECT mine.id, ts_rank(mine.words, terms.term) AS frequency,
               count(*) OVER (PARTITION BY terms.term) AS containing
        FROM terms JOIN mine ON mine.words @@ terms.term
    )
    SELECT id FROM hits GROUP BY id
    ORDER BY sum(frequency * ln(1 + ((SELECT count(*) FROM mine) - containing + 0.5)
                                    / (containing + 0.5))) DESC, id
    LIMIT :limit
    """
)


def vector_ids(db, user_id, vector, limit=CANDIDATES):
    # "+ 0" makes PostgreSQL compare every chunk of this user instead of using the
    # approximate HNSW index, which can lose results once filtered to one user.
    distance = Chunk.embedding.cosine_distance(vector) + 0
    return list(
        db.scalars(
            select(Chunk.id)
            .join(Document, Document.id == Chunk.document_id)
            .where(
                Chunk.user_id == user_id,
                Document.user_id == user_id,
                Document.status == "ready",
            )
            .order_by(distance, Chunk.id)
            .limit(limit)
        )
    )


def keyword_ids(db, user_id, question, limit=CANDIDATES):
    return list(
        db.scalars(
            KEYWORD_SQL, {"user_id": user_id, "question": question, "limit": limit}
        )
    )


def fuse(*rankings):
    """Reciprocal rank fusion: a chunk scores 1 / (60 + position) in each list."""
    scores = defaultdict(float)
    for ranking in rankings:
        for position, chunk_id in enumerate(ranking, start=1):
            scores[chunk_id] += 1 / (RRF_K + position)
    return sorted(scores, key=lambda chunk_id: (-scores[chunk_id], chunk_id))


def search(db, user_id, question, vector, limit=TOP_K):
    """Return (chunk, document title) rows, best first. Requires PostgreSQL."""
    ids = vector_ids(db, user_id, vector)
    if settings.retrieval_mode == "hybrid":
        ids = fuse(ids, keyword_ids(db, user_id, question))
    ids = ids[:limit]
    rows = db.execute(
        select(Chunk, Document.title)
        .join(Document, Document.id == Chunk.document_id)
        .where(Chunk.id.in_(ids), Chunk.user_id == user_id)
    ).all()
    return sorted(rows, key=lambda row: ids.index(row[0].id))
