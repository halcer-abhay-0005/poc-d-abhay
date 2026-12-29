# Project D — Contract Review Assistant

An assistant that checks vendor contracts against a company playbook, flags risky and missing clauses with page-level evidence, and leaves every decision to an assigned human reviewer.

> **Status:** Day 2 foundation implemented (database, migrations, RLS, auth, contracts, rules, tests). The review graph, ingestion and evaluation follow on Days 3–4.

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
- PostgreSQL 16 + pgvector
- Argon2id passwords, HS256 JWT access tokens, PostgreSQL-backed login rate limiting
- Local Ollama models (planned runtime): `qwen3:8b` and `nomic-embed-text:v1.5`
- pytest, Docker Compose, environment-based configuration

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

For faster local model inference on Apple Silicon you can run Ollama on the host and use:

```bash
docker compose -f docker-compose.yml -f compose.host-ollama.yaml up --build
```

Seed the first legal admin (idempotent):

```bash
docker compose exec api python -m app.cli.seed_admin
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

# 4. Create a playbook rule (needs Ollama for the real embedding)
curl -s -X POST $BASE/rules \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"clause_type":"liability_cap","title":"Minimum liability cap","preferred_wording":"Aggregate liability capped at no less than 12 months fees.","unacceptable_wording":"Cap below 12 months fees, or no liability cap at all.","severity":"high","is_required":true}'

# 5. Upload a contract
curl -s -X POST $BASE/contracts \
  -H "Authorization: Bearer $TOKEN" \
  -F 'title=Nimbus SaaS Agreement' -F 'vendor_name=Nimbus Analytics' \
  -F 'file=@sample_data/contracts/C-01_nimbus_analytics_saas.pdf'

# 6. Assign the reviewer to the contract (use the contract id and reviewer id)
curl -s -X PUT $BASE/contracts/<contract_id>/assignments/<reviewer_id> \
  -H "Authorization: Bearer $TOKEN" -o /dev/null -w '%{http_code}\n'
```

## Local development (without building the API image)

```bash
uv sync --python 3.12          # or: uv venv --python 3.12 && uv pip install -e . --group dev
docker compose up -d db        # Postgres 16 + pgvector on localhost:5432

export APP_DATABASE_URL=postgresql+asyncpg://app_api:change-me-local-app-api-password@localhost:5432/project_d
export MIGRATION_DATABASE_URL=postgresql+asyncpg://project_d_admin:change-me-local-db-admin-password@localhost:5432/project_d
export EMBEDDING_PROVIDER=fake   # optional: avoids calling Ollama while developing

.venv/bin/alembic upgrade head
.venv/bin/uvicorn app.main:app --reload
```

## Tests

```bash
docker compose up -d db
.venv/bin/pytest
```

Integration tests recreate a dedicated `project_d_test` database, run all migrations, and call the API as the restricted `app_api` role so RLS is actually exercised. Model/embedding calls use a deterministic fake provider; no Ollama is needed for the test suite.

## Design documents

- [Architecture and Day 1 design](docs/architecture.md) — problem statement, permissions, data model, review graph, API, model choices and runtime design.
- [Requirements traceability matrix](docs/requirements-traceability.md) — every brief requirement mapped to design location and delivery stage.
- [Sample data and answer key](docs/sample-data.md) — 10 synthetic contracts, 15-rule playbook and planted-issue key.
- [Evaluation protocol](docs/evaluation.md) — split, counting rules, baseline/improvement definitions and reporting template.
- [`.env.example`](.env.example) — placeholder environment variables; copy to `.env` before local use.

## Repository rules

- Never commit secrets, `.env` files, virtual environments, database files or large binaries.
- Keep changes small and explainable. Do not commit without approval.
