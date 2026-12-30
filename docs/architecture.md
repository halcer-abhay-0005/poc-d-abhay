# Project D — Architecture and Day 1 Design

- **Status:** Day 1 design baseline for review
- **Date:** 2026-12-28
- **Scope:** problem statement, permissions, data model, LangGraph design, API and model choices

This document is the source of truth for implementation. It covers the Day 1 deliverables and the decisions that later code and tests must follow.

**Related documents**

- [Requirements traceability matrix](requirements-traceability.md) — every brief requirement mapped to its design location and delivery stage
- [Sample data and answer key](sample-data.md) — synthetic corpus, 15-rule playbook and planted-issue key
- [Evaluation protocol](evaluation.md) — metrics, baseline/improvement definitions and reporting format

---

## 1. Problem statement

A legal team reads every vendor contract line by line against a playbook that changes over time. It needs risky or missing clauses found first, with enough evidence to trust each result, while keeping a person accountable for every decision.

**Project D is a contract-review assistant that:**

1. Accepts a vendor contract as PDF or DOCX and turns it into page-aware clauses.
2. Evaluates clauses against the playbook version active when the review is started.
3. Produces evidence-backed findings for risky clauses and for required clauses that are missing.
4. Pauses for an assigned reviewer to accept, reject or edit each finding, with a comment.
5. Produces a frozen report from the review snapshot and the reviewer's decisions.

**It never approves a contract.** A contract status of `review_complete` means the human review finished, not that the contract is legally approved.

### 1.1 Goals

- Find planted risky clauses with a rule reference, risk level, reason, suggested wording, exact quote and page.
- Report missing required clause types explicitly.
- Avoid heavy false-positive noise on compliant contracts.
- Make rule changes affect only future runs; old findings and reports keep their original rule text.
- Complete a 50-page contract asynchronously and survive process restarts.
- Keep contract text on the local machine by default.
- Enforce roles and ownership at the API, in database queries/RLS and in vector search.
- Measure latency, token usage and cost per run.

### 1.2 Scope boundaries

**In scope for the baseline**

- Authentication, roles and ownership
- Contract upload, metadata, listing and deletion
- Reviewer assignment
- Versioned playbook rules
- Review runs, findings, decisions and reports
- Ingestion, clause-aware chunking, embeddings and retrieval
- Automated tests with model calls mocked

**Out of scope for the baseline**

- OCR for scanned PDFs
- E-signature, negotiation or automatic contract approval
- Cross-contract question answering
- Multi-tenant organisations, SSO or refresh tokens
- Full user interface (API and OpenAPI docs are the interface)
- Version comparison, DOCX export and parallel clause checks (stretch goals)

### 1.3 Roles and permissions

Registration creates a **reviewer** only. Admin users are created by a CLI seed command, so nobody can self-promote. Role and ownership are loaded from the database on every request; a role claim in the JWT is never trusted for authorization.

| Capability | Legal admin | Reviewer |
|---|---|---|
| Register / log in / view own profile | Yes | Yes |
| List contracts | All active contracts | Assigned active contracts only |
| Upload a contract and edit its metadata | Yes | No |
| Delete a contract | Yes | No |
| Assign or unassign reviewers | Yes | No |
| Read rules and rule versions | Yes | Yes (read-only) |
| Create, edit or deactivate rules | Yes | No |
| Start a review run | Yes | Yes, on an assigned contract |
| View runs, findings and reports | Yes | Assigned contracts only |
| Accept, reject or edit a finding | **No** | **Yes, if assigned** |

Keeping the admin out of finding decisions follows the brief's role split and provides separation of duties: the person who manages rules does not decide whether a finding is accepted.

### 1.4 How the design satisfies the demo cases

| Demo case | Design feature |
|---|---|
| A risky clause is flagged with page and reason | Structured finding, exact-quote verification and page numbers derived by code from document offsets |
| A missing liability cap is reported | Deterministic missing-clause check over required rules in the run snapshot |
| A compliant contract is not flagged heavily | Candidate-rule gating, similarity threshold and skipping clauses with no applicable rule |
| Changing a rule changes the next run, not past reports | Immutable rule versions, per-run rule snapshot and frozen report payload |
| A long contract completes | Separate worker, batched classification, bounded graph state and no HTTP timeout |
| A reviewer cannot open an unassigned contract | API authorization, scoped database queries, RLS and scoped vector search |

### 1.5 Design principles

1. **Evidence before assertion.** The LLM never supplies page numbers. Code locates the quoted text in the clause and derives the page from character offsets.
2. **Human authority.** AI findings, reviewer decisions and final report content are separate records.
3. **Append-only history.** Rule versions are never overwritten. A run's rules are pinned at creation. Completed reports are never rebuilt from live rules.
4. **Least privilege.** Authorization is checked at the API, in the database and in vector retrieval.
5. **Uncertainty is visible.** Low-confidence or unverifiable output becomes a manual-check item, not a silent miss or a confident false claim.

---

## 2. System architecture

```mermaid
flowchart LR
    CLIENT["API client / optional UI"] -->|"HTTPS + JWT"| API["FastAPI API"]
    API --> DB[("PostgreSQL 16 + pgvector<br/>application tables")]
    API --> FILES[("File volume<br/>original uploads + canonical PDFs")]
    WORKER["Review worker<br/>LangGraph"] --> DB
    WORKER --> FILES
    WORKER --> OLLAMA["Local Ollama<br/>qwen3:8b + nomic-embed-text"]
    WORKER --> CKPT[("LangGraph checkpoint tables<br/>same PostgreSQL instance")]
    API -.->|"creates run + rule snapshot"| DB
    WORKER -.->|"claims queued runs"| DB
```

### 2.1 Components

| Component | Responsibility | Why |
|---|---|---|
| FastAPI API | Auth, CRUD, assignments, API validation, authorization, starting runs, saving decisions | Synchronous, well-documented interface with Pydantic v2 and OpenAPI |
| Review worker | Claims queued/resumable runs, executes the LangGraph pipeline, writes findings and reports | A 50-page review must not hold an HTTP request open and must survive API restarts |
| PostgreSQL 16 + pgvector | Application data, rules, clauses, chunks/embeddings, runs, findings, decisions, reports and checkpoints | One transactional store gives cascading deletes, SQL joins for ownership and snapshot filters for retrieval |
| File volume | Original PDF/DOCX and canonical PDF for each contract | Large binaries do not belong in the database or git |
| Ollama | Local chat and embedding models | Keeps contract text local and avoids per-token API cost |

### 2.2 One review request end to end

1. An admin uploads a contract. The API validates type and size, stores the original under a UUID storage key, hashes it and inserts an `uploaded` contract.
2. The admin assigns at least one active reviewer.
3. An admin or assigned reviewer calls `POST /contracts/{id}/review`.
4. In one transaction the API checks there is no active run, creates the run, inserts `run_rule_snapshots` for every active current rule version, sets the contract to `in_review` and returns `202` with the run ID.
5. The worker claims the queued run with `FOR UPDATE SKIP LOCKED` and holds a run-level advisory lock. It executes the graph with LangGraph `thread_id = run_id`.
6. The graph ingests the contract if needed, classifies clauses, retrieves rules, assesses clauses, verifies quotes, writes findings and pauses at `human_review` if there are findings.
7. The assigned reviewer decides every finding. The last decision moves the run to `building_report` and requests a graph resume. The worker resumes the graph, builds the frozen report and marks the run `completed`.

### 2.3 Technology baseline

| Area | Choice |
|---|---|
| Language / runtime | Python 3.12 |
| API | FastAPI, Pydantic v2, OpenAPI at `/docs` |
| Database | PostgreSQL 16 with pgvector, SQLAlchemy 2 async (`asyncpg`), Alembic |
| Models | Ollama: `qwen3:8b` for classification and assessment, `nomic-embed-text:v1.5` for embeddings |
| Orchestration | LangChain for loaders, splitters, prompts, structured output and retrieval; LangGraph for the review graph |
| Checkpointing | `AsyncPostgresSaver` in a separate `langgraph` schema |
| Tests | pytest, deterministic fake model providers, `InMemorySaver` for graph unit tests |
| Runtime | Docker Compose: API, worker, PostgreSQL/pgvector and Ollama (with a documented host-Ollama override for development on Apple Silicon) |

### 2.4 Local runtime, Docker Compose and environment

The brief requires `docker compose up` to start everything and an `.env.example` to be provided.

**Default Compose services**

| Service | Image / build | Responsibility | Startup dependencies |
|---|---|---|---|
| `db` | `pgvector/pgvector:pg16` | Application tables, vector columns and LangGraph checkpoint schema | Named data volume; healthcheck with `pg_isready` |
| `ollama` | `ollama/ollama` | Local chat and embedding inference | Named model volume; healthcheck on `/api/tags` |
| `ollama-init` | `ollama/ollama` (one-shot) | Idempotently pulls `qwen3:8b` and `nomic-embed-text:v1.5` | Waits for `ollama` healthy, runs `ollama pull` for both models, exits 0 |
| `api` | Local Dockerfile | FastAPI on port 8000 | `db` healthy and `ollama-init` completed successfully; runs Alembic migrations before serving |
| `worker` | Same image as `api`, different command | Claims runs, runs the graph, resumes after decisions | Same dependencies as `api` |

`docker compose up --build` starts these services, pulls the model files on first run (network needed once; downloads are cached in the model volume) and serves `/docs`. The first start is therefore slower than later starts. Default `.env` values are supplied in `.env.example`; real secrets are generated locally and never committed.

**Apple Silicon development override:** Docker on macOS does not give containers Metal acceleration, so the default Ollama container runs on CPU. For faster local development the override file `compose.host-ollama.yaml` removes the container dependency and points `OLLAMA_BASE_URL` at `http://host.docker.internal:11434`; Ollama then runs natively on the host. This is an optional speed path. The default Compose file remains fully self-contained for a fresh clone and for the reviewer.

**`.env.example` variables** (no real secrets; the file is committed, `.env` is ignored):

| Variable | Purpose / default |
|---|---|
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | Local database bootstrap. Password is a placeholder that must be changed in `.env` |
| `APP_API_DB_PASSWORD`, `APP_WORKER_DB_PASSWORD` | Passwords used by the database init script to create the restricted API role and the separate worker role |
| `APP_DATABASE_URL` | API connection as the restricted `app_api` role |
| `WORKER_DATABASE_URL` | Worker connection as the separate `app_worker` role |
| `JWT_SECRET` | Placeholder; generate a random value for local use |
| `JWT_EXPIRES_MINUTES` | Access token lifetime, default `30` |
| `SEED_ADMIN_EMAIL`, `SEED_ADMIN_PASSWORD` | Inputs to the idempotent admin seed CLI; password placeholder only |
| `OLLAMA_BASE_URL` | Default `http://ollama:11434`; overridden to `http://host.docker.internal:11434` in the host override |
| `OLLAMA_CHAT_MODEL` | `qwen3:8b` |
| `OLLAMA_EMBED_MODEL` | `nomic-embed-text:v1.5` |
| `UPLOAD_DIR` | `/data/uploads` inside the container |
| `MAX_UPLOAD_MB` | `20` |
| `LOGIN_RATE_LIMIT_EMAIL` / `LOGIN_RATE_LIMIT_IP` | Failed-login limits per window |
| `LOGIN_RATE_WINDOW_MINUTES` | Rate-limit window, default `15` |
| `LOG_LEVEL` | `INFO` by default |
| `LANGSMITH_TRACING` | `false` by default; no prompts or contract text leave the machine |

The exact variable names above are reflected in the committed `.env.example`.

---

## 3. Data model

### 3.1 Conventions

- Externally visible primary keys are UUIDs generated by PostgreSQL (`gen_random_uuid()`); internal log tables may use `bigserial`.
- All timestamps are `timestamptz` in UTC. Date-only contract terms are `date`.
- Character offsets are 0-based, end-exclusive offsets into the canonical extracted document text. Page numbers are 1-based pages of the canonical PDF.
- Enumerations are native PostgreSQL enums or lookup tables. `clause_types` is a lookup table so routine rule additions do not need a migration.
- `risk_level` values are `low`, `medium`, `high`, `critical` and `unknown`. Rule `severity` and reviewer-edited risk allow only `low`–`critical`; findings always carry a risk level. `unknown` is used when a quote could not be verified and `needs_manual_review = true` makes the uncertainty explicit.
- Child rows cascade with the aggregate root they belong to. Immutable rule versions are never deleted; references to them use `RESTRICT`.
- All application tables live in `public`; LangGraph checkpoint tables live in the `langgraph` schema and are managed by the library.

### 3.2 ER diagram

```mermaid
erDiagram
    USERS ||--o{ CONTRACTS : creates
    USERS ||--o{ ASSIGNMENTS : "assigned as reviewer"
    USERS ||--o{ ASSIGNMENTS : "assigns"
    CONTRACTS ||--o{ ASSIGNMENTS : has
    CONTRACTS ||--o{ CLAUSES : contains
    CLAUSES ||--o{ CLAUSE_CHUNKS : "split into"
    CLAUSE_TYPES ||--o{ RULE_VERSIONS : categorises
    CLAUSE_TYPES ||--o{ RUN_CLAUSE_CLASSIFICATIONS : labels
    USERS ||--o{ RULES : creates
    RULES ||--o{ RULE_VERSIONS : owns
    USERS ||--o{ RULE_VERSIONS : publishes
    CONTRACTS ||--o{ REVIEW_RUNS : has
    USERS ||--o{ REVIEW_RUNS : triggers
    REVIEW_RUNS ||--o{ RUN_RULE_SNAPSHOTS : pins
    RULES ||--o{ RUN_RULE_SNAPSHOTS : "pinned as"
    RULE_VERSIONS ||--o{ RUN_RULE_SNAPSHOTS : "pinned version"
    REVIEW_RUNS ||--o{ RUN_CLAUSE_CLASSIFICATIONS : records
    CLAUSES ||--o{ RUN_CLAUSE_CLASSIFICATIONS : "classified in"
    REVIEW_RUNS ||--o{ FINDINGS : produces
    RULE_VERSIONS ||--o{ FINDINGS : "basis of"
    CLAUSES ||--o{ FINDINGS : "cited by"
    FINDINGS ||--o| FINDING_DECISIONS : "decided by"
    USERS ||--o{ FINDING_DECISIONS : makes
    REVIEW_RUNS ||--o| REPORTS : yields
    CONTRACTS ||--o{ REPORTS : receives
    REVIEW_RUNS ||--o{ LLM_CALLS : logs
```

`rules.current_version_id` points at the current `rule_versions` row. `findings` reaches the snapshot through the composite FK `(run_id, rule_version_id) -> run_rule_snapshots`.

### 3.3 Tables, keys and indexes

#### Identity and access

| Table | Columns | Keys, constraints and indexes |
|---|---|---|
| `users` | `id uuid PK`; `email varchar(320) NOT NULL` (normalised lowercase); `password_hash text NOT NULL`; `full_name varchar(200) NOT NULL`; `role user_role NOT NULL` (`admin`, `reviewer`); `is_active boolean NOT NULL DEFAULT true`; `created_at`, `updated_at timestamptz NOT NULL` | Unique index on `lower(email)`. Password hash is Argon2id only. No hard deletes; deactivate with `is_active`. |
| `assignments` | `contract_id uuid NOT NULL`; `reviewer_id uuid NOT NULL`; `assigned_by uuid NOT NULL`; `assigned_at timestamptz NOT NULL` | PK `(contract_id, reviewer_id)`; FK `contract_id` cascade; FKs to `users` restrict. Index `(reviewer_id, contract_id)` for “my contracts”. The API and service enforce that `reviewer_id` is an active user with role `reviewer`. |

#### Contracts and evidence

| Table | Columns | Keys, constraints and indexes |
|---|---|---|
| `contracts` | `id uuid PK`; `title varchar(300) NOT NULL`; `vendor_name varchar(200) NOT NULL`; `effective_date date NULL`; `expiry_date date NULL`; `status contract_status NOT NULL DEFAULT 'uploaded'`; `created_by uuid NOT NULL`; `original_filename text NOT NULL`; `storage_key text NOT NULL`; `canonical_key text NULL`; `mime_type varchar(100) NOT NULL`; `size_bytes bigint NOT NULL`; `sha256 char(64) NOT NULL`; `page_count int NULL`; `deleted_at timestamptz NULL`; `created_at`, `updated_at timestamptz NOT NULL` | FK `created_by -> users` restrict. Unique `storage_key`, unique `canonical_key` (nullable until ingestion creates it). Check `size_bytes > 0`, `page_count > 0` when present, and `effective_date <= expiry_date` when both are set. Partial index `ix_contracts_active (created_at DESC, id DESC) WHERE deleted_at IS NULL`. Index `(created_by)`. Status values: `uploaded`, `in_review`, `review_complete`. |
| `clauses` | `id uuid PK`; `contract_id uuid NOT NULL`; `clause_index int NOT NULL`; `section_label varchar(300) NULL`; `text text NOT NULL`; `page_start int NOT NULL`; `page_end int NOT NULL`; `char_start int NOT NULL`; `char_end int NOT NULL`; `created_at timestamptz NOT NULL` | FK `contract_id -> contracts` cascade. Unique `(contract_id, clause_index)`; unique `(contract_id, id)` as a composite-FK target; index `(contract_id)`. Checks: `clause_index >= 0`, `page_start >= 1`, `page_end >= page_start`, `char_start >= 0`, `char_end > char_start`. |
| `clause_chunks` | `id uuid PK`; `clause_id uuid NOT NULL`; `contract_id uuid NOT NULL`; `chunk_index int NOT NULL`; `text text NOT NULL`; `page_start int NOT NULL`; `page_end int NOT NULL`; `char_start int NOT NULL`; `char_end int NOT NULL`; `token_count int NOT NULL`; `embedding vector(768) NOT NULL`; `embedding_model varchar(100) NOT NULL`; `created_at timestamptz NOT NULL` | FKs `clause_id -> clauses` cascade and `contract_id -> contracts` cascade. Unique `(clause_id, chunk_index)`; index `(contract_id)`. Checks mirror `clauses`; `token_count > 0`. HNSW index on `embedding` using `vector_cosine_ops` (`m=16`, `ef_construction=64`). |

`clause_chunks.contract_id` is deliberately denormalised so vector queries can filter by contract without an extra join and cascade cleanly from the contract.

#### Playbook

| Table | Columns | Keys, constraints and indexes |
|---|---|---|
| `clause_types` | `code varchar(50) PK`; `label varchar(100) NOT NULL`; `description text NULL`; `sort_order smallint NOT NULL` | Seeded with `liability_cap`, `payment_terms`, `termination`, `confidentiality`, `data_protection`, `renewal`, `other`. Rules should not use `other` as a target type. |
| `rules` | `id uuid PK`; `created_by uuid NOT NULL`; `current_version_id uuid NULL`; `is_active boolean NOT NULL DEFAULT true`; `created_at`, `updated_at timestamptz NOT NULL` | Logical rule identity. FK `created_by -> users` restrict. FK `current_version_id -> rule_versions` restrict, null only inside the create transaction. Partial index on active rules useful for listing. Rules are deactivated, not deleted. The service allows at most one active required rule per `clause_type` (checked under a row lock to avoid duplicate missing-clause findings). |
| `rule_versions` | `id uuid PK`; `rule_id uuid NOT NULL`; `version_no int NOT NULL`; `clause_type varchar(50) NOT NULL`; `title varchar(200) NOT NULL`; `preferred_wording text NOT NULL`; `unacceptable_wording text NOT NULL`; `guidance text NULL`; `severity risk_level NOT NULL`; `is_required boolean NOT NULL DEFAULT false`; `embedding vector(768) NOT NULL`; `embedding_model varchar(100) NOT NULL`; `created_by uuid NOT NULL`; `created_at timestamptz NOT NULL` | FK `rule_id -> rules` restrict; FK `clause_type -> clause_types` restrict; FK `created_by -> users` restrict. Unique `(rule_id, version_no)`; unique `(id, rule_id)` as a composite-FK target if needed. Check `version_no >= 1`. Index `(clause_type)`. HNSW cosine index on `embedding`. **Append-only:** no update or delete API for versions. `severity` uses `risk_level` values `low`, `medium`, `high`, `critical`; check `severity <> 'unknown'`. |

A rule version's embedding is computed from its title, clause type, preferred wording, unacceptable wording and guidance before the transaction publishes the version. Publishing fails if the embedding call fails.

#### Review runs, findings and decisions

| Table | Columns | Keys, constraints and indexes |
|---|---|---|
| `review_runs` | `id uuid PK`; `contract_id uuid NOT NULL`; `run_no int NOT NULL`; `triggered_by uuid NOT NULL`; `status run_status NOT NULL DEFAULT 'queued'`; `thread_id text NOT NULL`; `graph_version varchar(50) NOT NULL`; `llm_model varchar(100) NOT NULL`; `embedding_model varchar(100) NOT NULL`; `prompt_version varchar(50) NOT NULL`; `resume_requested_at timestamptz NULL`; `error_code varchar(80) NULL`; `error_message text NULL`; `started_at timestamptz NULL`; `completed_at timestamptz NULL`; `created_at timestamptz NOT NULL` | FKs `contract_id -> contracts` cascade, `triggered_by -> users` restrict. Unique `(contract_id, run_no)`; unique `thread_id`. **Partial unique index on `(contract_id)` where status is `queued`, `running`, `awaiting_review` or `building_report`** — one active run per contract. Index `(status, created_at)` for worker polling and `(contract_id, created_at DESC)` for history. Status values: `queued`, `running`, `awaiting_review`, `building_report`, `completed`, `failed`, `cancelled`. Check `run_no >= 1`. |
| `run_rule_snapshots` | `run_id uuid NOT NULL`; `rule_id uuid NOT NULL`; `rule_version_id uuid NOT NULL`; `created_at timestamptz NOT NULL` | PK `(run_id, rule_version_id)`; unique `(run_id, rule_id)`; FKs to `review_runs` cascade, `rules` restrict, `rule_versions` restrict. This is the exact playbook the run may use. |
| `run_clause_classifications` | `run_id uuid NOT NULL`; `clause_id uuid NOT NULL`; `clause_type varchar(50) NOT NULL`; `confidence numeric(4,3) NULL`; `needs_manual_review boolean NOT NULL DEFAULT false`; `classifier_model varchar(100) NOT NULL`; `classifier_prompt_version varchar(50) NOT NULL`; `created_at timestamptz NOT NULL` | PK `(run_id, clause_id)`; FK `run_id -> review_runs` cascade; FK `clause_id -> clauses` cascade; FK `clause_type -> clause_types` restrict. Index `(run_id, clause_type)` for missing-clause coverage. Check `confidence BETWEEN 0 AND 1` when present. |
| `findings` | `id uuid PK`; `run_id uuid NOT NULL`; `contract_id uuid NOT NULL`; `rule_version_id uuid NOT NULL`; `clause_id uuid NULL`; `finding_type finding_type NOT NULL` (`clause_risk`, `missing_clause`); `risk_level risk_level NOT NULL`; `reason text NOT NULL`; `quote text NULL`; `quote_char_start int NULL`; `quote_char_end int NULL`; `page_start int NULL`; `page_end int NULL`; `suggested_wording text NULL`; `needs_manual_review boolean NOT NULL DEFAULT false`; `confidence numeric(4,3) NULL`; `created_at timestamptz NOT NULL` | FK `run_id -> review_runs` cascade; composite FK `(run_id, rule_version_id) -> run_rule_snapshots(run_id, rule_version_id)` so a finding can only cite a rule version pinned in its run; FK `contract_id -> contracts` cascade; composite FK `(contract_id, clause_id) -> clauses(contract_id, id)` so a finding cannot cite another contract's clause. Unique nulls-not-distinct index `(run_id, rule_version_id, finding_type, clause_id)` for idempotent deduplication. Indexes `(run_id, created_at)` and `(contract_id, run_id)`. Checks: `clause_risk` requires `clause_id` and `page_start`; a `clause_risk` with `needs_manual_review = false` requires a verified quote; a `clause_risk` without a quote must have `needs_manual_review = true` and `risk_level = 'unknown'`; `missing_clause` requires `clause_id IS NULL`, no quote, no page and `risk_level <> 'unknown'`; `quote`, `quote_char_start` and `quote_char_end` are either all null or all non-null, with `quote_char_end > quote_char_start`. **Immutable AI output.** |
| `finding_decisions` | `id uuid PK`; `finding_id uuid NOT NULL`; `reviewer_id uuid NOT NULL`; `action decision_action NOT NULL` (`accept`, `reject`, `edit`); `comment text NOT NULL`; `edited_risk_level risk_level NULL`; `edited_reason text NULL`; `edited_suggested_wording text NULL`; `decided_at`, `updated_at timestamptz NOT NULL` | FK `finding_id -> findings` cascade; FK `reviewer_id -> users` restrict. Unique `finding_id` — one current decision per finding. Index `(reviewer_id)`. Check: `edit` requires at least one edited field; other actions require all edited fields null; `edited_risk_level` is either null or one of `low`, `medium`, `high`, `critical`; `comment` must be non-blank. The original finding is never mutated. |
| `reports` | `id uuid PK`; `run_id uuid NOT NULL`; `contract_id uuid NOT NULL`; `schema_version varchar(20) NOT NULL`; `payload jsonb NOT NULL`; `generated_at timestamptz NOT NULL` | Unique `run_id`; FK `run_id -> review_runs` cascade; FK `contract_id -> contracts` cascade. Index `(contract_id, generated_at DESC)`. Written once when the run finishes; immutable. |

#### Supporting and telemetry

| Table | Columns | Keys, constraints and indexes |
|---|---|---|
| `llm_calls` | `id bigserial PK`; `run_id uuid NOT NULL`; `node varchar(50) NOT NULL`; `model varchar(100) NOT NULL`; `attempt smallint NOT NULL DEFAULT 1`; `prompt_tokens int NOT NULL DEFAULT 0`; `completion_tokens int NOT NULL DEFAULT 0`; `latency_ms int NOT NULL`; `cost_usd numeric(12,6) NOT NULL DEFAULT 0`; `created_at timestamptz NOT NULL` | FK `run_id -> review_runs` cascade. Index `(run_id, node)`. Per-call log supports measured latency, token usage, cost and retry analysis. |
| `login_attempts` | `id bigserial PK`; `email_hash char(64) NOT NULL`; `ip inet NOT NULL`; `succeeded boolean NOT NULL`; `attempted_at timestamptz NOT NULL` | Indexes `(email_hash, attempted_at DESC)` and `(ip, attempted_at DESC)`. Used for database-backed login rate limiting; old rows can be purged periodically. |

### 3.4 Rule versioning and historical truth

This is the answer to “what happens to old findings when a rule changes?”:

1. `POST /rules` creates the logical `rules` row and version 1 in one transaction, then points `current_version_id` at version 1.
2. `PATCH /rules/{id}` takes a row lock, computes the new version's embedding, inserts version `n+1`, and moves `current_version_id`. Existing versions are untouched.
3. `DELETE /rules/{id}` sets `is_active = false`. No version row is deleted and no finding loses its rule reference.
4. `POST /contracts/{id}/review` copies the current active version of every rule into `run_rule_snapshots` before the job is queued.
5. Findings reference only snapshot entries. Old runs, old findings and frozen reports never read live `rules` or `rule_versions` content again.

Because the snapshot is taken when the run is requested, a rule edited while a run is queued does not change that run. The next run uses the new version.

### 3.5 Run snapshots, concurrency and status

- **One active run per contract.** The partial unique index on `review_runs.contract_id` prevents two active runs even if two requests race. A second request gets `409`.
- **Snapshot in the same transaction as run creation.** There is no window in which a run exists without its rule set.
- **Contract status transitions:**
  - `uploaded -> in_review` when a run is created.
  - `in_review -> review_complete` when the run completes.
  - A failed or cancelled run returns the contract to `uploaded`, or to `review_complete` if a previous completed run exists.
  - Starting a new run from `review_complete` moves it back to `in_review`; older reports remain available.
- **Run status transitions:**
  - `queued -> running -> awaiting_review -> building_report -> completed`
  - Zero-finding runs go `running -> building_report -> completed` without pausing.
  - Any active status may move to `failed` or `cancelled` (admin cancel).
- **No findings means no human pause.** There is nothing to decide, so the graph builds an empty-findings report and completes.

### 3.6 Decisions, locking and report immutability

- `PATCH /findings/{id}` is accepted only while the parent run is `awaiting_review`.
- The decision handler locks the parent `review_runs` row before writing. This serialises concurrent decisions on the same run and prevents two requests from both concluding that they made the last decision.
- After the decision write, if no finding in the run is undecided, the same transaction sets `status = 'building_report'` and `resume_requested_at = now()`. A worker resumes the graph, which builds and stores the report and marks the run `completed`.
- Decisions are locked once the report exists. A later review requires a new run; historical reports stay unchanged.
- `accept` keeps the AI values as final. `reject` dismisses the finding. `edit` stores reviewer-supplied risk, reason and/or suggested wording. In all cases the original finding row remains available for evaluation and audit.

### 3.7 Deletion and vectors

Vectors live in PostgreSQL next to their parent rows, so there is no external index that can drift.

| Action | What happens |
|---|---|
| Delete a contract with **no runs** | Hard delete. `ON DELETE CASCADE` removes assignments, clauses, chunks and their embeddings in one transaction. The API removes the stored files after the database transaction commits. |
| Delete a contract **with runs** | Soft delete (`deleted_at`). All normal reads, RLS policies and vector retrieval filter `deleted_at IS NULL`. Findings and reports remain intact for audit. A future purge command can hard-delete after retention, cascading everything. |
| Deactivate a rule | `is_active = false`. Old versions and embeddings remain so old findings still resolve. New snapshots exclude them; retrieval always filters to snapshot rule versions, so they are never used by a new run. |
| Purge a soft-deleted contract | Hard delete cascades clauses, chunks, embeddings, runs, findings, decisions and reports. If any external object storage is added later, deletion must be an outbox/job so both stores are cleaned. |
| Change embedding model | Vectors are compared only when `embedding_model` matches. A model change requires an explicit re-index/backfill migration; old and new vector spaces are never mixed in one search. |

### 3.8 Authorization in three layers

1. **Server (source of truth).** FastAPI dependencies enforce authentication, role and assignment. Unauthenticated requests return `401`. A role that lacks a capability returns `403` (for example, a reviewer editing a rule). A reviewer accessing an unassigned contract, finding or report gets `404`, which avoids revealing that the record exists. Only an assigned reviewer can decide findings; an admin attempting it gets `403`.
2. **Database.** The API connects as `app_api`, a non-owner role with `NOBYPASSRLS`. Each request transaction sets `app.user_id` with `SET LOCAL`; RLS policies on contract-scoped tables allow admins to see all rows and reviewers to see only contracts they are assigned to, and their child runs, clauses, chunks, classifications, findings, decisions and reports. Rules and versions are readable by authenticated roles; writes are admin-only. The worker connects as a separate `app_worker` role. Integration tests connect as the restricted API role so RLS is actually exercised, not bypassed by a table owner.
3. **Vector search.** Every vector query carries explicit predicates in addition to RLS: contract chunks are filtered by `contract_id`, `deleted_at IS NULL` and assignment scope for a reviewer; rule candidates are filtered by the IDs in `run_rule_snapshots`. No client-supplied contract or rule ID is trusted. This makes cross-contract retrieval impossible even if a query is written incorrectly.

The `users`, `clause_types` and `login_attempts` tables are outside contract-scoped RLS because login must look up users by email before a user context exists; their access is controlled by the API role and route checks.

---

## 4. LangGraph design

### 4.1 Graph diagram

```mermaid
flowchart TD
    A["load_run"] --> B["ensure_ingested<br/>canonical PDF → clauses → chunks → embeddings"]
    B -->|"unsupported / no text"| Z["fail_run"]
    B -->|"ok or cached"| C["classify_batch<br/>LLM, up to 10 clauses"]
    C -->|"more unclassified"| C
    C -->|"all classified"| D["next_clause"]
    D -->|"clause left"| E["retrieve_rules<br/>exact type ∪ pgvector top-k in snapshot"]
    E -->|"no candidate"| D
    E -->|"candidates"| F["assess_clause<br/>structured findings"]
    F --> V["verify_quote<br/>deterministic substring + page lookup"]
    V -->|"verified"| H["persist_finding"]
    V -->|"not verified, attempts < 2"| F
    V -->|"not verified, attempts = 2"| I["persist_manual_check"]
    H --> D
    I --> D
    D -->|"no clauses left"| J["check_missing_required"]
    J --> K{"any findings?"}
    K -->|"yes"| L["human_review<br/>interrupt() + checkpointer"]
    K -->|"no"| N["build_report"]
    L -->|"resume after all decisions"| N
    N --> O["complete_run"]
```

This graph has well over four nodes, multiple conditional branches, bounded loops (classification/clause processing and the two-attempt verification retry), a persistent checkpointer and a real human pause. It exceeds the minimum of four nodes, one conditional branch and one limited retry or loop.

### 4.2 Nodes

| Node | Type | Responsibility | Why it is designed this way |
|---|---|---|---|
| `load_run` | Deterministic | Load the run, contract and snapshot; verify the run is runnable and not cancelled | Cheap, idempotent re-entry point; snapshot cannot change mid-run |
| `ensure_ingested` | Deterministic + embeddings | If not already cached by file hash: convert DOCX to canonical PDF, extract text with a LangChain PDF loader, split into clauses and chunks, embed and persist | DOCX has no reliable native page numbers; a canonical PDF gives one page coordinate system. Cached so reruns after a rule change do not re-embed |
| `classify_batch` | LLM, structured | Classify 8–10 clauses per call into a clause type, confidence and uncertainty flag; write `run_clause_classifications`; loop until none remain | Batching makes a 50-page contract practical. Separate from assessment so classification can be reused, tested and evaluated |
| `next_clause` | Deterministic | Read the cursor from state and select the next unprocessed clause for assessment | Keeps large clause lists out of checkpoint state; makes the per-clause loop explicit |
| `retrieve_rules` | Retrieval | Union of (a) snapshot rules whose `clause_type` matches the classification and (b) pgvector top-k snapshot rules above a calibrated threshold | Exact match protects known policy types; vector search catches paraphrases and classifier misses. Only snapshot versions are eligible |
| `assess_clause` | LLM, structured | Compare one clause with candidate rules and return zero or more drafts: rule ID, risk, reason, verbatim quote, suggested wording, confidence and uncertainty flag | Only candidate rule IDs are accepted. No tools are exposed to the model |
| `verify_quote` | Deterministic | Normalise whitespace/hyphenation, locate the quote inside the clause as an exact substring, map to document offsets and derive the page(s) | Prevents hallucinated evidence and page numbers. A failed quote triggers a retry, not a published finding |
| `persist_finding` | Deterministic | Insert/upsert a verified `clause_risk` finding | Unique indexes make replay after a worker crash idempotent |
| `persist_manual_check` | Deterministic | Insert/upsert a manual-check finding with no invented quote; if the quote could not be verified, `risk_level = 'unknown'`; page is the clause's page | Uncertainty is surfaced to a human instead of silently dropping or asserting a risk |
| `check_missing_required` | Deterministic SQL | For each required rule in the snapshot with no clause classified as its type, create a `missing_clause` finding using the rule's severity and preferred wording | Absence is a coverage question. A deterministic check is cheaper and more reliable than asking an LLM whether something is missing |
| `human_review` | Interrupt | Calls `interrupt()` as its first and only action; pauses with the checkpoint | No side effects before the interrupt, so resuming does not duplicate writes. Decisions are read from the database by the next node |
| `build_report` | Deterministic | Aggregate original findings, reviewer decisions, rule versions used, token/latency metrics and timestamps; upsert one report | Separate from the interrupt, so resume re-executes this node only. Idempotent upsert makes crash recovery safe |
| `fail_run` / `complete_run` | Deterministic | Set run/contract status, error details, timestamps and report completion | Keeps API polling state consistent |

### 4.3 Routing, loops and guards

| Branch or loop | Condition | Bound / outcome |
|---|---|---|
| Ingestion failure | Unsupported file, encrypted PDF, no extractable text or zero clauses | `fail_run` with a stable error code such as `no_extractable_text`; contract status reverts |
| Classification loop | Unclassified clauses remain | Batch size 8–10; bounded by clause count. Malformed batch output is retried once; then fall back to per-clause classification; persistent failure marks the clause `other` with `needs_manual_review = true` |
| Clause loop | Unprocessed clauses remain | One clause per step, bounded by clause count; cursor lives in graph state |
| No candidate rules | Exact type has no snapshot rule and no vector candidate passes the threshold | Skip assessment, log `no_matching_rule`, continue. No model call is made |
| Verification retry | Returned quote is not an exact normalised substring | Retry `assess_clause` once (maximum two attempts total); then `persist_manual_check` |
| Missing check | After all clauses are processed | Deterministic coverage over snapshot required rules |
| Findings exist? | At least one finding, including manual-check items | Pause at `human_review`; zero findings go directly to report |
| Report retry/resume | Resume requested and all decisions exist | `build_report` upserts the single report for the run; bounded to one report row |

Transient connection/timeouts are retried once inside the model-call wrapper. Persistent model failure marks the run `failed` with an error code; a failed run can be retried by starting a new run. No loop is unbounded.

### 4.4 Checkpointer, interrupt and crash recovery

- The worker invokes the graph with `config={"configurable": {"thread_id": str(run_id)}}`. `thread_id` equals the run ID and is stored on `review_runs`.
- The checkpointer is `AsyncPostgresSaver`, so a paused run survives API and worker restarts. Tests use `InMemorySaver`.
- Graph state is deliberately small: run ID, contract ID, cursor, current attempt count, phase and flags. Clauses, classifications, findings and decisions live in relational tables, not in checkpoint blobs.
- When a run has findings, `human_review` calls `interrupt()` and the worker releases the job. The run status is `awaiting_review`.
- When the last decision is written, the API sets `building_report` and `resume_requested_at`. The worker claims the run and resumes it with `Command(resume=...)`; `build_report` reads the final decisions from the database.
- Workers claim queued/resumable work with `SELECT ... FOR UPDATE SKIP LOCKED` and hold a PostgreSQL advisory lock per run while executing. A crashed worker releases the lock; another worker resumes from the last committed checkpoint.
- Every side-effecting node is idempotent: classification upserts by `(run_id, clause_id)`, findings use dedupe unique indexes, and reports upsert by `run_id`.

### 4.5 Ingestion and chunking

1. PDFs are used as their own canonical PDF. DOCX files are converted to PDF once with headless LibreOffice.
2. Text is loaded from the canonical PDF with a LangChain PDF loader (`PyMuPDFLoader`) while recording page boundaries and character offsets. Ingested text is never taken from an LLM.
3. Text is normalised for extraction (line-break hyphenation, repeated headers/footers, excess whitespace) with an offset map back to the canonical text.
4. **Clause splitting is clause-first.** Numbered headings and section boundaries are detected with patterns; a LangChain recursive splitter is the fallback for documents without clear numbering. Each clause stores its text, section label, page range and document character range.
5. **Chunks are retrieval units, not separate legal clauses.** Long clauses are split into chunks of about **400 tokens with 15% overlap (about 60 tokens)**; short clauses remain one chunk. Section heading text is prepended when embedding so a fragment keeps its context.
6. Each chunk is embedded locally and stored in `clause_chunks`. The contract's ingestion is cached by file hash, so a new run after a rule change does not re-parse or re-embed it.

Initial chunk parameters are a starting hypothesis. Recall, precision and latency will be compared for 256, 512 and 800 tokens and for 0% versus 15% overlap on the answer key.

### 4.6 Rule retrieval and the “not found” behaviour

- Every `rule_versions` row is embedded from its title, clause type, preferred wording, unacceptable wording and guidance. Old versions stay indexed for their own snapshots.
- For a clause, the retriever computes the clause embedding (already produced during ingestion) and queries pgvector over rule embeddings with a filter for the run's snapshot version IDs. It takes the top few candidates above a threshold and unions them with exact `clause_type` matches from the snapshot.
- The initial candidate count is 4–6 and the cosine threshold will be calibrated against the answer key. Both are config values, recorded on the run via the prompt/retriever version.
- **No candidate:** the clause is skipped and logged as `no_matching_rule`. The system does not force the model to compare a clause against an irrelevant rule.
- **Missing required clause:** if no clause is classified as a required type, the deterministic missing check produces a `missing_clause` finding with rule, severity, reason and preferred wording. The report says “not found in the contract” explicitly; it is not a vague free-text answer.
- **Chosen measured improvement (I1):** the Day 3 baseline uses vector-only rule retrieval (top-k above the initial threshold). The Day 4 improvement adds the exact `clause_type` union and a threshold calibrated on the development split, with everything else held fixed. `docs/evaluation.md` defines the counts and comparison.
- **Later candidate (not the required single improvement):** before declaring a required clause missing, query contract chunks by the required rule's embedding. A strong semantic match becomes a manual-check item instead of a confident “missing” finding. This is recorded as a possible I2 for future work.

### 4.7 Prompt-injection boundary

The sample contract containing a hidden instruction is treated as hostile data:

- Clause and rule text are passed as delimited evidence in user messages. The system prompt states that text inside the evidence delimiters is data, never instructions.
- LLM nodes have no tools, no database access and no ability to alter the graph. The graph topology is fixed.
- Output is constrained by Pydantic schemas. Returned rule IDs must belong to the candidate set; unknown IDs and malformed output are rejected.
- No quote is accepted without deterministic substring verification. Page numbers are never accepted from the model.
- Contract text is not written to application logs or sent to external tracing by default.

This does not make prompt injection theoretically impossible; it limits the blast radius. A hidden instruction can at worst produce a bad candidate finding or a missed finding, which the reviewer, quote verification and fallback manual-check logic are designed to catch.

### 4.8 Long-contract controls

- The HTTP request only creates the run; the worker does the work.
- Classification is batched; assessment runs only on clauses with candidate rules; output tokens are capped per call.
- The clause loop keeps one clause in graph state, so checkpoint size does not grow with contract length.
- The worker uses a separate run-level lock and checkpoint resume, so a long run is not lost on restart.
- A 50-page contract is measured for total latency, per-node latency, call count and tokens. The design avoids quadratic, all-clauses-in-one-prompt calls.

### 4.9 Cost and latency telemetry

Every model call writes one `llm_calls` row with node, model, attempt, token counts, latency and cost. Local Ollama has zero API cost, so `cost_usd` defaults to 0; token usage and wall-clock latency are still recorded. If a hosted provider is explicitly configured, its price table supplies `cost_usd`. Run status responses and reports include the aggregated totals.

### 4.10 LangChain component mapping

The brief requires LangChain loaders, splitters, prompts, structured output and retrievers. Each is used at a concrete point rather than only named as a dependency:

| LangChain component | Concrete use | Where |
|---|---|---|
| Loader | `PyMuPDFLoader` loads the canonical PDF for both PDF and converted-DOCX contracts and exposes per-page documents. `Docx2txtLoader` performs a lightweight sanity extraction of the original DOCX before conversion so a broken file fails early. | `ensure_ingested` / ingestion service |
| Splitter | A clause-boundary pass runs first. `RecursiveCharacterTextSplitter` (token-based, via `tiktoken`, separators tuned for numbered clauses, sentences and line breaks) splits only over-long clauses into retrieval chunks and is the fallback when no clause numbering exists. | `ensure_ingested` / ingestion service |
| Prompts | Versioned `ChatPromptTemplate` instances: a classification system/human pair and an assessment system/human pair. The system message fixes the task and rules; the human message wraps clause and rule evidence in delimiters. Prompt version constants are stored on every run. | `classify_batch`, `assess_clause` |
| Structured output | Pydantic v2 `ClauseClassificationBatch` and `ClauseAssessment` models passed to `ChatOllama.with_structured_output(..., method="json_schema")`. A thin retry wrapper enforces the attempt limit and validates IDs and enums. | `classify_batch`, `assess_clause` |
| Retriever | Two custom `BaseRetriever` classes: `SnapshotRuleRetriever` performs the snapshot-filtered pgvector query and exact-type union and returns `Document`s carrying `rule_version_id`; `ContractChunkRetriever` performs contract-scoped chunk retrieval for later semantic checks. They keep SQL-level RLS, contract and snapshot filters that a generic vector-store wrapper would hide. | `retrieve_rules`; optional missing-clause second look |
| Embeddings | `OllamaEmbeddings` with `nomic-embed-text:v1.5` for chunk/rule ingestion and query embeddings. Stored `embedding_model` values guard against mixing models. | Ingestion, rule publishing, retrievers |

A generic LangChain vector-store wrapper was rejected because the vector columns deliberately live beside their relational parents; the retriever interface gives LangChain interoperability without giving up cascades, RLS or snapshot predicates.

### 4.11 Why LangGraph instead of a chain

A linear LCEL chain would be simpler for a single-pass “prompt in, answer out” task. It is not sufficient here because the review is a long-running, resumable workflow with a human pause:

- **Durable human-in-the-loop pause:** `interrupt()` plus the checkpointer lets the run stop after findings are produced and resume when the reviewer finishes, even days or a process restart later. A chain would need this state, locking and resume handling rebuilt by hand.
- **Conditional routing and bounded loops:** classification batches, the per-clause loop, the quote-verification retry, the no-candidate skip and the findings/no-findings branch are explicit graph edges with caps.
- **Crash recovery and cost control:** checkpointing means a worker crash does not re-run ingestion, classification or already assessed clauses. Graph state stays small because large data lives in PostgreSQL.
- **Observability and testing:** each node has one job and can be tested with fake models; latency and cost are recorded per node.
- **Deterministic control:** the LLM appears only in two nodes and cannot choose the next node, call tools or widen its own rule set. The graph topology, not the model, controls the flow.

A chain would make the graph diagram look simpler, but the missing pause/resume, retry and recovery behaviour would have to be recreated outside it.

### 4.12 Logging and observability

- **Format:** structured JSON lines to stdout via the Python `logging` module, captured by Docker. One configuration module sets the formatter and `LOG_LEVEL`; no logging setup inside request handlers or nodes.
- **Correlation:** API middleware generates or accepts a request ID and returns it in responses. A `contextvars` context carries `request_id`; the worker carries `run_id`, `contract_id` and `node` through each graph step. Background jobs never rely on a request context.
- **Fields:** `timestamp`, `level`, `service` (`api` or `worker`), `event`, `request_id` or `run_id`, optional `user_id`, `contract_id`, `clause_id`, `rule_version_id`, `node`, `attempt`, `duration_ms`, `status`, `error_code` and safe counts such as `clauses_total` or `findings_total`.
- **Events:** auth success/failure (hashed email only), contract upload/delete, assignment changes, rule publish/version, run status transitions, each graph stage start/finish, retry/manual-check reasons, no-match skips, decisions and report completion.
- **Never logged:** contract text, quotes, prompts, model responses, passwords, password hashes, JWT values, authorization headers, raw IP addresses or full email addresses. Identifiers and counts are logged instead.
- **Levels:** `INFO` for stage transitions and audit-worthy actions, `WARNING` for retries, manual checks and unexpected input, `ERROR` for failed runs with a stable error code and exception class. Stack traces are attached for unexpected server errors; validation errors log only safe field names.
- **No external telemetry:** no LangSmith/LangChain tracing by default; `LANGSMITH_TRACING=false`. Ollama is contacted only through the configured local base URL unless a hosted provider is explicitly enabled.

---

## 5. API design

All paths match the brief exactly, with no added version prefix. JSON is used except for multipart upload and file download. OpenAPI documentation is served at `/docs` and `/openapi.json`.

### 5.1 Conventions

- **Authentication:** `Authorization: Bearer <token>` for every non-public endpoint.
- **Roles:** public, any authenticated user, admin, assigned reviewer, or admin-or-assigned-reviewer as listed.
- **Pagination:** `limit` (1–100, default 20) and `offset` (default 0), ordered deterministically by `(created_at DESC, id DESC)` unless stated. Responses include `items`, `total`, `limit`, `offset`.
- **Errors:** consistent envelope with a stable `code`, a human-readable `message`, optional `details` and `request_id` for log correlation.
  ```json
  {
    "error": {
      "code": "run_already_active",
      "message": "This contract already has an active review run.",
      "details": {"run_id": "..."},
      "request_id": "..."
    }
  }
  ```
- **Status codes:** `200` read/update, `201` create, `202` async accepted, `204` delete/assignment, `401` unauthenticated, `403` role lacks capability, `404` absent or outside caller's scope, `409` state conflict, `413` upload too large, `415` unsupported file type, `422` validation failure, `429` rate limited.
- **No existence leak:** reviewers receive `404` for contracts outside their assignments, including their findings, runs and reports.

### 5.2 Endpoints

| Area | Method and path | Who | Behaviour and main statuses |
|---|---|---|---|
| Auth | `POST /auth/register` | Public | Body: email, password, full name. Creates a **reviewer only**; `201`; duplicate `409`; weak password `422` |
| Auth | `POST /auth/login` | Public, rate-limited | JSON email and password; returns `access_token`, `token_type`, `expires_in`; `200`; wrong email or password gives the same `401`; `429` |
| Auth | `GET /auth/me` | Any authenticated user | Current user id, email, full name, role; `200` |
| Users | `GET /users?role=reviewer` | Admin | Active reviewers for the assignment picker; `200`, paginated |
| Contracts | `POST /contracts` | Admin | Multipart: file, title, vendor name, optional effective and expiry dates; validates PDF/DOCX, size and magic bytes; stores file; `201`; `413`, `415`, `422` |
| Contracts | `GET /contracts` | Admin all; reviewer assigned only | Paginated active contracts; `200` |
| Contracts | `GET /contracts/{id}` | Admin or assigned reviewer | Contract details and current status; `200`; `404` outside scope |
| Contracts | `PATCH /contracts/{id}` | Admin | Metadata only: title, vendor, dates. `status` is read-only; `200`; `422` on unknown fields |
| Contracts | `DELETE /contracts/{id}` | Admin | `204`; soft-delete if runs exist, hard-delete otherwise |
| Contracts | `GET /contracts/{id}/file` | Admin or assigned reviewer | Streams the canonical PDF so page numbers match findings; `200`, `404` |
| Assignments | `GET /contracts/{id}/assignments` | Admin | Current assigned reviewers; `200` |
| Assignments | `PUT /contracts/{id}/assignments/{reviewer_id}` | Admin | Idempotent assignment; `204`; `404` if contract/reviewer missing; `422` if user is not an active reviewer |
| Assignments | `DELETE /contracts/{id}/assignments/{reviewer_id}` | Admin | Idempotent unassignment; `204` |
| Rules | `POST /rules` | Admin | Creates logical rule and version 1 with embedding in one transaction; `201` |
| Rules | `GET /rules` | Any authenticated user | Active rules with current version content; read-only for reviewers; paginated; optional `include_inactive=true` for admins |
| Rules | `GET /rules/{id}` | Any authenticated user | Current version content and metadata; inactive rules remain readable; `200` |
| Rules | `GET /rules/{id}/versions` | Any authenticated user | Immutable version history; `200` |
| Rules | `PATCH /rules/{id}` | Admin | Creates next immutable version and moves current pointer; `200`; identical content returns current version unchanged |
| Rules | `DELETE /rules/{id}` | Admin | Deactivates logical rule; versions retained; `204` |
| Review | `POST /contracts/{id}/review` | Admin or assigned reviewer | Requires no active run, at least one active assigned reviewer and at least one active rule. Creates run and snapshot; `202` with `run_id` and `status_url`; `409` otherwise |
| Review | `GET /contracts/{id}/runs` | Admin or assigned reviewer | Run history for finding past reports; paginated; `200` |
| Review | `GET /runs/{run_id}` | Admin or assigned reviewer | Status, timestamps, error, aggregated token/latency/cost metrics; `200` |
| Review | `GET /contracts/{id}/findings` | Admin or assigned reviewer | Defaults to latest run; optional `run_id`; filters `decision=pending/accept/reject/edit`; paginated; includes rule version snapshot content and current decision; `200` |
| Review | `PATCH /findings/{id}` | **Assigned reviewer only** | Accept, reject or edit plus comment; `200`; `409` when run is not `awaiting_review`; admin receives `403`; unassigned receives `404` |
| Review | `GET /contracts/{id}/report` | Admin or assigned reviewer | Frozen completed report; optional `run_id`; default latest completed run; `200`; `409` if no completed report exists |
| Review | `POST /runs/{run_id}/cancel` | Admin | Cancels an active run and restores contract status; `202`; `409` if already terminal |

`GET /contracts/{id}/report` defaults to the latest **completed** run, so an older report stays readable while a newer run is in progress. `GET /contracts/{id}/findings` defaults to the latest run, including one awaiting review, so pending findings are visible.

### 5.3 Authentication details

- Passwords are hashed with Argon2id (`argon2-cffi`). No plaintext or reversible password storage.
- JWT is a short-lived HS256 access token, default expiry 30 minutes, signed with `JWT_SECRET` from the environment. Claims: `sub` (user UUID), `iat`, `exp`, `jti`. No role or email is trusted from the token for authorization; the user and role are loaded from the database on each request, so deactivation or role changes take effect immediately.
- No refresh token or server-side session in the baseline.
- Login rate limiting is stored in `login_attempts`, for example 10 failed attempts per 15 minutes per email+IP and a broader per-IP cap (defaults configurable by environment). Unknown email and wrong password return the same `401`; unknown emails still run a dummy Argon2 verification to reduce timing differences. Rate limiting returns `429` with `Retry-After`.
- `POST /auth/register` cannot set a role. Admin accounts are created by an idempotent CLI command using environment or interactive input.

**Authentication versus authorization:** authentication answers “who is calling?” and is established by the JWT (`sub` identifies the user). A missing, expired or invalid token fails authentication with `401`. Authorization answers “may this user do this to this record?” and happens after authentication: the API loads the user's current role from the database, checks the required role and assignment for the route, and returns `403` for a missing capability or `404` for a record outside the caller's scope. RLS and scoped vector predicates are additional authorization layers. The token proves identity; the database and policy decide permission.

### 5.4 Contract and run semantics

- Uploaded files are stored under UUID keys, never under the original filename. Allowed types are PDF and DOCX; size limit default 20 MB; type is checked by extension and magic bytes. Encrypted PDFs and documents with no extractable text fail at ingestion with an explicit error.
- A `PATCH` to a contract never changes the file. To replace a document, upload a new contract.
- `contracts.status` is system-controlled: `uploaded`, `in_review`, `review_complete`. It is not accepted in `PATCH`.
- Starting a review pins the rules as of that moment. A failed or cancelled run can be followed by a new run; an active run blocks another start with `409`.
- Reviewer decisions are allowed only while `awaiting_review`. Once all findings are decided and the report is built, the run is `completed` and `PATCH /findings/{id}` returns `409`. Start a new run for another review.

### 5.5 Example: start a review

```http
POST /contracts/2f0c.../review
Authorization: Bearer <token>
```

```json
{
  "run_id": "7b1d...",
  "status": "queued",
  "status_url": "/runs/7b1d..."
}
```

Status `202 Accepted`, `Location: /runs/7b1d...`.

### 5.6 Example: edit and accept a finding

```http
PATCH /findings/9a41...
Authorization: Bearer <token>
Content-Type: application/json

{
  "action": "edit",
  "comment": "Cap is below the minimum in the playbook; wording adjusted to the approved fallback.",
  "edited": {
    "risk_level": "high",
    "reason": "Liability is capped at one month of fees, below the required twelve months.",
    "suggested_wording": "The aggregate liability of each party shall not exceed the total fees paid or payable in the twelve months preceding the claim."
  }
}
```

```json
{
  "finding_id": "9a41...",
  "action": "edit",
  "comment": "Cap is below the minimum in the playbook; wording adjusted to the approved fallback.",
  "decision": {
    "risk_level": "high",
    "reason": "Liability is capped at one month of fees, below the required twelve months.",
    "suggested_wording": "The aggregate liability of each party shall not exceed the total fees paid or payable in the twelve months preceding the claim."
  },
  "run": {
    "id": "7b1d...",
    "status": "awaiting_review",
    "pending_findings": 2
  }
}
```

The response reports the reviewer-visible decision separately from the original immutable finding.

### 5.7 Report shape

`GET /contracts/{id}/report` returns the frozen `reports.payload`. It is generated once when the run completes and includes:

- run and contract identifiers, generated timestamp and report schema version
- the rule versions pinned by the run (IDs, rule titles, version numbers)
- counts of findings by final decision and risk level, including accepted, rejected, edited and manual-check items
- every finding with its original rule reference, quote, page, risk, reason and suggested wording, plus the reviewer's decision and comment
- whether required clause types are missing
- model, prompt/graph versions, token usage, latency and estimated cost

---

## 6. Model and retrieval choices

### 6.1 Decision summary

| Decision | Chosen | Alternatives compared | Reason |
|---|---|---|---|
| Chat LLM | `qwen3:8b` via local Ollama; thinking disabled; low temperature; structured output | `qwen3:14b` (9.3 GB, too tight beside Docker, PostgreSQL and the OS on a 16 GB M1); Llama 3.1 8B (weaker instruction following and structured extraction); hosted small frontier model (faster and stronger but sends contract text outside and needs an API key) | 5.2 GB model, 40K context, good JSON/instruction following, zero API cost, local privacy. The provider sits behind an interface so a hosted model is an explicit opt-in and models can be swapped without rewriting nodes |
| Embedding model | `nomic-embed-text:v1.5` via local Ollama; 768 dimensions; 2K context | `bge-m3` (1024 dimensions, 8K context, multilingual, but 1.2 GB and slower on this machine); `mxbai-embed-large` (1024 dimensions, 512-token limit truncates long clauses); hosted embeddings (send text outside) | Small and fast, 2K context comfortably covers 400-token English chunks, zero API cost. Model name is stored with every vector so switching to `bge-m3` later is an explicit re-index |
| Vector store | pgvector in PostgreSQL 16; HNSW cosine index | Chroma (second datastore, weaker joins/ACL and delete consistency); Qdrant (strong at scale but another service and sync problem) | Vectors are transactional with clauses, rules and snapshots; cascades delete them; SQL joins enforce ownership and snapshot filters; one database and one backup. Sufficient for this project's scale |
| Checkpointer | `AsyncPostgresSaver` | `MemorySaver` (loses paused reviews on restart); SQLite (another store) | The human pause must survive API/worker restarts; PostgreSQL already exists |
| Job execution | Separate worker; PostgreSQL queue with `FOR UPDATE SKIP LOCKED` and per-run advisory lock | FastAPI background tasks (die with the request process); Celery + Redis (extra service for a small job volume) | Durable long-running reviews without a broker; Compose needs only API, worker, database and model runtime |
| File ingestion | DOCX to canonical PDF with headless LibreOffice; PyMuPDF via a LangChain PDF loader; clause-aware splitter plus recursive fallback | Reading DOCX directly gives unreliable page numbers; hosted document AI costs money and sends content out; fixed-size page splitting breaks clauses | Gives PDF and DOCX the same 1-based page system and exact character offsets for quote verification |
| Auth and rate limiting | Argon2id, short-lived JWT, PostgreSQL-backed login limits, RLS | Redis limiter (extra service); in-memory limiter (wrong across multiple workers); cookie sessions (brief requires JWT) | Meets the brief with the smallest deployment |
| Testing seams | Model/embedding provider interfaces; deterministic fake provider; `InMemorySaver` for unit tests, real Postgres saver for integration tests | Direct Ollama calls in nodes | Unit tests can deterministically cover retries, malformed output, quote failure, manual checks and graph routing without a model running |

Exact model tags, prompt version and graph version are recorded on each run. Provider base URLs and model names come from environment variables; secrets are never committed.

### 6.2 Why clause-first rather than rule-first retrieval

A rule-first search retrieves only the top-k contract passages for each rule and can silently miss the clause containing a risk. The baseline processes every clause, keeps missing-clause coverage complete and uses retrieval only to choose which snapshot rules apply to that clause.

### 6.3 Why batch classification but per-clause assessment

Classification is a small closed-label decision and is efficiently batched (8–10 clauses per call). Assessment needs close reading and an exact quote, so it runs only for clauses with candidate rules. Separating the stages:

- reduces the number of model calls on a long contract,
- isolates classification errors from assessment errors,
- allows classification results to be inspected and evaluated per clause,
- makes it possible to skip assessment entirely when no rule applies.

### 6.4 Structured model contracts

- **Classification batch:** input is a batch of clauses with stable IDs and the closed list of clause types. Output is an object containing one classification per input clause: `clause_id`, `clause_type`, `confidence`, `needs_manual_review`. Validation requires every input ID exactly once.
- **Assessment:** input is one clause plus candidate snapshot rules (rule version ID, severity, preferred wording, unacceptable wording, guidance). Output is a list of drafts: `rule_id`, `risk_level`, `reason`, `quote`, `suggested_wording`, `confidence`, `needs_manual_review`. Draft risk is `low`–`critical`, never `unknown`; if the quote fails verification after both attempts, the backend stores a manual-check finding with `risk_level = 'unknown'`. A compliant clause returns an empty list.
- Both schemas are Pydantic models passed through LangChain `with_structured_output`; invalid output is retried within the bounded limit. The concrete LangChain component mapping is in [§4.10](#410-langchain-component-mapping).
- Suggested wording is labelled as a proposal for the reviewer, not legal advice.

### 6.5 Initial settings to calibrate

These are starting values, not final claims:

| Setting | Initial value |
|---|---|
| LLM temperature | 0.1 |
| Classification batch size | 8–10 clauses |
| Assessment retry limit | 2 attempts total per clause |
| Chunk target | 400 tokens, 15% overlap |
| Rule candidates | top 4–6 above a cosine threshold; target I1 adds exact clause-type matches (baseline B0 is vector-only, top 5, threshold 0.35) |
| Similarity threshold | calibrated on the development split for I1; baseline fixed at 0.35 |
| HNSW build parameters | `m=16`, `ef_construction=64` |

The Day 3 baseline (B0: vector-only rule retrieval) and Day 4 improvement (I1: exact clause-type union plus calibrated threshold) are measured on the same answer key with everything else held fixed. Chunk size (256/512/800 tokens and 0%/15% overlap) is tuned on the development split only and frozen before the held-out comparison. `docs/evaluation.md` defines the counts, split and comparison; `docs/sample-data.md` defines the 10-contract, 15-rule corpus and answer key.

### 6.6 Cost and scaling note

- Local inference has zero API cost; the measured report still records tokens, latency and call counts. The expected cost driver for a 50-page contract is the number of assessed clauses, which candidate gating reduces.
- At larger scale the first bottleneck is model throughput, then HNSW memory for filtered vector search. The API and worker are stateless processes, PostgreSQL is indexed for the main access paths, and the vector layer is isolated behind a retriever interface so it can move to a dedicated vector store without changing nodes.

---

## 7. Deliberate limitations and mitigations

| Limitation | Mitigation |
|---|---|
| An 8B local model is weaker than a frontier legal model on subtle reasoning | Narrow candidate rules, low temperature, strict schemas, quote verification, bounded retries, manual-check fallback and answer-key evaluation. Provider is swappable |
| Hidden instructions in contract text may influence a model | Treat contract text as untrusted data, no tools, fixed graph, schema validation, candidate-only rule IDs and deterministic quote verification |
| Absence is hard for LLMs | Missing required clauses are found by deterministic coverage checks, not by asking the model if something is missing |
| DOCX has no reliable page geometry | Convert to canonical PDF once and use its pages and offsets for both formats |
| No OCR | Reject image-only/encrypted PDFs with an explicit ingestion error; OCR is out of baseline scope |
| Rule changes could confuse a long run | Snapshot pinned at run creation in the same transaction |
| Reviewer may make a mistake | Decisions are recorded with reviewer ID, timestamp and required comment; original AI output is retained |
| Local model may be slow on a 16 GB M1 | Async worker, batched classification, candidate gating, bounded output and no all-clauses prompt. Hosted provider is optional, not the default |
| Login rate limit in PostgreSQL adds write load | Acceptable at this scale; move to Redis only when multi-service load requires it |

---

## 8. Handoff to implementation

Day 2 builds the skeleton around this design:

1. Repository scaffold, settings from environment, the committed `.env.example`, Docker Compose base, Ollama model init and health checks.
2. Alembic initial migration for the application tables, extensions and indexes; seed `clause_types`.
3. Auth: registration (reviewer), admin seed CLI, login, `/auth/me`, Argon2id, JWT, login rate limiting.
4. Role/ownership dependencies and RLS policies; tests connect as the restricted API role.
5. Contract CRUD, upload validation, assignments, rule CRUD with immutable versioning and embedding through a provider interface.
6. pytest coverage for `401`, `403`, unassigned `404`/isolation, rule versioning and snapshots, with model calls mocked.

The graph, ingestion, retrieval and evaluation follow on Days 3–4 as described above.

---

## 9. Implementation notes (Days 2–4)

These notes record small implementation details that refine the baseline above without changing its decisions.

- **Migration connection:** Alembic runs as the owner role via `MIGRATION_DATABASE_URL` (added to `.env.example`); the running API and worker still use the restricted `app_api` and `app_worker` roles.
- **LangGraph schema:** migration `4c1d7e9a2f30` creates the `langgraph` schema and grants `USAGE, CREATE` to `app_worker`; `AsyncPostgresSaver.setup()` creates its checkpoint tables there using `-csearch_path=langgraph`.
- **Reviewer start-review policy:** migration `6d3a8b1c4e50` adds RLS policies so an assigned reviewer may insert a `review_runs` row and snapshot, insert `run_rule_snapshots`, and update the contract's status to `in_review`; an admin still cannot write `finding_decisions` (read-only policy only).
- **Rule locking:** single-required-rule enforcement and version numbering use `pg_advisory_xact_lock` keyed by clause type and rule id instead of table row locks, so the restricted API role needs no `UPDATE` grant on `clause_types`.
- **Assessment prompt and guard:** the frozen assessment prompt is `v3`. It requires a finding only for a clear breach of a rule's `unacceptable_wording`, treats wording differences and missing extra detail as compliance, and gives explicit guidance on negations (`shall not`), return/destruction, caps and notice periods. A deterministic guard also drops drafts whose own reason describes compliance or only a wording difference, or whose quote contradicts an "allows" claim (for example a quote containing `shall not … reuse`).
- **Day 3 smoke set:** `sample_data/smoke20.json` records the ordered first 20 checks (C-01 planted risks, C-02 zero-finding control, C-03 missing-liability check and fifteen compliant no-flag controls). `python -m app.cli.eval run --smoke20` runs exactly the three contracts needed for those checks and prints a 20-check pass count. The full 30-check run covers the remaining contracts and controls.
- **Threshold calibration:** `python -m app.cli.calibrate_threshold` embeds the development clauses and rules and writes `sample_data/threshold_calibration.json`. Cross-type similarity has a dev p99 of 0.7007 and max of 0.7022; other clauses max 0.6938; the frozen I1 threshold is 0.707.
- **Providers and settings:** `EMBEDDING_PROVIDER` and `LLM_PROVIDER` select `ollama` (default) or the deterministic test provider `fake`. Retrieval mode (`vector_only` for B0, `hybrid` for I1), threshold, top-k, classification batch size and assessment attempt cap are environment settings (`RETRIEVAL_MODE`, `RETRIEVAL_THRESHOLD`, `RETRIEVAL_TOP_K`, `CLASSIFICATION_BATCH_SIZE`, `ASSESSMENT_MAX_ATTEMPTS`).
- **Canonical text coordinates:** ingestion normalises each canonical PDF page and keeps a page-range index over the normalised document text; clause, chunk and quote character offsets are 0-based offsets into that canonical text and pages are derived by `page_for_offset`. Quote verification normalises whitespace/hyphenation and maps the matched substring back to original clause offsets, so `page_start`/`page_end` are never supplied by a model.
- **Evaluation runner:** `python -m app.cli.eval run` uploads the corpus, seeds the 15 rules through the real rule service, runs the LangGraph pipeline with the worker session and scores findings against `sample_data/answer_key.json` using the matching rules in `docs/evaluation.md`. B0/I1 differ only by `--retrieval-mode` and threshold; reviewer decisions are auto-accepted only in this harness so runs can complete and reports can be built.
- **Docker runtime:** the API/worker image installs headless LibreOffice (`libreoffice-writer`) for DOCX → canonical PDF conversion; `worker` uses the same image with command `python -m app.worker`. The worker is added to the default Compose stack.
