import asyncio
import logging
import uuid
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.types import Command
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.config import get_settings
from app.db.enums import ContractStatus, RunStatus
from app.db.models import Contract, ReviewRun
from app.graph.review_graph import GraphDependencies, build_review_graph
from app.llm import build_llm_provider
from app.logging_config import configure_logging
from app.providers import build_embedding_provider
from app.services.storage import get_storage

logger = logging.getLogger("worker")


def checkpointer_dsn(database_url: str) -> str:
    url = database_url.replace("postgresql+asyncpg://", "postgresql://", 1)
    parsed = urlparse(url)
    query = parse_qs(parsed.query)
    query["options"] = ["-csearch_path=langgraph"]
    return urlunparse(parsed._replace(query=urlencode(query, doseq=True)))


def _config(run_id: uuid.UUID) -> dict:
    return {"configurable": {"thread_id": str(run_id)}}


async def _mark_failed(
    session_factory: async_sessionmaker[AsyncSession],
    run_id: uuid.UUID,
    code: str,
    message: str,
) -> None:
    async with session_factory() as session:
        run = await session.get(ReviewRun, run_id)
        if run is None or run.status in (
            RunStatus.completed,
            RunStatus.failed,
            RunStatus.cancelled,
        ):
            return
        from datetime import UTC, datetime

        from sqlalchemy import func

        now = datetime.now(UTC)
        run.status = RunStatus.failed
        run.error_code = code
        run.error_message = message
        run.completed_at = now
        contract = await session.get(Contract, run.contract_id)
        if contract is not None:
            previous = await session.scalar(
                select(func.count())
                .select_from(ReviewRun)
                .where(
                    ReviewRun.contract_id == run.contract_id,
                    ReviewRun.status == RunStatus.completed,
                    ReviewRun.id != run.id,
                )
            )
            contract.status = (
                ContractStatus.review_complete if previous else ContractStatus.uploaded
            )
            contract.updated_at = now
        await session.commit()


async def _process_claimed_run(
    session_factory: async_sessionmaker[AsyncSession],
    graph,
    run_id: uuid.UUID,
) -> bool:
    async with session_factory() as session:
        run = await session.get(ReviewRun, run_id)
        if run is None or run.status in (
            RunStatus.completed,
            RunStatus.failed,
            RunStatus.cancelled,
            RunStatus.awaiting_review,
        ):
            return False
        resume = run.status == RunStatus.building_report
        if run.status in (RunStatus.queued, RunStatus.running, RunStatus.building_report):
            run.status = RunStatus.running
            if run.started_at is None:
                from datetime import UTC, datetime

                run.started_at = datetime.now(UTC)
        await session.commit()

    try:
        if resume:
            result = await graph.ainvoke(
                Command(resume={"decisions_complete": True}),
                config=_config(run_id),
            )
        else:
            result = await graph.ainvoke({"run_id": str(run_id)}, config=_config(run_id))
    except Exception:
        logger.exception("run_failed", extra={"run_id": str(run_id)})
        await _mark_failed(
            session_factory,
            run_id,
            "worker_error",
            "The worker failed while executing the review graph.",
        )
        return True

    if isinstance(result, dict) and "__interrupt__" in result:
        async with session_factory() as session:
            run = await session.get(ReviewRun, run_id)
            if run is not None and run.status == RunStatus.running:
                run.status = RunStatus.awaiting_review
                await session.commit()
    return True


async def process_next_run(
    engine: AsyncEngine,
    session_factory: async_sessionmaker[AsyncSession],
    graph,
) -> bool:
    async with session_factory() as session:
        candidate_ids = list(
            (
                await session.execute(
                    select(ReviewRun.id)
                    .where(
                        ReviewRun.status.in_(
                            (
                                RunStatus.queued,
                                RunStatus.running,
                                RunStatus.building_report,
                            )
                        )
                    )
                    .order_by(ReviewRun.created_at)
                    .limit(20)
                )
            )
            .scalars()
            .all()
        )
    for run_id in candidate_ids:
        lock_key = f"run:{run_id}"
        async with engine.connect() as lock_connection:
            acquired = await lock_connection.scalar(
                text("SELECT pg_try_advisory_lock(hashtext(:key))"), {"key": lock_key}
            )
            if not acquired:
                await lock_connection.rollback()
                continue
            try:
                processed = await _process_claimed_run(session_factory, graph, run_id)
            finally:
                await lock_connection.execute(
                    text("SELECT pg_advisory_unlock(hashtext(:key))"), {"key": lock_key}
                )
                await lock_connection.commit()
            if processed:
                return True
    return False


async def worker_loop(poll_interval: float = 2.0) -> None:
    settings = get_settings()
    configure_logging(settings.log_level, "worker")
    engine = create_async_engine(settings.worker_database_url, pool_pre_ping=True)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    storage = get_storage(settings)
    embedding_provider = build_embedding_provider(settings)
    llm_provider = build_llm_provider(settings)
    dsn = checkpointer_dsn(settings.worker_database_url)
    try:
        async with AsyncPostgresSaver.from_conn_string(dsn) as checkpointer:
            await checkpointer.setup()
            graph = build_review_graph(
                GraphDependencies(
                    session_factory=session_factory,
                    settings=settings,
                    storage=storage,
                    embedding_provider=embedding_provider,
                    llm_provider=llm_provider,
                ),
                checkpointer,
            )
            logger.info("worker_started")
            while True:
                processed = await process_next_run(engine, session_factory, graph)
                if not processed:
                    await asyncio.sleep(poll_interval)
    finally:
        await engine.dispose()


def main() -> None:
    asyncio.run(worker_loop())


if __name__ == "__main__":
    main()
