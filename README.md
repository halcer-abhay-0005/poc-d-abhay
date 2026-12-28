# Project D — Contract Review Assistant

An assistant that checks vendor contracts against a company playbook, flags risky and missing clauses with page-level evidence, and leaves every decision to an assigned human reviewer.

> **Status:** Day 1 design drafted. Implementation starts on Day 2.

## What it will do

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

## Planned stack

- Python 3.12, FastAPI, Pydantic v2
- PostgreSQL 16 + pgvector, SQLAlchemy 2 (async), Alembic
- LangChain + LangGraph, `AsyncPostgresSaver` checkpointer
- Local Ollama models: `qwen3:8b` and `nomic-embed-text:v1.5`
- pytest, Docker Compose, environment-based configuration

## Design documents

- [Architecture and Day 1 design](docs/architecture.md) — problem statement, permissions, data model, review graph, API and model choices.

## Repository rules

- Never commit secrets, `.env` files, virtual environments, database files or large binaries.
- Keep changes small and explainable. Do not commit without approval.
