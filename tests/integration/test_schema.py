import uuid

import asyncpg
import pytest


async def test_clause_types_are_seeded(db):
    rows = await db.fetch("SELECT code FROM clause_types ORDER BY sort_order")
    assert [r["code"] for r in rows] == [
        "liability_cap",
        "payment_terms",
        "termination",
        "confidentiality",
        "data_protection",
        "renewal",
        "other",
    ]


async def test_one_active_run_per_contract(db, client, admin_headers, upload_contract):
    contract = await upload_contract("Run Constraint", "Vendor")
    cid = uuid.UUID(contract["id"])
    admin_id = await db.fetchval("SELECT id FROM users WHERE role = 'admin'")
    insert = """
        INSERT INTO review_runs (contract_id, run_no, triggered_by, thread_id, graph_version,
                                 llm_model, embedding_model, prompt_version, status)
        VALUES ($1, $2, $3, $4, 'v1', 'fake', 'fake', 'v1', $5)
    """
    await db.execute(insert, cid, 1, admin_id, "t1", "queued")
    with pytest.raises(asyncpg.UniqueViolationError):
        await db.execute(insert, cid, 2, admin_id, "t2", "running")
    # terminal run does not block a new active run
    await db.execute("UPDATE review_runs SET status = 'completed' WHERE thread_id = 't1'")
    await db.execute(insert, cid, 2, admin_id, "t3", "queued")


async def test_finding_constraints_and_dedupe(db, client, admin_headers, upload_contract):
    contract = await upload_contract("Finding Constraints", "Vendor")
    other = await upload_contract("Other Contract", "Vendor")
    cid = uuid.UUID(contract["id"])
    other_cid = uuid.UUID(other["id"])
    admin_id = await db.fetchval("SELECT id FROM users WHERE role = 'admin'")
    rule_id = await db.fetchval("INSERT INTO rules (created_by) VALUES ($1) RETURNING id", admin_id)
    vec = "[" + ",".join(["0.01"] * 768) + "]"
    rv1 = await db.fetchval(
        """
        INSERT INTO rule_versions (rule_id, version_no, clause_type, title, preferred_wording,
                                   unacceptable_wording, severity, embedding, embedding_model, created_by)
        VALUES ($1, 1, 'liability_cap', 'Cap', '12m', 'No cap', 'high', $2::vector, 'fake', $3)
        RETURNING id
        """,
        rule_id,
        vec,
        admin_id,
    )
    rv2 = await db.fetchval(
        """
        INSERT INTO rule_versions (rule_id, version_no, clause_type, title, preferred_wording,
                                   unacceptable_wording, severity, embedding, embedding_model, created_by)
        VALUES ($1, 2, 'liability_cap', 'Cap v2', '12m', 'No cap', 'high', $2::vector, 'fake', $3)
        RETURNING id
        """,
        rule_id,
        vec,
        admin_id,
    )
    run_id = await db.fetchval(
        """
        INSERT INTO review_runs (contract_id, run_no, triggered_by, thread_id, graph_version,
                                 llm_model, embedding_model, prompt_version)
        VALUES ($1, 1, $2, 'thread-constraints', 'v1', 'fake', 'fake', 'v1') RETURNING id
        """,
        cid,
        admin_id,
    )
    await db.execute(
        "INSERT INTO run_rule_snapshots (run_id, rule_id, rule_version_id) VALUES ($1, $2, $3)",
        run_id,
        rule_id,
        rv1,
    )
    clause_id = await db.fetchval(
        """
        INSERT INTO clauses (contract_id, clause_index, text, page_start, page_end, char_start, char_end)
        VALUES ($1, 0, 'Liability is capped.', 1, 1, 0, 19) RETURNING id
        """,
        cid,
    )
    other_clause_id = await db.fetchval(
        """
        INSERT INTO clauses (contract_id, clause_index, text, page_start, page_end, char_start, char_end)
        VALUES ($1, 0, 'Other clause.', 1, 1, 0, 13) RETURNING id
        """,
        other_cid,
    )

    # finding cannot cite a rule version not pinned in the run snapshot
    with pytest.raises(asyncpg.ForeignKeyViolationError):
        await db.execute(
            """
            INSERT INTO findings (run_id, contract_id, rule_version_id, clause_id, finding_type,
                                  risk_level, reason, quote, quote_char_start, quote_char_end,
                                  page_start, page_end)
            VALUES ($1, $2, $3, $4, 'clause_risk', 'high', 'r', 'Liability is capped.',
                    0, 19, 1, 1)
            """,
            run_id,
            cid,
            rv2,
            clause_id,
        )

    # finding cannot cite another contract's clause
    with pytest.raises(asyncpg.ForeignKeyViolationError):
        await db.execute(
            """
            INSERT INTO findings (run_id, contract_id, rule_version_id, clause_id, finding_type,
                                  risk_level, reason, quote, quote_char_start, quote_char_end,
                                  page_start, page_end)
            VALUES ($1, $2, $3, $4, 'clause_risk', 'high', 'r', 'Other clause.', 0, 13, 1, 1)
            """,
            run_id,
            cid,
            rv1,
            other_clause_id,
        )

    # quoted finding needs both offsets and valid page
    with pytest.raises(asyncpg.CheckViolationError):
        await db.execute(
            """
            INSERT INTO findings (run_id, contract_id, rule_version_id, clause_id, finding_type,
                                  risk_level, reason, quote, page_start, page_end)
            VALUES ($1, $2, $3, $4, 'clause_risk', 'high', 'r', 'Liability is capped.', 1, 1)
            """,
            run_id,
            cid,
            rv1,
            clause_id,
        )

    # unquoted clause risk must be manual and unknown
    with pytest.raises(asyncpg.CheckViolationError):
        await db.execute(
            """
            INSERT INTO findings (run_id, contract_id, rule_version_id, clause_id, finding_type,
                                  risk_level, reason, page_start, page_end)
            VALUES ($1, $2, $3, $4, 'clause_risk', 'high', 'r', 1, 1)
            """,
            run_id,
            cid,
            rv1,
            clause_id,
        )

    # valid manual-check finding inserts, and duplicate is rejected by dedupe index
    manual_insert = """
        INSERT INTO findings (run_id, contract_id, rule_version_id, clause_id, finding_type,
                              risk_level, reason, page_start, page_end, needs_manual_review)
        VALUES ($1, $2, $3, $4, 'clause_risk', 'unknown', 'quote not verified', 1, 1, true)
    """
    await db.execute(manual_insert, run_id, cid, rv1, clause_id)
    with pytest.raises(asyncpg.UniqueViolationError):
        await db.execute(manual_insert, run_id, cid, rv1, clause_id)

    # missing-clause finding requires no clause/quote/page and a known risk
    missing_rule_id = await db.fetchval(
        "INSERT INTO rules (created_by) VALUES ($1) RETURNING id", admin_id
    )
    rv_missing = await db.fetchval(
        """
        INSERT INTO rule_versions (rule_id, version_no, clause_type, title, preferred_wording,
                                   unacceptable_wording, severity, is_required, embedding,
                                   embedding_model, created_by)
        VALUES ($1, 1, 'data_protection', 'DP', 'privacy', 'none', 'critical', true,
                $2::vector, 'fake', $3) RETURNING id
        """,
        missing_rule_id,
        vec,
        admin_id,
    )
    await db.execute(
        "INSERT INTO run_rule_snapshots (run_id, rule_id, rule_version_id) VALUES ($1, $2, $3)",
        run_id,
        missing_rule_id,
        rv_missing,
    )
    with pytest.raises(asyncpg.CheckViolationError):
        await db.execute(
            """
            INSERT INTO findings (run_id, contract_id, rule_version_id, finding_type, risk_level,
                                  reason)
            VALUES ($1, $2, $3, 'missing_clause', 'unknown', 'missing')
            """,
            run_id,
            cid,
            rv_missing,
        )
    missing_insert = """
        INSERT INTO findings (run_id, contract_id, rule_version_id, finding_type, risk_level, reason)
        VALUES ($1, $2, $3, 'missing_clause', 'critical', 'Required clause not found.')
    """
    await db.execute(missing_insert, run_id, cid, rv_missing)
    with pytest.raises(asyncpg.UniqueViolationError):
        await db.execute(missing_insert, run_id, cid, rv_missing)


async def test_cascade_delete_removes_children_and_vectors(
    db, client, admin_headers, upload_contract
):
    contract = await upload_contract("Cascade", "Vendor")
    cid = uuid.UUID(contract["id"])
    clause_id = await db.fetchval(
        """
        INSERT INTO clauses (contract_id, clause_index, text, page_start, page_end, char_start, char_end)
        VALUES ($1, 0, 'Clause text.', 1, 1, 0, 12) RETURNING id
        """,
        cid,
    )
    vec = "[" + ",".join(["0.01"] * 768) + "]"
    await db.execute(
        """
        INSERT INTO clause_chunks (clause_id, contract_id, chunk_index, text, page_start, page_end,
                                   char_start, char_end, token_count, embedding, embedding_model)
        VALUES ($1, $2, 0, 'Clause text.', 1, 1, 0, 12, 3, $3::vector, 'fake')
        """,
        clause_id,
        cid,
        vec,
    )
    await db.execute("DELETE FROM contracts WHERE id = $1", cid)
    assert await db.fetchval("SELECT count(*) FROM clauses") == 0
    assert await db.fetchval("SELECT count(*) FROM clause_chunks") == 0


async def test_rule_change_does_not_alter_old_snapshot(db, client, admin_headers, upload_contract):
    created = await client.post(
        "/rules",
        headers=admin_headers,
        json={
            "clause_type": "liability_cap",
            "title": "Cap v1",
            "preferred_wording": "12 months fees",
            "unacceptable_wording": "No cap",
            "severity": "high",
            "is_required": True,
        },
    )
    assert created.status_code == 201
    rule_id = created.json()["id"]
    v1 = created.json()["current_version"]["id"]
    contract = await upload_contract("Versioned", "Vendor")
    cid = uuid.UUID(contract["id"])
    admin_id = await db.fetchval("SELECT id FROM users WHERE role = 'admin'")
    run_id = await db.fetchval(
        """
        INSERT INTO review_runs (contract_id, run_no, triggered_by, thread_id, graph_version,
                                 llm_model, embedding_model, prompt_version)
        VALUES ($1, 1, $2, 'thread-version', 'v1', 'fake', 'fake', 'v1') RETURNING id
        """,
        cid,
        admin_id,
    )
    await db.execute(
        "INSERT INTO run_rule_snapshots (run_id, rule_id, rule_version_id) VALUES ($1, $2, $3)",
        run_id,
        uuid.UUID(rule_id),
        uuid.UUID(v1),
    )
    patched = await client.patch(
        f"/rules/{rule_id}", headers=admin_headers, json={"title": "Cap v2"}
    )
    assert patched.status_code == 200
    assert patched.json()["current_version"]["version_no"] == 2
    snapshot_version = await db.fetchval(
        "SELECT rule_version_id FROM run_rule_snapshots WHERE run_id = $1", run_id
    )
    assert str(snapshot_version) == v1
    old_title = await db.fetchval("SELECT title FROM rule_versions WHERE id = $1", snapshot_version)
    assert old_title == "Cap v1"
