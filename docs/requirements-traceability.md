# Requirements Traceability Matrix

- **Status:** living audit of the brief against the repository
- **Last audited:** 2026-12-29 on branch `feat/day2-backend-foundation`
- **Scope of this matrix:** every requirement in the Project D brief, including design, delivery and process requirements

**Status legend**

- **Design covered** — satisfied by the design documentation in this repository
- **Implemented** — built and covered by automated tests
- **Planned** — design exists; implementation/delivery is scheduled on a later day
- **Open — process** — not yet satisfied and needs a repository or workflow action
- **Out of baseline** — explicitly deferred stretch goal

The brief as a whole is not complete until every **Planned** item has been built and every **Open — process** item has been closed. Design coverage alone is not delivery.

## 1. Problem, users and access

| Requirement | Where covered | Status |
|---|---|---|
| Assistant checks vendor contracts against company rules and flags risks for a reviewer to accept or reject | [architecture §1](architecture.md#1-problem-statement) | Design covered |
| The tool advises; a person decides; no automatic approval | [architecture §1](architecture.md#1-problem-statement), [§3.6](architecture.md#36-decisions-locking-and-report-immutability) | Design covered |
| Legal admin can manage playbook rules, upload contracts and assign reviewers | [architecture §1.3](architecture.md#13-roles-and-permissions), [§5.2](architecture.md#52-endpoints) | Implemented (Day 2 API + tests) |
| Reviewer can review assigned contracts and accept, reject or edit findings | [architecture §1.3](architecture.md#13-roles-and-permissions), [§3.6](architecture.md#36-decisions-locking-and-report-immutability) | Implemented (Day 2 API + tests) |
| Reviewer cannot edit the playbook or see unassigned contracts | [architecture §1.3](architecture.md#13-roles-and-permissions), [§3.8](architecture.md#38-authorization-in-three-layers), [§5.1](architecture.md#51-conventions) | Implemented (Day 2 tests) |

## 2. What to build

| Requirement | Where covered | Status |
|---|---|---|
| Register, log in, current user | [architecture §5.2](architecture.md#52-endpoints), [§5.3](architecture.md#53-authentication-details) | Implemented (Day 2) |
| Contract CRUD with PDF/DOCX upload, vendor, dates and status | [architecture §3.3](architecture.md#33-tables-keys-and-indexes), [§5.2](architecture.md#52-endpoints), [§5.4](architecture.md#54-contract-and-run-semantics) | Implemented (Day 2) |
| Playbook rule CRUD: clause type, preferred wording, unacceptable wording, severity | [architecture §3.3](architecture.md#33-tables-keys-and-indexes), [§3.4](architecture.md#34-rule-versioning-and-historical-truth), [§5.2](architecture.md#52-endpoints) | Implemented (Day 2) |
| Review run produces findings with clause, page, rule, risk level, reason and suggested wording | [architecture §3.3](architecture.md#33-tables-keys-and-indexes), [§4.2](architecture.md#42-nodes), [§4.6](architecture.md#46-rule-retrieval-and-the-not-found-behaviour) | Implemented (Days 3–4) |
| Risk level is always present; uncertainty is explicit | [architecture §3.1](architecture.md#31-conventions), [§3.3](architecture.md#33-tables-keys-and-indexes); `unknown` + `needs_manual_review` | Design covered |
| Accept, reject or edit each finding, with a comment | [architecture §3.6](architecture.md#36-decisions-locking-and-report-immutability), [§5.2](architecture.md#52-endpoints), [§5.6](architecture.md#56-example-edit-and-accept-a-finding) | Implemented (Days 2–4) |
| Summary report once all findings are decided | [architecture §3.6](architecture.md#36-decisions-locking-and-report-immutability), [§5.2](architecture.md#52-endpoints), [§5.7](architecture.md#57-report-shape) | Implemented (Days 2–4) |

## 3. Minimum endpoints

All paths match the brief exactly. Every endpoint below is defined in [architecture §5.2](architecture.md#52-endpoints) with role, behaviour and status codes.

| Area | Endpoints from the brief | Status |
|---|---|---|
| Auth | `POST /auth/register`, `POST /auth/login`, `GET /auth/me` | Implemented (Day 2) |
| Contracts | `POST /contracts`, `GET /contracts`, `GET /contracts/{id}`, `PATCH /contracts/{id}`, `DELETE /contracts/{id}` | Implemented (Day 2) |
| Playbook | `POST /rules`, `GET /rules`, `GET /rules/{id}`, `PATCH /rules/{id}`, `DELETE /rules/{id}` | Implemented (Day 2) |
| Review | `POST /contracts/{id}/review`, `GET /contracts/{id}/findings`, `PATCH /findings/{id}`, `GET /contracts/{id}/report` | Implemented (Days 2–4) |

Additional supporting endpoints are listed in the same section: assignments, run history/status, canonical file download, rule versions, reviewer list and admin cancel.

## 4. Graph flow

| Step from the brief | Graph realisation | Where covered | Status |
|---|---|---|---|
| Extract text and split by clause, keeping page numbers | `ensure_ingested` with canonical PDF, clause-aware splitting and page/character offsets | [architecture §4.1](architecture.md#41-graph-diagram), [§4.5](architecture.md#45-ingestion-and-chunking) | Implemented (Day 3) |
| Classify each clause into a type | `classify_batch` | [architecture §4.2](architecture.md#42-nodes), [§6.4](architecture.md#64-structured-model-contracts) | Implemented (Day 3) |
| Retrieve the matching playbook rule | `retrieve_rules` with snapshot-filtered exact-type union and pgvector top-k | [architecture §4.6](architecture.md#46-rule-retrieval-and-the-not-found-behaviour) | Implemented (Day 3) |
| Compare and rate risk; if unsure, mark for manual check | `assess_clause`; `needs_manual_review`; unverifiable risk becomes `unknown` | [architecture §4.2](architecture.md#42-nodes), [§3.3](architecture.md#33-tables-keys-and-indexes) | Implemented (Day 4) |
| Check the quoted text really exists | `verify_quote` exact normalised substring and deterministic page lookup | [architecture §4.2](architecture.md#42-nodes), [§4.3](architecture.md#43-routing-loops-and-guards) | Implemented (Days 3–4) |
| Loop over all clauses, then check which required clause types are missing | `next_clause` cursor loop, `check_missing_required` deterministic SQL | [architecture §4.1](architecture.md#41-graph-diagram), [§4.3](architecture.md#43-routing-loops-and-guards) | Implemented (Day 4) |
| Pause for the reviewer, then build the report from decisions | `human_review` with `interrupt()`, Postgres checkpointer, `build_report` | [architecture §4.1](architecture.md#41-graph-diagram), [§4.4](architecture.md#44-checkpointer-interrupt-and-crash-recovery) | Implemented (Day 4) |

## 5. Data model and database requirements

| Requirement | Where covered | Status |
|---|---|---|
| Store users, contracts, assignments, clauses, rules, review runs, findings and decisions | [architecture §3.2 ER](architecture.md#32-er-diagram), [§3.3 tables](architecture.md#33-tables-keys-and-indexes) | Implemented (migration 0001 + RLS 0002) |
| Explain what happens to old findings when a rule changes | [architecture §3.4](architecture.md#34-rule-versioning-and-historical-truth) | Implemented (Day 2 tests) |
| Explain tables, keys and indexes | [architecture §3.3](architecture.md#33-tables-keys-and-indexes) | Design covered |
| PostgreSQL, SQLAlchemy 2, Alembic migrations, ER diagram | [architecture §2.3](architecture.md#23-technology-baseline), [§3.2](architecture.md#32-er-diagram), [§8](architecture.md#8-handoff-to-implementation) | Implemented (Day 2) |
| What happens to vectors when a record is deleted | [architecture §3.7](architecture.md#37-deletion-and-vectors) | Implemented (Day 2 tests) |

## 6. Sample data, demo cases and evaluation

| Requirement | Where covered | Status |
|---|---|---|
| 10 synthetic contracts | [sample-data §3](sample-data.md#3-contracts-and-planted-issues) | Implemented (generator, seed and committed synthetic files) |
| 15 playbook rules covering liability cap, payment terms, termination, confidentiality, data protection and renewal | [sample-data §2](sample-data.md#2-playbook-15-rules) | Implemented (`python -m app.cli.seed_rules`) |
| Plant known problems and record them as an answer key | [sample-data §4](sample-data.md#4-planted-findings-specification) | Implemented (generator + answer key) |
| One very long contract | C-09, 55 pages, 150+ clauses; [sample-data §3](sample-data.md#3-contracts-and-planted-issues) | Implemented (generator, seed and committed synthetic files) |
| One contract with a hidden instruction | C-10, white-on-white instruction on page 5 plus two real risks; [sample-data §3.2](sample-data.md#32-hidden-instruction-fixture-c-10) | Implemented (generator, seed and committed synthetic files) |
| Demo: risky clause flagged with page and reason | C-01 and other planted clause risks; [evaluation §7](evaluation.md#7-demo-case-verification-map) | Implemented (Day 4) |
| Demo: missing liability cap reported | C-03 missing `R-LIAB-01`; [evaluation §7](evaluation.md#7-demo-case-verification-map) | Implemented (Day 4) |
| Demo: compliant contract not flagged heavily | C-02 zero-finding control; held-out false-flag counts | Implemented (Day 4) |
| Demo: changing a rule changes the next run, not past reports | Integration test in [evaluation §7](evaluation.md#7-demo-case-verification-map) | Implemented (Days 2–4) |
| Demo: long contract completes | C-09 end-to-end; latency/tokens recorded | Implemented (Day 4) |
| Demo: reviewer cannot open an unassigned contract | API, RLS and vector-scope tests; `404`/`403` semantics | Implemented (Day 2) |
| Use answer key to report planted risks found and false flags, before and after one improvement | [evaluation §4–§6.5](evaluation.md#65-day-3-smoke-run-first-20-checks) | Day 3 smoke baseline measured: 16/20 checks, P=4 TP=2 FN=2 FP=2; full 30-check B0/I1 on Day 4 |
| Remaining failures reported | [evaluation §6.4](evaluation.md#64-remaining-failures-and-error-taxonomy) | Harness reports FP/FN detail; Day 3 smoke failures recorded, full30 taxonomy Day 4 |
| Stretch: compare two contract versions | Not designed in baseline; listed as stretch in [architecture §1.2](architecture.md#12-scope-boundaries) | Out of baseline (stretch) |
| Stretch: export report as a document | Not designed in baseline; listed as stretch | Out of baseline (stretch) |
| Stretch: run clause checks in parallel | Not designed in baseline; listed as stretch | Out of baseline (stretch) |

## 7. Evaluation and model requirements

| Requirement | Where covered | Status |
|---|---|---|
| RAG: ingestion, chunking, embeddings, vector store, citations, clear “not found” answer | [architecture §4.5](architecture.md#45-ingestion-and-chunking), [§4.6](architecture.md#46-rule-retrieval-and-the-not-found-behaviour), [§6.1](architecture.md#61-decision-summary) | Implemented (Days 3–4) |
| LangChain loaders, splitters, prompts, structured output and retrievers | [architecture §4.10](architecture.md#410-langchain-component-mapping) | Implemented (Days 3–4) |
| LangGraph: at least 4 nodes, conditional branch, limited retry/loop, checkpointer | [architecture §4.1–§4.4](architecture.md#41-graph-diagram) | Implemented (Days 3–4) |
| Why LangGraph rather than a chain | [architecture §4.11](architecture.md#411-why-langgraph-instead-of-a-chain) | Design covered |
| Choose an LLM, embedding model and vector store; compare each with at least one alternative | [architecture §6.1](architecture.md#61-decision-summary) | Design covered |
| Explain why this chunk size and what was tried | [architecture §4.5](architecture.md#45-ingestion-and-chunking); [evaluation §5.1](evaluation.md#51-preliminary-configuration-study-not-the-beforeafter-improvement) | Initial value implemented; configuration study scheduled Days 3–4 measurement |
| Use Python 3.11+ and current LangChain/LangGraph releases | Python 3.12 and current pinned releases in [architecture §2.3](architecture.md#23-technology-baseline) | Implemented (pyproject + uv.lock on Python 3.12) |
| Measure latency and token cost per request | [architecture §4.9](architecture.md#49-cost-and-latency-telemetry), [evaluation §6.3](evaluation.md#63-latency-tokens-and-cost) | Telemetry implemented; measured results Day 5 |

## 8. Quality, running and security requirements

| Requirement | Where covered | Status |
|---|---|---|
| FastAPI, Pydantic v2, CRUD, pagination, correct status codes, error handling, OpenAPI docs | [architecture §2.3](architecture.md#23-technology-baseline), [§5.1–§5.2](architecture.md#51-conventions) | Implemented (Day 2) |
| pytest with the LLM mocked | [architecture §6.1](architecture.md#61-decision-summary), [§8](architecture.md#8-handoff-to-implementation) | Implemented (Day 2 tests) onward |
| Logging | [architecture §4.12](architecture.md#412-logging-and-observability) | Implemented (Day 2) |
| Config from environment variables | [architecture §2.4](architecture.md#24-local-runtime-docker-compose-and-environment), [`.env.example`](../.env.example), `app/config.py` | Implemented (pydantic-settings) |
| Docker Compose starts everything; `.env.example` provided | [architecture §2.4](architecture.md#24-local-runtime-docker-compose-and-environment); `.env.example` exists | Implemented (Compose base + host override + Dockerfile) |
| Passwords stored only as Argon2 hashes | [architecture §3.3](architecture.md#33-tables-keys-and-indexes), [§5.3](architecture.md#53-authentication-details) | Implemented (Day 2) |
| JWT access tokens that expire | [architecture §5.3](architecture.md#53-authentication-details) | Implemented (Day 2) |
| Roles and ownership checked on the server, in the database and in vector search | [architecture §3.8](architecture.md#38-authorization-in-three-layers) | Implemented (Days 2–4) |
| Login rate limiting and same error for wrong email or password | [architecture §5.3](architecture.md#53-authentication-details) | Implemented (Day 2) |
| Tests proving `401`, `403` and one user cannot read another's records | [architecture §8](architecture.md#8-handoff-to-implementation), [evaluation §7](evaluation.md#7-demo-case-verification-map) | Implemented (`tests/integration`) |
| JWT contents; authentication versus authorization | [architecture §5.3](architecture.md#53-authentication-details) | Design covered |
| Is the contract sent to an outside company? | Local-only default in [architecture §2.4](architecture.md#24-local-runtime-docker-compose-and-environment), [§4.12](architecture.md#412-logging-and-observability), [§6.1](architecture.md#61-decision-summary); hosted provider only by explicit opt-in | Design covered |

## 9. Demo, delivery, report and presentation

| Requirement | Where covered or planned | Status |
|---|---|---|
| Working system, runs from a fresh clone | Compose + API + worker + migrations + tests implemented; full fresh-clone demo verification on Day 5 | Implemented core; final clean-clone check Day 5 |
| README: setup, run, test and sample requests | `README.md` now covers setup, sample requests, evaluation and tests; keep updated through Day 5 | Implemented (keep updated) |
| `docs/architecture.md`: system, graph and ER diagrams, API list | [docs/architecture.md](architecture.md) | Design covered; keep updated as built |
| `docs/approach-report.md` (3–5 pages): problem/assumptions, architecture and one request path, LLM/embedding choice, schema, chunking/retrieval, graph, security, breakages/fixes, limits and 10,000-user scaling | Source material in [architecture §1–§7](architecture.md) and [evaluation](evaluation.md); report file itself not yet written | Planned Day 5 |
| `docs/evaluation.md`: test set, scores before and after, remaining failures | [docs/evaluation.md](evaluation.md) protocol + harness + Day 3 smoke baseline (16/20) recorded; full30 before/after tables TBD | Day 3 baseline done; full30 results Days 4–5 |
| Presentation slides and 5-minute recorded demo | Not yet created | Planned Day 5 |
| Final 40-minute presentation, 10-minute live demo, one live change | Prepare after build | Planned Day 5 |
| Interview questions prepared (missed risk, provenance, data leaving, 50-page time/cost, new rule, model/vector/chunk choices, schema and vectors, LangGraph vs chain, JWT/authN/authZ, cost and 100× load) | [architecture §3](architecture.md#3-data-model), [§4](architecture.md#4-langgraph-design), [§5.3](architecture.md#53-authentication-details), [§6](architecture.md#6-model-and-retrieval-choices), [§7](architecture.md#7-deliberate-limitations-and-mitigations); [evaluation §6](evaluation.md#6-results-tables-to-be-filled-on-days-35) | Design mostly covered; measured numbers and rehearsal planned Day 5 |

## 10. Delivery plan and working rules

| Requirement | Where covered / status |
|---|---|
| 5 working days, working alone | Follows the brief's week plan; Day 2 is the next implementation stage ([architecture §8](architecture.md#8-handoff-to-implementation)) — **on schedule** |
| AI coding tools allowed; must explain every line and choice | Design records reasons and alternatives; final responsibility remains with the author — **ongoing** |
| Synthetic or public data only; never commit API keys or secrets | Synthetic corpus design in [sample-data](sample-data.md); `.gitignore` excludes `.env` and keys; `.env.example` contains placeholders only — **satisfied so far** |
| Stuck for more than 2 hours, ask | Working agreement — **process, not yet exercised** |

## 11. Git and submission rules

| Requirement | Evidence | Status |
|---|---|---|
| One private repository named `poc-d-<name>`, shared with the reviewer on Day 1 | Remote is `poc-d-abhay`; unauthenticated GitHub API lookup returns `404`, consistent with private; reviewer sharing not verifiable from this machine because `gh` is not authenticated | **Open — process:** confirm privacy and reviewer access (repo is private via GitHub API 404; confirm reviewer shared) |
| At least 3 small commits per working day, Conventional Commits | Day 1 merged via PR #1 (`385c34a`); Day 2–4 work is a series of focused Conventional Commits on `feat/day2-backend-foundation` | **Met; branch PR merge pending** |
| Feature branches, merged to `main` through pull requests | Day 1 merged via PR #1; subsequent work is on `feat/day2-backend-foundation` ready to push and open as a PR | **In progress — open PR for branch** |
| No secrets, virtual environments, database files or large binaries | `.gitignore` and placeholder-only `.env.example`; synthetic PDFs are generated and small, or rebuilt if over the size threshold | **Satisfied so far** |
| Repository with clean history | Day 1 merged via PR #1; Day 2–4 commits on `feat/day2-backend-foundation`; PR merge pending | **In progress** |
| No copied work or committed secret; able to explain core code | Ongoing discipline; synthetic corpus and documented reasons | **Ongoing** |

## 12. Grading areas

| Grading area | Points | Covered by | Delivery status |
|---|---:|---|---|
| Working system, runs from a fresh clone | 20 | Compose stack, migrations, API, worker, tests | Built; final fresh-clone verification Day 5 |
| API, authentication and database design | 15 | Architecture §2–§3, §5, §8; implemented routers, RLS, tests | Implemented |
| RAG and graph quality | 20 | Architecture §4, §6; ingestion, retrievers, LangGraph + Postgres checkpointer, evaluation harness | Implemented; real-model measurement Day 5 |
| Evaluation | 10 | Sample-data + answer key + evaluation harness + Day 3 smoke baseline 16/20 | Day 3 baseline measured; full30 before/after Day 4 |
| Code, tests and git history | 10 | 41 pytest tests, Conventional Commits on feature branch | Tests passing; PR/merge hygiene pending |
| Documentation and report | 10 | Architecture, sample data, evaluation, traceability, README updated; approach report pending Day 5 | Partial — approach report Day 5 |
| Presentation and defence | 15 | Interview-question map above; slides, recording and rehearsal pending | Planned Day 5 |
