# Project D — Contract Review Assistant

An assistant that checks vendor contracts against a company playbook, flags risky and missing clauses with page-level evidence, and leaves every decision to an assigned human reviewer.

> **Status:** Days 1–3 complete. Day 2 foundation is merged to `main`; Day 3 ingestion, retrieval and the 20-check real-model smoke baseline are implemented and measurable (16/20 checks; `docs/evaluation.md` §6.5). The full 30-check B0/I1 comparison, final documentation and presentation follow on Days 4–5.

## What it does

1. Accept vendor contracts as PDF or DOCX and split them into page-aware clauses.
2. Classify each clause, retrieve the matching playbook rules and assess risk.
3. Verify every quoted finding against the contract text and derive its page from document offsets.
4. Check for required clause types that are missing from the contract.
5. Pause for an assigned reviewer to accept, reject or edit every finding, with a comment.
6. Produce a frozen summary report once every finding has a decision.

The tool **advises**; it never approves a contract. A reviewer always decides.

## Roles

- **Legal admin:** manages playbook rules, uploads contracts, assigns reviewers and can start a review.
- **Reviewer:** starts and reviews assigned contracts, decides findings and reads reports. Cannot edit rules or see unassigned contracts.

## Stack

- Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2 (async), Alembic
- PostgreSQL 16 + pgvector (HNSW cosine indexes)
- LangChain (PyMuPDF/Docx2txt loaders, recursive splitter, prompts, structured output, custom retrievers)
- LangGraph with PostgreSQL checkpointer (`AsyncPostgresSaver`)
- Local Ollama models: `qwen3:8b` and `nomic-embed-text:v1.5`
- Argon2id passwords, HS256 JWT access tokens, PostgreSQL-backed login rate limiting, RLS
- pytest with deterministic fake model/embedding providers, Docker Compose

## Quick start (Docker Compose)

```bash
cp .env.example .env
# Edit .env and replace every placeholder password/secret, for example:
#   openssl rand -hex 32        # JWT_SECRET
# Regenerate the passwords inside APP_DATABASE_URL, WORKER_DATABASE_URL and
# MIGRATION_DATABASE_URL so they match APP_API_DB_PASSWORD and APP_WORKER_DB_PASSWORD.

docker compose up --build
```

- `db` creates the restricted `app_api` and `app_worker` roles on first start.
- `ollama-init` pulls `qwen3:8b` and `nomic-embed-text:v1.5` once (first run is slower).
- `api` runs `alembic upgrade head` and serves OpenAPI at <http://localhost:8000/docs>.
- `worker` claims queued/resumable runs, executes the LangGraph pipeline, and resumes paused reviews after decisions.
- The API image includes headless LibreOffice so DOCX uploads are converted to a canonical PDF for page-accurate findings.

For faster local inference on Apple Silicon you can run Ollama natively on the host and use:

```bash
docker compose -f docker-compose.yml -f compose.host-ollama.yaml up --build
```

Seed the first legal admin (idempotent) and the 15 playbook rules:

```bash
docker compose exec api python -m app.cli.seed_admin
docker compose exec api python -m app.cli.seed_rules
```

Registration (`POST /auth/register`) always creates a `reviewer`; admins only come from the seed CLI.

## Sample requests

```bash
BASE=http://localhost:8000

# 1. Register a reviewer
curl -s -X POST $BASE/auth/register \
  -H 'Content-Type: application/json' \
  -d '{"email":"reviewer@example.test","password":"ReviewerPass12345!","full_name":"Reviewer One"}'

# 2. Log in as the seeded admin
TOKEN=$(curl -s -X POST $BASE/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"email":"admin@example.test","password":"change-me-local-admin-password"}' \
  | python3 -c 'import sys,json; print(json.load(sys.stdin)["access_token"])')

# 3. Who am I
curl -s $BASE/auth/me -H "Authorization: Bearer $TOKEN"

# 4. Create a playbook rule (or use `python -m app.cli.seed_rules` for all 15)
curl -s -X POST $BASE/rules \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"clause_type":"liability_cap","title":"Minimum liability cap","preferred_wording":"Aggregate liability capped at no less than 12 months fees.","unacceptable_wording":"Cap below 12 months fees, or no liability cap at all.","severity":"high","is_required":true}'

# 5. Upload a contract (the corpus is in sample_data/contracts)
curl -s -X POST $BASE/contracts \
  -H "Authorization: Bearer $TOKEN" \
  -F 'title=C-01' -F 'vendor_name=Nimbus Analytics' \
  -F 'file=@sample_data/contracts/C-01_nimbus_analytics_saas.pdf'

# 6. Assign the reviewer (use reviewer id from /auth/me)
curl -s -X PUT $BASE/contracts/<contract_id>/assignments/<reviewer_id> \
  -H "Authorization: Bearer $TOKEN" -o /dev/null -w '%{http_code}\n'

# 7. Start a review run (202 Accepted with run_id and status_url)
curl -s -X POST $BASE/contracts/<contract_id>/review -H "Authorization: Bearer $TOKEN"

# 8. Poll the run, then read findings (as the assigned reviewer)
curl -s $BASE/runs/<run_id> -H "Authorization: Bearer $TOKEN"
curl -s $BASE/contracts/<contract_id>/findings -H "Authorization: Bearer $REVIEWER_TOKEN"

# 9. Decide each finding with a comment
curl -s -X PATCH $BASE/findings/<finding_id> \
  -H "Authorization: Bearer $REVIEWER_TOKEN" -H 'Content-Type: application/json' \
  -d '{"action":"accept","comment":"Confirmed against the playbook."}'

# 10. Once the last decision is saved the worker builds the frozen report
curl -s $BASE/contracts/<contract_id>/report -H "Authorization: Bearer $REVIEWER_TOKEN"
```

## Evaluation

The corpus generator and answer key live in `sample_data/` (10 synthetic contracts, 15 rules, 26 planted clause risks + 2 missing clauses). Regenerate with:

```bash
python sample_data/build_corpus.py      # needs PyMuPDF + reportlab + python-docx
```

Day 3 baseline result: **16/20 smoke checks** on C-01/C-02/C-03 (B0 vector-only); full metrics and failure notes are in `docs/evaluation.md` §6.5.

Run the Day 3 20-check smoke baseline (B0 = `vector_only`, top-5, threshold 0.35; contracts and checks in `sample_data/smoke20.json`):

```bash
docker compose run --rm -v "$PWD/eval_results:/app/eval_results" worker \
  python -m app.cli.eval run --label B0-smoke20 --smoke20 \
  --retrieval-mode vector_only --threshold 0.35 \
  --output /app/eval_results/B0_smoke20.json
```

Run the full 30-check corpus evaluation for the before/after report (I1 = `hybrid`, exact-type union + calibrated threshold 0.707 from `sample_data/threshold_calibration.json`):

```bash
docker compose run --rm -v "$PWD/eval_results:/app/eval_results" worker \
  python -m app.cli.eval run --label B0 --retrieval-mode vector_only --threshold 0.35 \
  --output /app/eval_results/B0.json

docker compose run --rm -v "$PWD/eval_results:/app/eval_results" worker \
  python -m app.cli.eval run --label I1 --retrieval-mode hybrid --threshold 0.707 \
  --output /app/eval_results/I1.json
```

Recompute the development-split threshold calibration with real embeddings:

```bash
docker compose run --rm worker python -m app.cli.calibrate_threshold
```

For a fast offline pipeline check set `EMBEDDING_PROVIDER=fake LLM_PROVIDER=fake OLLAMA_EMBED_MODEL=fake-embedding-768 OLLAMA_CHAT_MODEL=fake-chat`; the deterministic fake provider is only for tests and smoke checks.

## Local development (without building the API image)

```bash
uv sync --python 3.12          # Python 3.12 is required (e.g. /opt/homebrew/bin/python3.12)
docker compose up -d db        # Postgres 16 + pgvector on localhost:5432

export APP_DATABASE_URL=postgresql+asyncpg://app_api:change-me-local-app-api-password@localhost:5432/project_d
export WORKER_DATABASE_URL=postgresql+asyncpg://app_worker:change-me-local-app-worker-password@localhost:5432/project_d
export MIGRATION_DATABASE_URL=postgresql+asyncpg://project_d_admin:change-me-local-db-admin-password@localhost:5432/project_d
export UPLOAD_DIR=./uploads
export EMBEDDING_PROVIDER=fake LLM_PROVIDER=fake OLLAMA_EMBED_MODEL=fake-embedding-768 OLLAMA_CHAT_MODEL=fake-chat

.venv/bin/alembic upgrade head
.venv/bin/uvicorn app.main:app --reload
.venv/bin/python -m app.worker
```

DOCX ingestion needs LibreOffice (`soffice`) available locally; the Docker image already includes it. PDF contracts work without it.

## Tests

```bash
docker compose up -d db
.venv/bin/pytest
```

Integration tests recreate a dedicated `project_d_test` database, run all migrations, and call the API as the restricted `app_api` role so RLS is actually exercised. The LangGraph flow is tested with deterministic fake providers and both the in-memory and real PostgreSQL checkpointers. No Ollama is needed for the test suite.

## Design documents

- [Architecture and Day 1 design](docs/architecture.md) — problem statement, permissions, data model, review graph, API, model choices and runtime design.
- [Requirements traceability matrix](docs/requirements-traceability.md) — every brief requirement mapped to design location and delivery stage.
- [Sample data and answer key](docs/sample-data.md) — 10 synthetic contracts, 15-rule playbook and planted-issue key.
- [Evaluation protocol](docs/evaluation.md) — split, counting rules, baseline/improvement definitions and reporting template.
- [`.env.example`](.env.example) — placeholder environment variables; copy to `.env` before local use.

## Repository rules

- Never commit secrets, `.env` files, virtual environments, database files or large binaries.
- Keep changes small and explainable. Do not commit without approval.
