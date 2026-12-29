import uuid

from app.api.deps import embedding_provider_dep
from app.main import app
from app.providers.base import EmbeddingProviderError


def payload(**overrides):
    data = {
        "clause_type": "liability_cap",
        "title": "Minimum liability cap",
        "preferred_wording": "Aggregate liability capped at no less than 12 months' fees.",
        "unacceptable_wording": "Cap below 12 months' fees, or no liability cap at all.",
        "guidance": "Check carve-outs separately.",
        "severity": "high",
        "is_required": True,
    }
    data.update(overrides)
    return data


async def test_rule_create_version_patch_delete_flow(client, admin_headers, db):
    created = await client.post("/rules", headers=admin_headers, json=payload())
    assert created.status_code == 201, created.text
    rule = created.json()
    rid = rule["id"]
    assert rule["is_active"] is True
    assert rule["current_version"]["version_no"] == 1
    assert rule["current_version"]["embedding_model"] == "fake-embedding-768"
    assert rule["current_version"]["title"] == "Minimum liability cap"

    identical = await client.patch(
        f"/rules/{rid}", headers=admin_headers, json={"title": "Minimum liability cap"}
    )
    assert identical.status_code == 200
    assert identical.json()["current_version"]["version_no"] == 1

    patched = await client.patch(
        f"/rules/{rid}",
        headers=admin_headers,
        json={"title": "Updated liability cap", "severity": "critical"},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["current_version"]["version_no"] == 2
    assert patched.json()["current_version"]["title"] == "Updated liability cap"
    assert patched.json()["current_version"]["severity"] == "critical"

    versions = await client.get(f"/rules/{rid}/versions", headers=admin_headers)
    assert versions.status_code == 200
    by_no = {v["version_no"]: v for v in versions.json()}
    assert set(by_no) == {1, 2}
    assert by_no[1]["title"] == "Minimum liability cap"
    assert by_no[1]["severity"] == "high"
    assert by_no[2]["title"] == "Updated liability cap"

    # old version rows are untouched at the database level
    rows = await db.fetch(
        "SELECT version_no, title FROM rule_versions WHERE rule_id = $1 ORDER BY version_no",
        uuid.UUID(rid),
    )
    assert [(r["version_no"], r["title"]) for r in rows] == [
        (1, "Minimum liability cap"),
        (2, "Updated liability cap"),
    ]

    deleted = await client.delete(f"/rules/{rid}", headers=admin_headers)
    assert deleted.status_code == 204
    assert (await client.get("/rules", headers=admin_headers)).json()["total"] == 0
    inactive = await client.get("/rules?include_inactive=true", headers=admin_headers)
    assert inactive.json()["total"] == 1
    assert inactive.json()["items"][0]["is_active"] is False
    still_readable = await client.get(f"/rules/{rid}", headers=admin_headers)
    assert still_readable.status_code == 200
    versions_after = await client.get(f"/rules/{rid}/versions", headers=admin_headers)
    assert len(versions_after.json()) == 2


async def test_rule_validation_and_duplicate_required(client, admin_headers, reviewer_headers):
    assert (
        await client.post("/rules", headers=reviewer_headers, json=payload())
    ).status_code == 403
    assert (
        await client.post("/rules", headers=admin_headers, json=payload(clause_type="other"))
    ).status_code == 422
    assert (
        await client.post("/rules", headers=admin_headers, json=payload(clause_type="nope"))
    ).status_code == 422
    assert (
        await client.post("/rules", headers=admin_headers, json=payload(severity="unknown"))
    ).status_code == 422
    assert (
        await client.post("/rules", headers=admin_headers, json=payload(severity="critical"))
    ).status_code == 201
    duel = await client.post("/rules", headers=admin_headers, json=payload(title="Second required"))
    assert duel.status_code == 409
    assert duel.json()["error"]["code"] == "duplicate_required_rule"

    # optional rule for the same clause type is allowed
    optional = await client.post(
        "/rules",
        headers=admin_headers,
        json=payload(title="Liability carve-outs", is_required=False),
    )
    assert optional.status_code == 201
    # a required rule on a different type is allowed
    other_type = await client.post(
        "/rules",
        headers=admin_headers,
        json=payload(clause_type="payment_terms", title="Payment terms"),
    )
    assert other_type.status_code == 201


async def test_rule_read_permissions_and_inactive_filter(client, admin_headers, reviewer_headers):
    created = await client.post("/rules", headers=admin_headers, json=payload())
    rid = created.json()["id"]
    assert (await client.get("/rules", headers=reviewer_headers)).status_code == 200
    assert (await client.get(f"/rules/{rid}", headers=reviewer_headers)).status_code == 200
    assert (await client.get(f"/rules/{rid}/versions", headers=reviewer_headers)).status_code == 200
    assert (
        await client.get("/rules?include_inactive=true", headers=reviewer_headers)
    ).status_code == 403
    assert (
        await client.patch(f"/rules/{rid}", headers=reviewer_headers, json={"title": "x"})
    ).status_code == 403
    assert (await client.delete(f"/rules/{rid}", headers=reviewer_headers)).status_code == 403


async def test_rule_embedding_failure_rolls_back(client, admin_headers, db):
    class FailingProvider:
        model_name = "failing-provider"

        async def embed(self, texts):
            raise EmbeddingProviderError("embedding service down")

    app.dependency_overrides[embedding_provider_dep] = lambda: FailingProvider()
    try:
        response = await client.post("/rules", headers=admin_headers, json=payload())
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "embedding_failed"
    assert await db.fetchval("SELECT count(*) FROM rules") == 0
    assert await db.fetchval("SELECT count(*) FROM rule_versions") == 0


async def test_required_flag_patch_conflict(client, admin_headers):
    first = await client.post("/rules", headers=admin_headers, json=payload())
    rid = first.json()["id"]
    second = await client.post(
        "/rules",
        headers=admin_headers,
        json=payload(title="Carve-outs", is_required=False),
    )
    assert second.status_code == 201
    conflict = await client.patch(
        f"/rules/{second.json()['id']}", headers=admin_headers, json={"is_required": True}
    )
    assert conflict.status_code == 409
    ok = await client.patch(
        f"/rules/{first.json()['id']}", headers=admin_headers, json={"is_required": False}
    )
    assert ok.status_code == 200
    assert ok.json()["current_version"]["is_required"] is False
    assert rid
