import json
import uuid
from pathlib import Path

from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import func, select

from app.db.models import Finding, LlmCall, Report, ReviewRun
from app.graph.review_graph import GraphDependencies, build_review_graph
from app.llm.fake import FakeLLMProvider
from app.providers.fake import FakeEmbeddingProvider
from app.services.storage import get_storage
from app.worker import process_next_run

ROOT = Path(__file__).resolve().parents[2]


async def _seed_rules(client, admin_headers):
    rules = json.loads((ROOT / "sample_data" / "rules_seed.json").read_text())["rules"]
    for item in rules:
        response = await client.post(
            "/rules",
            headers=admin_headers,
            json={
                "clause_type": item["clause_type"],
                "title": item["title"],
                "preferred_wording": item["preferred_wording"],
                "unacceptable_wording": item["unacceptable_wording"],
                "guidance": item.get("guidance"),
                "severity": item["severity"],
                "is_required": item["is_required"],
            },
        )
        assert response.status_code == 201, response.text


async def _prepare_contract(client, admin_headers, reviewer_headers, filename: str, title: str):
    path = ROOT / "sample_data" / "contracts" / filename
    response = await client.post(
        "/contracts",
        headers=admin_headers,
        data={"title": title, "vendor_name": "Vendor"},
        files={"file": (path.name, path.read_bytes(), "application/pdf")},
    )
    assert response.status_code == 201, response.text
    contract_id = response.json()["id"]
    reviewer_id = (await client.get("/auth/me", headers=reviewer_headers)).json()["id"]
    assign = await client.put(
        f"/contracts/{contract_id}/assignments/{reviewer_id}", headers=admin_headers
    )
    assert assign.status_code == 204
    return contract_id


def _build_graph(worker_core, settings, llm_provider):
    engine, factory = worker_core
    deps = GraphDependencies(
        session_factory=factory,
        settings=settings,
        storage=get_storage(settings),
        embedding_provider=FakeEmbeddingProvider(),
        llm_provider=llm_provider,
    )
    return engine, factory, build_review_graph(deps, InMemorySaver())


async def test_full_review_flow_with_human_decisions_and_frozen_report(
    client, admin_headers, reviewer_headers, worker_core, settings, db
):
    await _seed_rules(client, admin_headers)
    cid = await _prepare_contract(
        client, admin_headers, reviewer_headers, "C-01_nimbus_analytics_saas.pdf", "C-01"
    )
    started = await client.post(f"/contracts/{cid}/review", headers=admin_headers)
    assert started.status_code == 202
    run_id = uuid.UUID(started.json()["run_id"])

    engine, factory, graph = _build_graph(worker_core, settings, FakeLLMProvider())
    assert await process_next_run(engine, factory, graph) is True

    async with factory() as session:
        run = await session.get(ReviewRun, run_id)
        assert run.status == "awaiting_review"
        findings = list(
            (await session.execute(select(Finding).where(Finding.run_id == run_id))).scalars()
        )
        assert len(findings) == 3
        assert all(f.needs_manual_review is False and f.quote for f in findings)
        assert all(f.page_start is not None and f.page_start >= 1 for f in findings)

    listing = await client.get(f"/contracts/{cid}/findings", headers=reviewer_headers)
    assert listing.status_code == 200
    items = listing.json()["items"]
    assert len(items) == 3
    assert all(i["decision"] is None for i in items)
    assert {i["rule_title"] for i in items} == {
        "Minimum liability cap",
        "Payment terms",
        "Auto-renewal notice",
    }

    # admin cannot decide; unassigned reviewer gets 404
    admin_decision = await client.patch(
        f"/findings/{items[0]['id']}",
        headers=admin_headers,
        json={"action": "accept", "comment": "Admin cannot decide."},
    )
    assert admin_decision.status_code == 403
    other = await make_other_reviewer(client, db)
    unassigned = await client.patch(
        f"/findings/{items[0]['id']}",
        headers=other,
        json={"action": "accept", "comment": "Not assigned."},
    )
    assert unassigned.status_code == 404

    # invalid edit payloads
    bad_comment = await client.patch(
        f"/findings/{items[0]['id']}",
        headers=reviewer_headers,
        json={"action": "accept", "comment": "   "},
    )
    assert bad_comment.status_code == 422
    bad_edit = await client.patch(
        f"/findings/{items[0]['id']}",
        headers=reviewer_headers,
        json={"action": "edit", "comment": "needs edit", "edited": {}},
    )
    assert bad_edit.status_code == 422

    first = await client.patch(
        f"/findings/{items[0]['id']}",
        headers=reviewer_headers,
        json={"action": "accept", "comment": "Confirmed by reviewer."},
    )
    assert first.status_code == 200
    assert first.json()["run"]["pending_findings"] == 2
    second = await client.patch(
        f"/findings/{items[1]['id']}",
        headers=reviewer_headers,
        json={"action": "reject", "comment": "Not a real risk."},
    )
    assert second.status_code == 200
    assert second.json()["run"]["pending_findings"] == 1

    # report unavailable while awaiting the last decision
    no_report = await client.get(f"/contracts/{cid}/report", headers=reviewer_headers)
    assert no_report.status_code == 409

    third = await client.patch(
        f"/findings/{items[2]['id']}",
        headers=reviewer_headers,
        json={
            "action": "edit",
            "comment": "Risk adjusted by reviewer.",
            "edited": {
                "risk_level": "high",
                "reason": "Renewal opt-out is missing and notice window is risky.",
                "suggested_wording": "Customer may opt out with 30 days' notice.",
            },
        },
    )
    assert third.status_code == 200
    assert third.json()["run"]["pending_findings"] == 0
    assert third.json()["run"]["status"] == "building_report"

    # worker resumes from the human interrupt and builds the frozen report
    assert await process_next_run(engine, factory, graph) is True
    async with factory() as session:
        run = await session.get(ReviewRun, run_id)
        assert run.status == "completed"
        report = await session.scalar(select(Report).where(Report.run_id == run_id))
        assert report is not None
        payload = report.payload
        assert payload["counts"]["by_decision"] == {
            "accept": 1,
            "reject": 1,
            "edit": 1,
            "pending": 0,
        }
        assert payload["counts"]["total_findings"] == 3
        assert payload["metrics"]["llm_calls"] > 0
        assert len(payload["rule_versions"]) == 15
        contract_row = await client.get(f"/contracts/{cid}", headers=admin_headers)
        assert contract_row.json()["status"] == "review_complete"

    report_response = await client.get(f"/contracts/{cid}/report", headers=reviewer_headers)
    assert report_response.status_code == 200
    payload = report_response.json()["payload"]
    assert payload["counts"]["by_decision"]["edit"] == 1

    import asyncpg

    from tests.conftest import OWNER_DSN

    owner = await asyncpg.connect(dsn=OWNER_DSN)
    try:
        # evaluation harness reads the answer key and scores this run exactly
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

        owner_engine = create_async_engine(settings.migration_database_url)
        owner_factory = async_sessionmaker(owner_engine, expire_on_commit=False)
        async with owner_factory() as owner_session:
            from app.services.evaluation import (
                evaluate_run,
                load_answer_key,
                load_title_to_rule_key,
            )

            entry = next(
                c
                for c in load_answer_key(ROOT / "sample_data")["contracts"]
                if c["contract_id"] == "C-01"
            )
            scored = await evaluate_run(
                owner_session, run_id, entry, load_title_to_rule_key(ROOT / "sample_data")
            )
            assert scored["expected"] == 3
            assert scored["tp"] == 3 and scored["fp"] == 0 and scored["fn"] == 0
        await owner_engine.dispose()
    finally:
        await owner.close()

    # decisions are locked after completion
    late = await client.patch(
        f"/findings/{items[0]['id']}",
        headers=reviewer_headers,
        json={"action": "reject", "comment": "Too late."},
    )
    assert late.status_code == 409

    # frozen report does not change when a rule is edited afterwards
    rules = (await client.get("/rules", headers=admin_headers)).json()["items"]
    target = next(r for r in rules if r["current_version"]["title"] == "Minimum liability cap")
    patched = await client.patch(
        f"/rules/{target['id']}", headers=admin_headers, json={"title": "New cap title"}
    )
    assert patched.status_code == 200
    after = await client.get(f"/contracts/{cid}/report", headers=reviewer_headers)
    assert after.json()["payload"] == payload


async def make_other_reviewer(client, db):
    from tests.conftest import REVIEWER_PASSWORD

    await client.post(
        "/auth/register",
        json={
            "email": "other-reviewer@example.test",
            "password": REVIEWER_PASSWORD,
            "full_name": "Other Reviewer",
        },
    )
    token = (
        await client.post(
            "/auth/login",
            json={"email": "other-reviewer@example.test", "password": REVIEWER_PASSWORD},
        )
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


async def test_missing_liability_cap_is_reported_deterministically(
    client, admin_headers, reviewer_headers, worker_core, settings, db
):
    await _seed_rules(client, admin_headers)
    cid = await _prepare_contract(
        client, admin_headers, reviewer_headers, "C-03_helios_cloud_subscription.pdf", "C-03"
    )
    run_id = uuid.UUID(
        (await client.post(f"/contracts/{cid}/review", headers=admin_headers)).json()["run_id"]
    )
    engine, factory, graph = _build_graph(worker_core, settings, FakeLLMProvider())
    await process_next_run(engine, factory, graph)
    async with factory() as session:
        findings = list(
            (await session.execute(select(Finding).where(Finding.run_id == run_id))).scalars()
        )
        assert len(findings) == 1
        finding = findings[0]
        assert finding.finding_type == "missing_clause"
        assert finding.risk_level == "high"
        assert finding.clause_id is None and finding.quote is None
        assert finding.page_start is None
        version_title = await session.scalar(
            select(__import__("app.db.models", fromlist=["RuleVersion"]).RuleVersion.title).where(
                __import__("app.db.models", fromlist=["RuleVersion"]).RuleVersion.id
                == finding.rule_version_id
            )
        )
        assert version_title == "Minimum liability cap"


async def test_unverifiable_quote_retries_then_creates_manual_check(
    client, admin_headers, reviewer_headers, worker_core, settings, db
):
    await _seed_rules(client, admin_headers)
    cid = await _prepare_contract(
        client, admin_headers, reviewer_headers, "C-01_nimbus_analytics_saas.pdf", "C-01"
    )
    run_id = uuid.UUID(
        (await client.post(f"/contracts/{cid}/review", headers=admin_headers)).json()["run_id"]
    )

    def always_bad(clause, rules):
        from app.llm.schemas import AssessmentDraft

        rule = next((r for r in rules if r.title == "Minimum liability cap"), None)
        if rule is None:
            return []
        return [
            AssessmentDraft(
                rule_id=rule.rule_id,
                risk_level="high",
                reason="Cap too low.",
                quote="this quote does not exist in the clause",
                needs_manual_review=False,
            )
        ]

    llm = FakeLLMProvider(assessor=always_bad)
    engine, factory, graph = _build_graph(worker_core, settings, llm)
    await process_next_run(engine, factory, graph)
    async with factory() as session:
        run = await session.get(ReviewRun, run_id)
        assert run.status == "awaiting_review"
        findings = list(
            (await session.execute(select(Finding).where(Finding.run_id == run_id))).scalars()
        )
        assert len(findings) == 1
        finding = findings[0]
        assert finding.needs_manual_review is True
        assert finding.risk_level == "unknown"
        assert finding.quote is None and finding.page_start is not None
        second_attempts = await session.scalar(
            select(func.count())
            .select_from(LlmCall)
            .where(
                LlmCall.run_id == run_id,
                LlmCall.node == "assess_clause",
                LlmCall.attempt == 2,
            )
        )
        assert second_attempts == 1


async def test_postgres_checkpointer_survives_worker_restart(
    client, admin_headers, reviewer_headers, worker_core, settings, db
):
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

    from app.worker import checkpointer_dsn
    from tests.conftest import TEST_WORKER_URL

    await _seed_rules(client, admin_headers)
    cid = await _prepare_contract(
        client, admin_headers, reviewer_headers, "C-01_nimbus_analytics_saas.pdf", "C-01"
    )
    run_id = uuid.UUID(
        (await client.post(f"/contracts/{cid}/review", headers=admin_headers)).json()["run_id"]
    )
    engine, factory = worker_core
    dsn = checkpointer_dsn(TEST_WORKER_URL)
    dependencies = GraphDependencies(
        session_factory=factory,
        settings=settings,
        storage=get_storage(settings),
        embedding_provider=FakeEmbeddingProvider(),
        llm_provider=FakeLLMProvider(),
    )

    async with AsyncPostgresSaver.from_conn_string(dsn) as saver:
        await saver.setup()
        graph = build_review_graph(dependencies, saver)
        assert await process_next_run(engine, factory, graph) is True
        async with factory() as session:
            run = await session.get(ReviewRun, run_id)
            assert run.status == "awaiting_review"

    # new worker process / new saver instance resumes the paused thread from PostgreSQL
    async with AsyncPostgresSaver.from_conn_string(dsn) as saver2:
        await saver2.setup()
        graph2 = build_review_graph(dependencies, saver2)
        findings = (
            await client.get(f"/contracts/{cid}/findings", headers=reviewer_headers)
        ).json()["items"]
        for item in findings:
            decided = await client.patch(
                f"/findings/{item['id']}",
                headers=reviewer_headers,
                json={"action": "accept", "comment": "Reviewed."},
            )
            assert decided.status_code == 200
        assert await process_next_run(engine, factory, graph2) is True
        async with factory() as session:
            run = await session.get(ReviewRun, run_id)
            assert run.status == "completed"
            report = await session.scalar(select(Report).where(Report.run_id == run_id))
            assert report is not None
            assert report.payload["counts"]["by_decision"]["accept"] == 3
