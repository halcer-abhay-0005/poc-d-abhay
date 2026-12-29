import uuid

RULE_PAYLOAD = {
    "clause_type": "liability_cap",
    "title": "Minimum liability cap",
    "preferred_wording": "Aggregate liability capped at no less than 12 months' fees.",
    "unacceptable_wording": "Cap below 12 months' fees.",
    "severity": "high",
    "is_required": True,
}


async def _setup_contract_with_assignment(client, admin_headers, reviewer_headers, make_pdf):
    rule = await client.post("/rules", headers=admin_headers, json=RULE_PAYLOAD)
    assert rule.status_code == 201, rule.text
    contract = await client.post(
        "/contracts",
        headers=admin_headers,
        data={"title": "Reviewable", "vendor_name": "Vendor"},
        files={"file": ("contract.pdf", make_pdf(), "application/pdf")},
    )
    assert contract.status_code == 201
    cid = contract.json()["id"]
    me = await client.get("/auth/me", headers=reviewer_headers)
    reviewer_id = me.json()["id"]
    assign = await client.put(f"/contracts/{cid}/assignments/{reviewer_id}", headers=admin_headers)
    assert assign.status_code == 204
    return cid, reviewer_id, rule.json()


async def test_start_review_requires_rules_reviewer_and_no_active_run(
    client, admin_headers, reviewer_headers, make_user, make_pdf
):
    contract = await client.post(
        "/contracts",
        headers=admin_headers,
        data={"title": "Needs checks", "vendor_name": "Vendor"},
        files={"file": ("c.pdf", make_pdf(), "application/pdf")},
    )
    cid = contract.json()["id"]
    # no reviewer assigned
    rule = await client.post("/rules", headers=admin_headers, json=RULE_PAYLOAD)
    assert rule.status_code == 201
    no_reviewer = await client.post(f"/contracts/{cid}/review", headers=admin_headers)
    assert no_reviewer.status_code == 409
    assert no_reviewer.json()["error"]["code"] == "no_active_reviewer"

    reviewer_id = (await client.get("/auth/me", headers=reviewer_headers)).json()["id"]
    await client.put(f"/contracts/{cid}/assignments/{reviewer_id}", headers=admin_headers)

    # no rules active
    rid = rule.json()["id"]
    assert (await client.delete(f"/rules/{rid}", headers=admin_headers)).status_code == 204
    no_rule = await client.post(f"/contracts/{cid}/review", headers=admin_headers)
    assert no_rule.status_code == 409
    assert no_rule.json()["error"]["code"] == "no_active_rule"

    # restore a rule and start as the assigned reviewer
    assert (
        await client.post("/rules", headers=admin_headers, json=RULE_PAYLOAD)
    ).status_code == 201
    started = await client.post(f"/contracts/{cid}/review", headers=reviewer_headers)
    assert started.status_code == 202, started.text
    body = started.json()
    assert body["status"] == "queued"
    assert body["status_url"] == f"/runs/{body['run_id']}"
    assert started.headers["Location"] == body["status_url"]
    assert (await client.get(f"/contracts/{cid}", headers=admin_headers)).json()[
        "status"
    ] == "in_review"

    conflict = await client.post(f"/contracts/{cid}/review", headers=admin_headers)
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "run_already_active"


async def test_review_authorization_and_cancel(
    client, admin_headers, reviewer_headers, make_user, make_pdf
):
    cid, reviewer_id, _ = await _setup_contract_with_assignment(
        client, admin_headers, reviewer_headers, make_pdf
    )
    unassigned = await make_user("other@example.test", full_name="Other")
    from tests.conftest import REVIEWER_PASSWORD

    token = (
        await client.post(
            "/auth/login", json={"email": "other@example.test", "password": REVIEWER_PASSWORD}
        )
    ).json()["access_token"]
    other_headers = {"Authorization": f"Bearer {token}"}
    assert (await client.post(f"/contracts/{cid}/review", headers=other_headers)).status_code == 404

    started = await client.post(f"/contracts/{cid}/review", headers=admin_headers)
    run_id = started.json()["run_id"]
    assert (await client.get(f"/runs/{run_id}", headers=other_headers)).status_code == 404
    other_runs = await client.get(f"/contracts/{cid}/runs", headers=other_headers)
    assert other_runs.status_code == 404
    assert (await client.get("/runs/not-a-uuid", headers=admin_headers)).status_code == 422

    listed = await client.get(f"/contracts/{cid}/runs", headers=admin_headers)
    assert listed.status_code == 200
    assert listed.json()["total"] == 1
    assert listed.json()["items"][0]["status"] == "queued"

    assert (
        await client.post(f"/runs/{run_id}/cancel", headers=reviewer_headers)
    ).status_code == 403
    cancelled = await client.post(f"/runs/{run_id}/cancel", headers=admin_headers)
    assert cancelled.status_code == 202
    assert cancelled.json()["status"] == "cancelled"
    assert (await client.get(f"/contracts/{cid}", headers=admin_headers)).json()[
        "status"
    ] == "uploaded"
    again = await client.post(f"/runs/{run_id}/cancel", headers=admin_headers)
    assert again.status_code == 409


async def test_run_snapshot_pins_rule_version(
    client, admin_headers, reviewer_headers, db, make_pdf
):
    cid, _, rule = await _setup_contract_with_assignment(
        client, admin_headers, reviewer_headers, make_pdf
    )
    started = await client.post(f"/contracts/{cid}/review", headers=admin_headers)
    run_id = uuid.UUID(started.json()["run_id"])
    snapshot_v1 = await db.fetchval(
        "SELECT rule_version_id FROM run_rule_snapshots WHERE run_id = $1", run_id
    )
    assert str(snapshot_v1) == rule["current_version"]["id"]

    patched = await client.patch(
        f"/rules/{rule['id']}", headers=admin_headers, json={"title": "Cap v2"}
    )
    assert patched.status_code == 200
    assert patched.json()["current_version"]["version_no"] == 2
    assert (
        await db.fetchval(
            "SELECT rule_version_id FROM run_rule_snapshots WHERE run_id = $1", run_id
        )
        == snapshot_v1
    )

    # a later run pins the new version
    await client.post(f"/runs/{run_id}/cancel", headers=admin_headers)
    started2 = await client.post(f"/contracts/{cid}/review", headers=admin_headers)
    run2 = uuid.UUID(started2.json()["run_id"])
    snapshot_v2 = await db.fetchval(
        "SELECT rule_version_id FROM run_rule_snapshots WHERE run_id = $1", run2
    )
    assert str(snapshot_v2) == patched.json()["current_version"]["id"]
    assert snapshot_v2 != snapshot_v1
