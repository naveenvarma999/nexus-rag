"""Record how each question went: time per step, tokens, errors and the user's rating.

No question, answer or document text is stored here, only numbers.
"""

import logging, math, time
from contextlib import contextmanager
from typing import Literal
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from .config import settings
from .db import AnswerMetric, History, uid, user_transaction
from .security import current, rate

router = APIRouter(prefix="/api")
DAY = 86400
MAX_ROWS = 5000


class Measurement:
    def __init__(self):
        self.answer_id = uid()
        self.steps = {}
        self.usage = {}

    @contextmanager
    def step(self, name):
        started = time.perf_counter()
        try:
            yield
        finally:
            self.steps[name] = round((time.perf_counter() - started) * 1000)


@contextmanager
def measured(user_id, kind):
    """Save one row when the block ends, whether it worked or failed."""
    measurement = Measurement()
    started = time.perf_counter()
    try:
        yield measurement
    except HTTPException as exc:
        # 4xx means the user must change something; only 5xx is our failure.
        if exc.status_code >= 500:
            save(user_id, kind, "error", measurement, started)
        raise
    except Exception:
        save(user_id, kind, "error", measurement, started)
        raise
    save(user_id, kind, "ok", measurement, started)


def save(user_id, kind, status, measurement, started):
    try:
        with user_transaction(user_id) as db:
            db.add(
                AnswerMetric(
                    id=measurement.answer_id,
                    user_id=user_id,
                    kind=kind,
                    status=status,
                    model=settings.chat_model[:200],
                    embed_ms=measurement.steps.get("embed"),
                    search_ms=measurement.steps.get("search"),
                    generate_ms=measurement.steps.get("generate"),
                    total_ms=round((time.perf_counter() - started) * 1000),
                    input_tokens=measurement.usage.get("inputTokens", 0),
                    output_tokens=measurement.usage.get("outputTokens", 0),
                )
            )
    except SQLAlchemyError as exc:
        # Losing a measurement must never lose the user's answer.
        logging.error("metric_not_saved error=%s", type(exc).__name__)


class Feedback(BaseModel):
    rating: Literal["up", "down"] | None


@router.put("/answers/{answer_id}/feedback")
def feedback(answer_id: str, body: Feedback, request: Request):
    user = current(request)
    rate("feedback:" + user.id, 60, 60)
    with user_transaction(user.id) as db:
        row = db.scalar(
            select(AnswerMetric).where(
                AnswerMetric.id == answer_id,
                AnswerMetric.user_id == user.id,
                AnswerMetric.status == "ok",
            )
        )
        if not row:
            raise HTTPException(404, "This answer cannot be rated.")
        row.rating = body.rating
    return {"rating": body.rating}


def percentile(values, fraction):
    """Nearest-rank percentile: the value that `fraction` of the list is at or below."""
    ordered = sorted(v for v in values if v is not None)
    return ordered[math.ceil(fraction * len(ordered)) - 1] if ordered else None


def cost(rows):
    """Estimated US dollars, or None until prices are set."""
    if not settings.input_price and not settings.output_price:
        return None
    return round(
        sum(r.input_tokens for r in rows) * settings.input_price / 1_000_000
        + sum(r.output_tokens for r in rows) * settings.output_price / 1_000_000,
        4,
    )


def summarise(rows):
    ok = [r for r in rows if r.status == "ok"]
    return {
        "questions": len(rows),
        "errors": len(rows) - len(ok),
        "median_ms": percentile([r.total_ms for r in ok], 0.5),
        "p95_ms": percentile([r.total_ms for r in ok], 0.95),
        "input_tokens": sum(r.input_tokens for r in rows),
        "output_tokens": sum(r.output_tokens for r in rows),
        "cost_usd": cost(rows),
        "up": sum(r.rating == "up" for r in rows),
        "down": sum(r.rating == "down" for r in rows),
    }


@router.get("/metrics")
def metrics(request: Request):
    """The signed-in user's own last 30 days."""
    user = current(request)
    with user_transaction(user.id) as db:
        rows = db.scalars(
            select(AnswerMetric)
            .where(
                AnswerMetric.user_id == user.id,
                AnswerMetric.created > time.time() - 30 * DAY,
            )
            .order_by(AnswerMetric.created.desc())
            .limit(MAX_ROWS)
        ).all()
        disliked = [r.id for r in rows if r.rating == "down"][:20]
        questions = dict(
            db.execute(
                select(History.id, History.question).where(
                    History.user_id == user.id, History.id.in_(disliked)
                )
            ).all()
        )
    days = {}
    for row in rows:
        days.setdefault(time.strftime("%Y-%m-%d", time.gmtime(row.created)), []).append(row)
    ok = [r for r in rows if r.status == "ok"]
    return {
        "summary": summarise(rows),
        "steps": {
            step: percentile([getattr(r, step + "_ms") for r in ok], 0.5)
            for step in ("embed", "search", "generate")
        },
        "days": [{"day": day, **summarise(items)} for day, items in days.items()],
        # The question is missing for attachments and cleared history.
        "disliked": [{"id": i, "question": questions.get(i)} for i in disliked],
    }
