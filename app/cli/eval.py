import argparse
import asyncio
import json
import uuid
from pathlib import Path

from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.cli.seed_admin import seed_admin
from app.cli.seed_rules import seed_rules
from app.config import get_settings
from app.db.enums import UserRole
from app.db.models import Assignment, Contract, Finding, ReviewRun, User
from app.db.session import set_app_user
from app.graph.review_graph import GraphDependencies, build_review_graph
from app.llm import build_llm_provider
from app.providers import build_embedding_provider
from app.schemas.review import FindingDecisionRequest
from app.services import contract_service, review_service
from app.services.evaluation import evaluate_runs
from app.services.storage import get_storage
from app.worker import process_next_run

ROOT = Path(__file__).resolve().parents[2]


async def _ensure_users(settings) -> tuple[uuid.UUID, uuid.UUID, str]:
    owner_engine = create_async_engine(settings.migration_database_url)
    owner_factory = async_sessionmaker(owner_engine, expire_on_commit=False)
    try:
        async with owner_factory() as session:
            admin = await session.scalar(
                select(User).where(
                    User.email == settings.seed_admin_email.lower(), User.role == UserRole.admin
                )
            )
            if admin is None:
                await owner_engine.dispose()
                code = await seed_admin(
                    settings.seed_admin_email, settings.seed_admin_password, "Legal Admin"
                )
                if code != 0:
                    raise RuntimeError("Could not seed admin account.")
                owner_engine = create_async_engine(settings.migration_database_url)
                owner_factory = async_sessionmaker(owner_engine, expire_on_commit=False)
                async with owner_factory() as session:
                    admin = await session.scalar(
                        select(User).where(User.email == settings.seed_admin_email.lower())
                    )
            reviewer = await session.scalar(
                select(User).where(User.email == "evaluation.reviewer@example.test")
            )
            if reviewer is None:
                reviewer = User(
                    email="evaluation.reviewer@example.test",
                    password_hash="!evaluation-only",
                    full_name="Evaluation Reviewer",
                    role=UserRole.reviewer,
                    is_active=True,
                )
                session.add(reviewer)
                await session.commit()
                await session.refresh(reviewer)
            return admin.id, reviewer.id, reviewer.email
    finally:
        await owner_engine.dispose()


async def _ensure_contracts(
    settings, sample_path: Path, admin_id: uuid.UUID, reviewer_id: uuid.UUID, only: set[str] | None
) -> list[tuple[str, uuid.UUID]]:
    answer_key = json.loads((sample_path / "answer_key.json").read_text())
    storage = get_storage(settings)
    engine = create_async_engine(settings.app_database_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    results: list[tuple[str, uuid.UUID]] = []
    try:
        async with factory() as session:
            admin = await session.get(User, admin_id)
            await set_app_user(session, admin_id)
            for entry in answer_key["contracts"]:
                if only and entry["contract_id"] not in only:
                    continue
                contract = await session.scalar(
                    select(Contract).where(
                        Contract.sha256 == entry["sha256"], Contract.deleted_at.is_(None)
                    )
                )
                if contract is None:
                    file_path = ROOT / entry["path"]
                    vendor = entry["title"].split(" — ")[-1]
                    contract = await contract_service.create_contract(
                        session,
                        admin=admin,
                        settings=settings,
                        storage=storage,
                        title=entry["contract_id"],
                        vendor_name=vendor,
                        effective_date=None,
                        expiry_date=None,
                        filename=file_path.name,
                        content=file_path.read_bytes(),
                    )
                    await session.commit()
                    await set_app_user(session, admin_id)
                existing_assignment = await session.scalar(
                    select(Assignment.reviewer_id).where(
                        Assignment.contract_id == contract.id,
                        Assignment.reviewer_id == reviewer_id,
                    )
                )
                if existing_assignment is None:
                    await contract_service.assign_reviewer(session, contract.id, reviewer_id, admin)
                    await session.commit()
                    await set_app_user(session, admin_id)
                results.append((entry["contract_id"], contract.id))
    finally:
        await engine.dispose()
    return results


async def run_evaluation(
    sample_path: Path,
    label: str,
    retrieval_mode: str,
    threshold: float,
    top_k: int,
    output: Path,
    only: set[str] | None,
) -> int:
    settings = get_settings()
    settings.retrieval_mode = retrieval_mode
    settings.retrieval_threshold = threshold
    settings.retrieval_top_k = top_k

    admin_id, reviewer_id, _ = await _ensure_users(settings)
    rules_code = await seed_rules(sample_path / "rules_seed.json")
    if rules_code != 0:
        return rules_code
    contracts = await _ensure_contracts(settings, sample_path, admin_id, reviewer_id, only)

    worker_engine = create_async_engine(settings.worker_database_url, pool_pre_ping=True)
    worker_factory = async_sessionmaker(worker_engine, expire_on_commit=False)
    api_engine = create_async_engine(settings.app_database_url, pool_pre_ping=True)
    api_factory = async_sessionmaker(api_engine, expire_on_commit=False)
    owner_engine = create_async_engine(settings.migration_database_url)
    owner_factory = async_sessionmaker(owner_engine, expire_on_commit=False)
    storage = get_storage(settings)
    graph = build_review_graph(
        GraphDependencies(
            session_factory=worker_factory,
            settings=settings,
            storage=storage,
            embedding_provider=build_embedding_provider(settings),
            llm_provider=build_llm_provider(settings),
        ),
        InMemorySaver(),
    )
    run_ids: list[uuid.UUID] = []
    try:
        for contract_code, contract_id in contracts:
            async with api_factory() as session:
                admin = await session.get(User, admin_id)
                await set_app_user(session, admin_id)
                run = await review_service.create_review_run(
                    session, contract_id=contract_id, user=admin, settings=settings
                )
                await session.commit()
                run_id = run.id
            processed = await process_next_run(worker_engine, worker_factory, graph)
            if not processed:
                raise RuntimeError(f"Worker did not process run {run_id} for {contract_code}")

            async with owner_factory() as session:
                run = await session.get(ReviewRun, run_id)
                status = run.status
                pending_ids = []
                if status == "awaiting_review":
                    pending_ids = list(
                        (await session.execute(select(Finding.id).where(Finding.run_id == run_id)))
                        .scalars()
                        .all()
                    )
            if pending_ids:
                async with api_factory() as session:
                    reviewer = await session.get(User, reviewer_id)
                    await set_app_user(session, reviewer_id)
                    for finding_id in pending_ids:
                        await review_service.decide_finding(
                            session,
                            finding_id=finding_id,
                            user=reviewer,
                            payload=FindingDecisionRequest(
                                action="accept", comment="Accepted for evaluation run."
                            ),
                        )
                        await session.commit()
                        await set_app_user(session, reviewer_id)
                processed = await process_next_run(worker_engine, worker_factory, graph)
                if not processed:
                    raise RuntimeError(f"Worker did not resume run {run_id}")

            async with owner_factory() as session:
                run = await session.get(ReviewRun, run_id)
                print(
                    f"{contract_code}: run {run_id} status={run.status} "
                    f"error={run.error_code or '-'}",
                    flush=True,
                )
            run_ids.append(run_id)

        async with owner_factory() as session:
            summary = await evaluate_runs(session, run_ids, sample_path)
        result = {
            "label": label,
            "config": {
                "retrieval_mode": retrieval_mode,
                "retrieval_threshold": threshold,
                "retrieval_top_k": top_k,
                "chat_model": settings.ollama_chat_model,
                "embedding_model": settings.ollama_embed_model,
                "llm_provider": settings.llm_provider,
                "embedding_provider": settings.embedding_provider,
            },
            "results": summary,
        }
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(result, indent=2) + "\n")
        overall = summary["overall"]
        test = summary["test"]
        print(
            f"[{label}] overall P={overall['P']} TP={overall['TP']} FN={overall['FN']} "
            f"FP={overall['FP']} recall={overall['recall']:.3f} precision={overall['precision']:.3f}"
        )
        print(
            f"[{label}] test    P={test['P']} TP={test['TP']} FN={test['FN']} "
            f"FP={test['FP']} recall={test['recall']:.3f} precision={test['precision']:.3f}"
        )
        print(f"Wrote {output}")
        return 0
    finally:
        await worker_engine.dispose()
        await api_engine.dispose()
        await owner_engine.dispose()


async def score_runs_cli(run_ids: list[uuid.UUID], sample_path: Path, output: Path | None) -> int:
    settings = get_settings()
    owner_engine = create_async_engine(settings.migration_database_url)
    owner_factory = async_sessionmaker(owner_engine, expire_on_commit=False)
    try:
        async with owner_factory() as session:
            summary = await evaluate_runs(session, run_ids, sample_path)
        text = json.dumps(summary, indent=2)
        if output:
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(text + "\n")
        overall = summary["overall"]
        print(
            f"overall P={overall['P']} TP={overall['TP']} FN={overall['FN']} FP={overall['FP']} "
            f"recall={overall['recall']:.3f} precision={overall['precision']:.3f}"
        )
        return 0
    finally:
        await owner_engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description="Run and score Project D evaluations.")
    sub = parser.add_subparsers(dest="command", required=True)

    run_parser = sub.add_parser("run", help="Run all corpus contracts and score the answer key.")
    run_parser.add_argument("--label", default="run")
    run_parser.add_argument("--sample-path", default=str(ROOT / "sample_data"))
    run_parser.add_argument("--retrieval-mode", default=None)
    run_parser.add_argument("--threshold", type=float, default=None)
    run_parser.add_argument("--top-k", type=int, default=None)
    run_parser.add_argument("--output", required=True)
    run_parser.add_argument("--contracts", default="")

    score_parser = sub.add_parser("score", help="Score existing runs against the answer key.")
    score_parser.add_argument("--runs", required=True, help="Comma-separated run UUIDs.")
    score_parser.add_argument("--sample-path", default=str(ROOT / "sample_data"))
    score_parser.add_argument("--output", default=None)

    args = parser.parse_args()
    if args.command == "run":
        settings = get_settings()
        mode = args.retrieval_mode or settings.retrieval_mode
        threshold = args.threshold if args.threshold is not None else settings.retrieval_threshold
        top_k = args.top_k if args.top_k is not None else settings.retrieval_top_k
        only = {item.strip() for item in args.contracts.split(",") if item.strip()} or None
        code = asyncio.run(
            run_evaluation(
                Path(args.sample_path),
                args.label,
                mode,
                threshold,
                top_k,
                Path(args.output),
                only,
            )
        )
    else:
        run_ids = [uuid.UUID(value.strip()) for value in args.runs.split(",") if value.strip()]
        code = asyncio.run(
            score_runs_cli(
                run_ids, Path(args.sample_path), Path(args.output) if args.output else None
            )
        )
    raise SystemExit(code)


if __name__ == "__main__":
    main()
