# Feature reference

What the application does, in detail. [DESIGN.md](DESIGN.md) explains why it works this way.

| Capability | Behavior |
|---|---|
| Create account | Six-digit cryptographically random email code; 10-minute expiry; account is created only after verification |
| Passwords | Argon2id with per-password salts, 19 MiB memory, two iterations, one lane; 12–128 character passwords |
| Login lockout | Five consecutive incorrect password attempts lock password sign-in for one hour; database row locking coordinates replicas |
| OTP lockout | Five incorrect codes lock that email/purpose for one hour, including across resends |
| Forgot password | Generic response, expiring one-use email code, password confirmation in UI, all existing sessions revoked on reset |
| JWT | 15-minute signed access token in an HttpOnly cookie; issuer, audience, signature and required claims checked |
| Refresh | Opaque random token, only an HMAC digest stored; rotation on every refresh; replay revokes the entire session family |
| Logout | Revokes the server-side session and blacklists its issued access-token IDs; copied tokens stop working |
| Sessions | 30-day absolute lifetime, 30-minute request inactivity limit, five-session cap, user-visible revocation controls |
| Google | Authorization code flow with state, nonce, PKCE and signature-verified Google ID token; no unsafe automatic linking to an existing password account |
| Request security | Same-origin mutations, CSRF token bound to session, strict CSP, production secure cookies, bounded request body |
| Email | Encrypted transactional database outbox; SES worker with bounded retries; no public endpoint exposes OTPs |
| Rate limiting | Shared PostgreSQL token buckets with continuous refill plus account locks; `429` and `Retry-After` |
| RAG | Durable background text/Markdown ingestion; Bedrock Titan embeddings; hybrid pgvector and keyword retrieval; Bedrock Converse answers with source excerpts |
| Private data | Ownership filters plus forced PostgreSQL RLS; identity set per transaction; separate index/mail DB roles |
| Quality and usage | Per-user dashboard of answer time, failures, tokens, estimated cost and thumbs up/down; stores numbers only, never question or document text |
| History | Latest 100 saved questions and answers shown; user can clear all history |
| AWS | Terraform for HTTP API Gateway → private ALB → ECS Fargate; RDS PostgreSQL Multi-AZ; IAM, Secrets Manager, WAF, autoscaling and CloudWatch |

## Daily maintenance

Run `python -m app.cleanup` once a day using an ECS task override or a scheduled container job. It removes expired authentication records and rate buckets, processed email payload records, expired work leases and audit events older than 90 days. It does not remove customer documents/history. Monitor pending and failed email/indexing jobs before deleting processed outbox records. Auth gate rows persist; set an account-erasure/retention policy before a public launch.

## Database migrations

The migration command creates the schema and applies recorded upgrades; the current schema version is 4. Running it again is safe. Back up first, and run it as a separate task, never on every API start. Upgrade notes: [version 2](UPGRADE-V2.md), [version 3](UPGRADE-V3.md), [version 4](UPGRADE-V4.md).
