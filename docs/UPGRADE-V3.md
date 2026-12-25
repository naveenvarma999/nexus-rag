# Version 3: attachments beside the question

## What changed

The Ask Nexus composer now has a + Attach file button, filename/size card, local image preview, upload progress, cancellation and removal. One selected attachment supplies the evidence for the question; no attachment retains the existing library RAG flow. Uploads accept PDF, UTF-8 TXT/Markdown, PNG, JPEG and WebP, from 1 to exactly 50,000,000 bytes (50 MB). Larger uploads are rejected. The attachment remains selected for follow-up questions until removed. It is not automatically added to the persistent indexed library.

The application API receives only metadata. The browser uploads bytes directly to a private S3-compatible bucket using a short-lived, exact-length, conditional signed PUT. Completion checks the stored size. Every API call checks authentication, CSRF, ownership and expiry. Removal tombstones the record so reusing an old signed URL cannot restore access. Per-account limits: ten active attachments, 200 MB of reserved storage, ten new upload reservations per hour. Failed uploads can temporarily consume reservations. Existing distributed RAG limits also protect attachment questions.

Text and PDF questions use eight keyword-ranked excerpts across the file; this is bounded lexical retrieval rather than the indexed library's vector search. It does not guarantee whole-document summary coverage. Text-based PDFs support up to 500 pages and ten million extracted characters. Encrypted PDFs are rejected. Scanned PDFs need OCR; upload a page as an image instead. Images support up to 40 megapixels and are resized to 1568 pixels before analysis. A vision-capable Bedrock chat model is required. Parser subprocesses have a 35-second timeout and Linux memory/CPU limits. Valid upload size does not guarantee a complex file can be processed. There is no malware-scanning service in this release.

Attachments become inaccessible after 24 hours. On AWS, an S3 lifecycle rule removes stored objects after two days (object-store expiration is asynchronous). Locally, expired files stay on your disk until you run `docker compose run --rm api python -m app.cleanup`. Removed originals are deleted immediately, with a tombstone preventing API access if a still-valid signed upload is replayed. Administrators may run the existing cleanup task using a database maintenance role capable of reading expired attachment rows; normal API RLS intentionally prevents cross-user cleanup.

## Update an existing local project

1. Back up your existing project. Extract the supplied V3 ZIP and copy its project contents into your existing `nexus-rag` folder. Preserve your own `.env` and `.git` folder. Do not run Git commands from Downloads.
2. Add these LOCAL DEVELOPMENT values to your existing `.env` (use the matching storage values in compose.yaml):

```dotenv
UPLOAD_BUCKET=nexus-attachments
UPLOAD_ENDPOINT=http://storage:9000
UPLOAD_PUBLIC_ENDPOINT=http://localhost:9000
UPLOAD_ACCESS_KEY=nexus-local
UPLOAD_SECRET_KEY=development-storage-only-change-me
```

These local credentials are only for the loopback-bound development container. Do not reuse them in production. Keep your existing AUTH_SECRET, database and Bedrock settings. Docker Desktop must be running.

3. Run from your existing `nexus-rag` folder:

```powershell
docker compose up -d db storage
docker compose build
docker compose run --rm migrate
docker compose up -d
```

4. Open http://localhost:8000, sign in, choose **Ask Nexus → + Attach file**, wait for Ready, enter a question and submit. If storage is still starting, wait a few seconds and retry. AI calls require your Bedrock credentials/model access; local SeaweedFS only provides storage.

## AWS

Terraform adds an encrypted private bucket, public-access blocking, TLS enforcement, exact-origin CORS, expiration lifecycle and object-only permissions for the API task. It passes UPLOAD_BUCKET into ECS. Leave UPLOAD_ENDPOINT, UPLOAD_PUBLIC_ENDPOINT, UPLOAD_ACCESS_KEY and UPLOAD_SECRET_KEY unset on AWS: use the ECS task role. No AWS deployment is performed by downloading this project or passing CI. Use the existing AWS deployment guide and review Terraform's plan/cost before applying. The browser connects directly to the bucket; the API Gateway's request size remains small.

## GitHub

After copying the files, run from the existing project folder:

```powershell
cd "C:\Users\NAVEEN VARMA\Downloads\nexus-rag"
git remote -v
git status
```

Ensure the remote is your `nexus-rag` repository. Then stage the changed source files (never `.env`) and commit/push. GitHub Actions should run both the original security tests and the new attachment tests.

## Verification

The local Python suite passes with five PostgreSQL-only tests skipped; GitHub Actions runs those against PostgreSQL. Tests cover size boundaries, signed upload conditions, ownership, size mismatch, removed-upload replay, question grounding, image parsing and a real 50 MB text file with evidence at its end. Object-storage behavior is mocked in the Python API tests; these do not prove AWS deployment. The separate Floot port was tested against real private storage with a 50 MB upload, image question and PDF question. Floot supports native PDF vision, while this Python parser currently handles text-based PDF extraction.

Local verification result: 29 passed, 5 skipped (PostgreSQL-only), 1 existing deprecation warning. JavaScript syntax and Python compilation pass. Terraform fmt and init pass; validate is blocked in this environment by an AWS provider cache checksum mismatch. Run the repository CI on GitHub after pushing. Docker/MinIO startup could not be exercised here; Docker is unavailable and direct MinIO downloads were unavailable.
