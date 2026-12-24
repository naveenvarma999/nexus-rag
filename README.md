# Nexus RAG

[![Verify backend](https://github.com/naveenvarma999/nexus-rag/actions/workflows/test.yml/badge.svg)](https://github.com/naveenvarma999/nexus-rag/actions/workflows/test.yml)
[![Security checks](https://github.com/naveenvarma999/nexus-rag/actions/workflows/security.yml/badge.svg)](https://github.com/naveenvarma999/nexus-rag/actions/workflows/security.yml)

Ask questions about your own documents and get answers that show their sources. Built with FastAPI, PostgreSQL with pgvector, and Amazon Bedrock.

![Asking a question, checking the source behind the answer, rating it, then opening the quality page](docs/images/demo.gif)

*The real app running on made-up data with a simulated AI model.*

## Results

Hybrid search and smaller chunks raised retrieval recall from **73.1% to 93.5%** on 1,000 held-out questions, while sending about the same amount of text to the model.

| Setup | Recall | MRR |
|---|---|---|
| Baseline: 1,200-character chunks, vector search | 0.731 | 0.554 |
| Smaller chunks, vector search | 0.811 | 0.603 |
| Smaller chunks, keyword search | 0.947 | 0.845 |
| **Smaller chunks, hybrid search (used in the app)** | **0.935** | **0.758** |

**Read these numbers with care.** They come from SQuAD, a public dataset whose questions favour keyword search, and a small offline embedding model, not the Amazon Titan model the app uses. They measure finding the right text, not whether the final answer is correct. [The evaluation write-up](docs/EVALUATION.md) covers the method, why hybrid was kept, and what did not work.

## Highlights

- **Hybrid retrieval:** vector search and rarity-weighted keyword search, merged with reciprocal rank fusion.
- **Quality gate:** CI fails if recall drops below 85%.
- **Quality monitoring:** time per step, tokens, failures, estimated cost and thumbs up/down, without storing question text in the metrics.
- **Survives AI outages:** a shared circuit breaker fails fast, and documents wait in the queue and retry for up to 24 hours.
- **Private by design:** every query filters by user, and PostgreSQL row-level security enforces it again.
- **Full accounts:** email verification, Google sign-in, refresh-token rotation, session control and rate limits.

![Quality and usage page](docs/images/quality.png)

*Made-up demo data. These are not real accuracy, speed or cost figures.*

## How it works

```mermaid
flowchart LR
  B[Browser] --> A[FastAPI]
  A --> D[(PostgreSQL + pgvector)]
  A --> M[Amazon Bedrock]
  B -. direct upload .-> S[(File storage)]
  A --> S
  I[Index worker] --> D
  I --> M
  E[Mail worker] --> D
```

1. **Add a document.** The API saves it and replies straight away. The index worker splits it into sentence-aligned chunks and stores an embedding for each.
2. **Ask a question.** The app ranks that user's chunks by meaning and by keywords, and merges the two lists.
3. **Get an answer.** The best eight chunks go to the model, which is told to answer only from them and cite its sources.

Files attached to a single question (up to 50 MB) take a simpler path: PDFs and text use keyword matching, and images go straight to the model.
## Run it locally

You need Docker and Python 3.12 or later.

```bash
python scripts/setup.py
docker compose up --build
```

- App: http://localhost:8000 (use `localhost`, not `127.0.0.1`)
- Sign-up codes: http://localhost:8025

Accounts work straight away. For indexing and answers, add AWS credentials and a Bedrock chat model ID to `.env`. Stop with `docker compose down`; adding `-v` deletes all local data.

Upgrading an older copy? See the notes for [version 4](docs/UPGRADE-V4.md), [version 3](docs/UPGRADE-V3.md) and [version 2](docs/UPGRADE-V2.md).

## Tests

```bash
python -m venv .venv
. .venv/bin/activate        # Windows: .\.venv\Scripts\Activate.ps1
pip install -r backend/requirements.txt
export PYTHONPATH=backend   # Windows: $env:PYTHONPATH = "backend"
pytest backend/tests -q
```

This uses a temporary SQLite database and simulated AI calls. Search, row-level security and concurrency tests need PostgreSQL, so they are skipped here and run in CI. To run them yourself, set `TEST_DATABASE_URL` to an empty database named `nexus_test` with pgvector. **The tests delete everything in it.**

## Project status

- **Not deployed on AWS.** The Terraform is written and validated in CI, but has never been applied.
- **Not load tested or externally security reviewed.**
- **Answer quality is not scored yet,** and retrieval has not been measured with Amazon Titan.
- **Attachments probably need a fix on AWS:** they write a temporary file, but the containers are read-only.
- **No** chat memory, streaming, reranking, team accounts or multi-factor login.

## Project layout

| Folder | Contents |
|---|---|
| `backend/app/` | API, retrieval, workers, authentication and migrations |
| `backend/tests/` | Automated tests |
| `evaluation/` | Retrieval evaluation and saved results |
| `frontend/` | HTML, CSS and JavaScript, with no build step |
| `infra/` | AWS Terraform |
| `docs/` | [Design](docs/DESIGN.md), [features](docs/FEATURES.md), [evaluation](docs/EVALUATION.md) and [AWS guide](docs/AWS.md) |

## Licence

[MIT](LICENSE)
