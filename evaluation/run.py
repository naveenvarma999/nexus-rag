"""Measure retrieval quality using the app's own chunking and search code.

Questions: SQuAD 1.1 dev set (Rajpurkar et al., 2016, CC BY-SA 4.0), downloaded once.
A question counts as answered when a retrieved chunk contains the full answer text at
its real position in the right document.

Needs a PostgreSQL database named nexus_test. ALL TABLES IN IT ARE DELETED.

    python evaluation/run.py --split tune --sweep     # choose settings
    python evaluation/run.py --split test             # report the final result
"""

import argparse, hashlib, json, os, re, sys, time, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "evaluation" / ".cache"
DATA_URL = "https://raw.githubusercontent.com/rajpurkar/SQuAD-explorer/eee5fdbf62f8613a7812b03419e6b29617b74fd1/dataset/dev-v1.1.json"
DATA_SHA = "95aa6a52d5d6a735563366753ca50492a658031da74f301ac5238b03966972c9"
CONTEXT_BUDGET = 6000  # characters sent to the model, about the original 5 x 1,200

database = os.environ.get("TEST_DATABASE_URL", "")
if not database.startswith("postgresql") or not database.endswith("/nexus_test"):
    raise SystemExit("Set TEST_DATABASE_URL to an isolated database named nexus_test.")
os.environ["DATABASE_URL"] = database
os.environ.setdefault("AUTH_SECRET", "evaluation-only-" + "x" * 32)
sys.path.insert(0, str(ROOT / "backend"))

import numpy as np
from sqlalchemy import insert, text
from app.chunking import split_text
from app.db import Base, Chunk, Document, SessionLocal, User, engine, user_transaction
from app import mail
from app.retrieval import TOP_K, fuse, keyword_ids, vector_ids

USER = "evaluation-user"


def load_data():
    CACHE.mkdir(exist_ok=True)
    path = CACHE / "squad-dev-v1.1.json"
    if not path.exists():
        path.write_bytes(urllib.request.urlopen(DATA_URL, timeout=60).read())
    if hashlib.sha256(path.read_bytes()).hexdigest() != DATA_SHA:
        path.unlink()
        raise SystemExit("The dataset download is corrupt. Run again.")
    documents, questions = [], []
    for number, article in enumerate(json.loads(path.read_text("utf-8"))["data"]):
        body = ""
        for paragraph in article["paragraphs"]:
            context = paragraph["context"]
            # Respect the app's 20,000 character limit per document.
            if body and len(body) + 2 + len(context) > 20000:
                documents.append((article["title"], body))
                body = ""
            body += "\n\n" if body else ""
            offset = len(body)
            body += context
            for qa in paragraph["qas"]:
                starts = [(a["answer_start"], len(a["text"])) for a in qa["answers"]]
                questions.append(
                    {
                        "article": number,
                        "document": len(documents),
                        "question": qa["question"],
                        "answers": [(offset + s, offset + s + n) for s, n in starts],
                        "paragraph": context,
                    }
                )
        documents.append((article["title"], body))
    return documents, questions


def choose(questions, split, count):
    """Even articles are for tuning, odd ones for the final test. Never mix them."""
    pool = [q for q in questions if q["article"] % 2 == (split == "test")]
    picked = np.random.default_rng(7).permutation(len(pool))[:count]
    return [pool[i] for i in sorted(picked)]


def wordllama_embedder():
    import wordllama

    model = wordllama.WordLlama.load(
        cache_dir=Path(wordllama.__file__).parent, disable_download=True
    )
    return lambda texts, is_query: model.embed(texts, norm=True)


def fastembed_embedder():
    from fastembed import TextEmbedding

    model = TextEmbedding("BAAI/bge-small-en-v1.5")
    return lambda texts, is_query: np.array(
        list(model.query_embed(texts) if is_query else model.embed(texts))
    )


def bedrock_embedder():
    """The model the app really uses. Makes one paid AWS call per new text."""
    from app.config import settings
    from app.providers import client

    aws = client(20)

    def one(value):
        key = hashlib.sha256((settings.embedding_model + value).encode()).hexdigest()
        saved = CACHE / "bedrock" / (key + ".npy")
        if not saved.exists():
            saved.parent.mkdir(exist_ok=True)
            body = {"inputText": value, "dimensions": 1024, "normalize": True}
            reply = aws.invoke_model(
                modelId=settings.embedding_model, body=json.dumps(body)
            )
            np.save(saved, json.loads(reply["body"].read())["embedding"])
        return np.load(saved)

    return lambda texts, is_query: np.array([one(t) for t in texts])


EMBEDDERS = {
    "wordllama": wordllama_embedder,
    "fastembed": fastembed_embedder,
    "bedrock": bedrock_embedder,
}


def pad(vectors):
    """Fill up to the app's 1,024 columns. Zeros do not change cosine similarity."""
    return np.pad(vectors, ((0, 0), (0, 1024 - vectors.shape[1])))


def fixed(size, step):
    return lambda body: [
        (i, body[i : i + size]) for i in range(0, len(body), step)
    ]


def index(documents, chunker, embed):
    """Store every document for one user and return {chunk id: (document, start, end)}."""
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    pieces = [(d, s, t) for d, (_, body) in enumerate(documents) for s, t in chunker(body)]
    vectors = pad(embed([t for _, _, t in pieces], False))
    with SessionLocal.begin() as db:
        db.execute(insert(User), [dict(id=USER, email="e@example.com", name="Eval")])
        db.execute(
            insert(Document),
            [
                dict(id=f"d{i}", user_id=USER, title=title, content_hash=str(i), status="ready")
                for i, (title, _) in enumerate(documents)
            ],
        )
        rows = [
            dict(id=f"c{i:06d}", document_id=f"d{d}", user_id=USER, text=t, ordinal=i, embedding=v)
            for i, ((d, _, t), v) in enumerate(zip(pieces, vectors.tolist()))
        ]
        for i in range(0, len(rows), 200):
            db.execute(insert(Chunk), rows[i : i + 200])
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as db:
        db.execute(text("ANALYZE"))
    return {f"c{i:06d}": (d, s, s + len(t)) for i, (d, s, t) in enumerate(pieces)}


def rankings(questions, embed):
    """Run the app's searches once per question."""
    result = {"vector": [], "keyword": [], "hybrid": []}
    timing = {"vector": [], "keyword": []}
    vectors = pad(embed([q["question"] for q in questions], True))
    for q, vector in zip(questions, vectors.tolist()):
        with user_transaction(USER) as db:
            started = time.perf_counter()
            by_vector = vector_ids(db, USER, vector)
            middle = time.perf_counter()
            by_keyword = keyword_ids(db, USER, q["question"])
            timing["vector"].append(middle - started)
            timing["keyword"].append(time.perf_counter() - middle)
        result["vector"].append(by_vector)
        result["keyword"].append(by_keyword)
        result["hybrid"].append(fuse(by_vector, by_keyword))
    return result, {k: round(float(np.median(v)) * 1000) for k, v in timing.items()}


def reciprocal_ranks(questions, ranked, chunks, k):
    """1/position of the first chunk holding the answer, or 0 if none is in the top k."""
    scores = []
    for q, ids in zip(questions, ranked):
        score = 0
        for position, chunk_id in enumerate(ids[:k], start=1):
            document, start, end = chunks[chunk_id]
            if document == q["document"] and any(
                start <= a and b <= end for a, b in q["answers"]
            ):
                score = 1 / position
                break
        scores.append(score)
    return np.array(scores)


def difference_interval(questions, new, old, rounds=2000):
    """95% interval for the change in recall. Resamples whole articles, because
    questions about the same article are not independent."""
    articles = np.array([q["article"] for q in questions])
    change = (new > 0).astype(float) - (old > 0)
    names = np.unique(articles)
    totals = np.array([change[articles == a].sum() for a in names])
    counts = np.array([(articles == a).sum() for a in names])
    draws = np.random.default_rng(7).integers(len(names), size=(rounds, len(names)))
    means = totals[draws].sum(1) / counts[draws].sum(1)
    return [round(float(x), 3) for x in np.percentile(means, [2.5, 97.5])]


def rewording(questions):
    """True for the third of questions sharing the fewest words with their paragraph."""

    def words(value):
        return set(re.findall(r"\w{4,}", value.lower()))

    shared = np.array(
        [
            len(words(q["question"]) & words(q["paragraph"]))
            / max(1, len(words(q["question"])))
            for q in questions
        ]
    )
    order = np.argsort(shared, kind="stable")
    mask = np.zeros(len(questions), bool)
    mask[order[: len(order) // 3]] = True
    return mask


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--embedder", choices=EMBEDDERS, default="wordllama")
    parser.add_argument("--split", choices=["tune", "test"], default="tune")
    parser.add_argument("--questions", type=int, default=500)
    parser.add_argument("--sweep", action="store_true", help="compare chunk sizes")
    parser.add_argument("--min-recall", type=float, help="fail if the app scores lower")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.sweep and args.split == "test":
        raise SystemExit("Choose settings on --split tune only.")

    documents, everything = load_data()
    questions = choose(everything, args.split, args.questions)
    embed = EMBEDDERS[args.embedder]()
    # name: (chunker, chunks to send; None = as many as fit the context budget)
    chunkers = {"fixed 1200": (fixed(1200, 1000), 5), "app": (split_text, TOP_K)}
    if args.sweep:
        chunkers = {"fixed 1200": (fixed(1200, 1000), 5)}
        for size in (400, 800, 1200):
            chunkers[f"fixed {size}"] = (fixed(size, size * 5 // 6), None)
            chunkers[f"sentence {size}"] = (
                lambda body, size=size: split_text(body, size, size // 6),
                None,
            )
    hard = rewording(questions)
    baseline = None
    rows = []
    for name, (chunker, k) in chunkers.items():
        chunks = index(documents, chunker, embed)
        average = np.mean([end - start for _, start, end in chunks.values()])
        k = k or round(CONTEXT_BUDGET / average)
        ranked, latency = rankings(questions, embed)
        for mode in ("vector", "keyword", "hybrid"):
            scores = reciprocal_ranks(questions, ranked[mode], chunks, k)
            baseline = scores if baseline is None else baseline
            rows.append(
                {
                    "chunks": name,
                    "search": mode,
                    "k": k,
                    "stored_chunks": len(chunks),
                    "context_chars": round(k * average),
                    "recall": round(float((scores > 0).mean()), 3),
                    "mrr": round(float(scores.mean()), 3),
                    "recall_reworded": round(float((scores[hard] > 0).mean()), 3),
                    "recall_change_95": difference_interval(questions, scores, baseline),
                    "median_ms": latency,
                }
            )
            print(json.dumps(rows[-1]), flush=True)
    report = {
        "embedder": args.embedder,
        "split": args.split,
        "questions": len(questions),
        "articles": len({q["article"] for q in questions}),
        "results": rows,
    }
    if args.output:
        args.output.write_text(json.dumps(report, indent=2) + "\n", "utf-8")
    if args.min_recall is not None:
        final = rows[-1]["recall"]
        if final < args.min_recall:
            raise SystemExit(f"Recall {final} is below the limit {args.min_recall}.")
        print(f"Quality gate passed: {final} >= {args.min_recall}")


if __name__ == "__main__":
    main()
