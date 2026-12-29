import uuid

import asyncpg

from tests.conftest import API_DSN, WORKER_DSN

VEC = "[" + ",".join(["0.01"] * 768) + "]"


async def _seed_graph(db, make_user, upload_contract):
    contract = await upload_contract("Visible Contract", "Vendor")
    cid = uuid.UUID(contract["id"])
    contract2 = await upload_contract("Hidden Contract", "Vendor")
    cid2 = uuid.UUID(contract2["id"])
    admin_id = await db.fetchval("SELECT id FROM users WHERE email = 'admin@example.test'")
    reviewer1 = await make_user("r1@example.test", full_name="Reviewer One")
    reviewer2 = await make_user("r2@example.test", full_name="Reviewer Two")
    await db.execute(
        "INSERT INTO assignments (contract_id, reviewer_id, assigned_by) VALUES ($1, $2, $3)",
        cid,
        reviewer1,
        admin_id,
    )
    rule_id = await db.fetchval(
        """
        INSERT INTO rules (created_by) VALUES ($1) RETURNING id
        """,
        admin_id,
    )
    rv = await db.fetchval(
        """
        INSERT INTO rule_versions (rule_id, version_no, clause_type, title, preferred_wording,
                                   unacceptable_wording, severity, is_required, embedding,
                                   embedding_model, created_by)
        VALUES ($1, 1, 'liability_cap', 'Cap', '12 months', 'No cap', 'high', true,
                $3::vector, 'fake', $2)
        RETURNING id
        """,
        rule_id,
        admin_id,
        VEC,
    )
    await db.execute("UPDATE rules SET current_version_id = $1 WHERE id = $2", rv, rule_id)
    run_id = await db.fetchval(
        """
        INSERT INTO review_runs (contract_id, run_no, triggered_by, thread_id, graph_version,
                                 llm_model, embedding_model, prompt_version)
        VALUES ($1, 1, $2, $3, 'v1', 'fake-chat', 'fake-embedding-768', 'v1')
        RETURNING id
        """,
        cid,
        admin_id,
        f"thread-{cid}",
    )
    await db.execute(
        "INSERT INTO run_rule_snapshots (run_id, rule_id, rule_version_id) VALUES ($1, $2, $3)",
        run_id,
        rule_id,
        rv,
    )
    clause_id = await db.fetchval(
        """
        INSERT INTO clauses (contract_id, clause_index, section_label, text, page_start, page_end,
                             char_start, char_end)
        VALUES ($1, 0, '8.2', 'Liability is capped at one month of fees.', 1, 1, 0, 43)
        RETURNING id
        """,
        cid,
    )
    await db.execute(
        """
        INSERT INTO clause_chunks (clause_id, contract_id, chunk_index, text, page_start, page_end,
                                   char_start, char_end, token_count, embedding, embedding_model)
        VALUES ($1, $2, 0, 'Liability is capped at one month of fees.', 1, 1, 0, 43, 8,
                $3::vector, 'fake-embedding-768')
        """,
        clause_id,
        cid,
        VEC,
    )
    finding_id = await db.fetchval(
        """
        INSERT INTO findings (run_id, contract_id, rule_version_id, clause_id, finding_type,
                              risk_level, reason, quote, quote_char_start, quote_char_end,
                              page_start, page_end)
        VALUES ($1, $2, $3, $4, 'clause_risk', 'high', 'Cap too low',
                'capped at one month of fees', 16, 43, 1, 1)
        RETURNING id
        """,
        run_id,
        cid,
        rv,
        clause_id,
    )
    await db.execute(
        """
        INSERT INTO finding_decisions (finding_id, reviewer_id, action, comment)
        VALUES ($1, $2, 'accept', 'Confirmed.')
        """,
        finding_id,
        reviewer1,
    )
    await db.execute(
        """
        INSERT INTO reports (run_id, contract_id, schema_version, payload)
        VALUES ($1, $2, '1.0', '{"ok": true}'::jsonb)
        """,
        run_id,
        cid,
    )
    return {
        "admin_id": admin_id,
        "reviewer1": reviewer1,
        "reviewer2": reviewer2,
        "cid": cid,
        "cid2": cid2,
        "run_id": run_id,
        "rule_id": rule_id,
        "rule_version_id": rv,
        "clause_id": clause_id,
        "finding_id": finding_id,
    }


async def test_rls_hides_unassigned_rows_and_admin_cannot_decide(
    db, client, make_user, upload_contract
):
    data = await _seed_graph(db, make_user, upload_contract)
    conn = await asyncpg.connect(dsn=API_DSN)
    try:
        # no identity set: no contract-scoped rows are visible
        assert await conn.fetchval("SELECT count(*) FROM contracts") == 0
        assert await conn.fetchval("SELECT count(*) FROM findings") == 0

        async with conn.transaction():
            await conn.execute("SELECT set_config('app.user_id', $1, true)", str(data["reviewer1"]))
            visible = await conn.fetch("SELECT id FROM contracts")
            assert [r["id"] for r in visible] == [data["cid"]]
            assert await conn.fetchval("SELECT count(*) FROM findings") == 1
            assert await conn.fetchval("SELECT count(*) FROM reports") == 1
            assert await conn.fetchval("SELECT count(*) FROM clauses") == 1
            hidden_finding = await conn.fetchval(
                "SELECT count(*) FROM findings WHERE contract_id = $1", data["cid2"]
            )
            assert hidden_finding == 0
            # reviewer updates on contracts are blocked by RLS (no matching policy)
            result = await conn.execute(
                "UPDATE contracts SET status = 'review_complete' WHERE id = $1", data["cid2"]
            )
            assert result.endswith(" 0")
            # reviewer cannot see rules without identity? they can read rules when authenticated
            assert await conn.fetchval("SELECT count(*) FROM rules") == 1

        async with conn.transaction():
            await conn.execute("SELECT set_config('app.user_id', $1, true)", str(data["reviewer1"]))
            # reviewer can insert a decision for a visible finding but not for hidden reviewer
            updated = await conn.execute(
                """
                UPDATE finding_decisions SET action = 'reject', comment = 'Second opinion'
                WHERE finding_id = $1 AND reviewer_id = $2
                """,
                data["finding_id"],
                data["reviewer1"],
            )
            assert updated.endswith(" 1")
            # reviewer cannot reassign a decision to someone else
            denied = False
            try:
                await conn.execute(
                    """
                    UPDATE finding_decisions SET reviewer_id = $3
                    WHERE finding_id = $1 AND reviewer_id = $2
                    """,
                    data["finding_id"],
                    data["reviewer1"],
                    data["reviewer2"],
                )
            except asyncpg.InsufficientPrivilegeError:
                denied = True
            assert denied

        async with conn.transaction():
            await conn.execute("SELECT set_config('app.user_id', $1, true)", str(data["reviewer2"]))
            assert await conn.fetchval("SELECT count(*) FROM contracts") == 0
            assert await conn.fetchval("SELECT count(*) FROM findings") == 0

        async with conn.transaction():
            await conn.execute("SELECT set_config('app.user_id', $1, true)", str(data["admin_id"]))
            assert await conn.fetchval("SELECT count(*) FROM contracts") == 2
            assert await conn.fetchval("SELECT count(*) FROM findings") == 1
            admin_update = await conn.execute(
                """
                UPDATE finding_decisions SET action = 'reject', comment = 'Admin should not decide'
                WHERE finding_id = $1
                """,
                data["finding_id"],
            )
            assert admin_update.endswith(" 0")
            assert (
                await conn.fetchval(
                    "SELECT comment FROM finding_decisions WHERE finding_id = $1",
                    data["finding_id"],
                )
                == "Confirmed."
            )
            denied_rv = False
            try:
                await conn.execute(
                    "DELETE FROM rule_versions WHERE id = $1", data["rule_version_id"]
                )
            except asyncpg.InsufficientPrivilegeError:
                denied_rv = True
            assert denied_rv
    finally:
        await conn.close()


async def test_worker_role_can_access_work_tables(db, client, make_user, upload_contract):
    data = await _seed_graph(db, make_user, upload_contract)
    conn = await asyncpg.connect(dsn=WORKER_DSN)
    try:
        assert await conn.fetchval("SELECT count(*) FROM findings") == 1
        await conn.execute(
            """
            INSERT INTO llm_calls (run_id, node, model, latency_ms)
            VALUES ($1, 'classify_batch', 'fake', 10)
            """,
            data["run_id"],
        )
    finally:
        await conn.close()
