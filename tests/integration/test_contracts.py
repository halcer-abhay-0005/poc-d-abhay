import uuid

from tests.conftest import REVIEWER_PASSWORD


async def test_admin_upload_and_metadata_flow(client, admin_headers, make_pdf):
    response = await client.post(
        "/contracts",
        headers=admin_headers,
        data={
            "title": "  Nimbus SaaS  ",
            "vendor_name": "Nimbus Analytics",
            "effective_date": "2026-01-01",
            "expiry_date": "2026-12-31",
        },
        files={"file": ("Contract 1.pdf", make_pdf(), "application/pdf")},
    )
    assert response.status_code == 201, response.text
    contract = response.json()
    assert contract["title"] == "Nimbus SaaS"
    assert contract["status"] == "uploaded"
    assert contract["size_bytes"] > 0
    assert len(contract["sha256"]) == 64
    cid = contract["id"]

    listing = await client.get("/contracts", headers=admin_headers)
    assert listing.status_code == 200
    assert listing.json()["total"] == 1
    assert listing.json()["items"][0]["id"] == cid

    detail = await client.get(f"/contracts/{cid}", headers=admin_headers)
    assert detail.status_code == 200

    file_response = await client.get(f"/contracts/{cid}/file", headers=admin_headers)
    assert file_response.status_code == 200
    assert file_response.headers["content-type"].startswith("application/pdf")
    assert file_response.content.startswith(b"%PDF-")

    patched = await client.patch(
        f"/contracts/{cid}",
        headers=admin_headers,
        json={"title": "Renamed Contract", "expiry_date": "2027-06-30"},
    )
    assert patched.status_code == 200
    assert patched.json()["title"] == "Renamed Contract"
    assert patched.json()["expiry_date"] == "2027-06-30"

    rejected_status = await client.patch(
        f"/contracts/{cid}", headers=admin_headers, json={"status": "review_complete"}
    )
    assert rejected_status.status_code == 422
    unknown_field = await client.patch(
        f"/contracts/{cid}", headers=admin_headers, json={"vendor": "x"}
    )
    assert unknown_field.status_code == 422
    bad_dates = await client.patch(
        f"/contracts/{cid}",
        headers=admin_headers,
        json={"effective_date": "2027-07-01"},
    )
    assert bad_dates.status_code == 422


async def test_upload_validation_errors(client, admin_headers, make_pdf):
    async def upload(filename, content, title="T", vendor="V", dates=None):
        data = {"title": title, "vendor_name": vendor}
        if dates:
            data.update(dates)
        return await client.post(
            "/contracts",
            headers=admin_headers,
            data=data,
            files={"file": (filename, content, "application/octet-stream")},
        )

    assert (await upload("a.txt", b"hello")).status_code == 415
    assert (await upload("a.pdf", b"not a pdf")).status_code == 415
    assert (await upload("a.pdf", b"%PDF-" + b"x" * (2 * 1024 * 1024 + 10))).status_code == 413
    assert (await upload("a.pdf", make_pdf(), title="   ")).status_code == 422
    assert (
        await upload(
            "a.pdf",
            make_pdf(),
            dates={"effective_date": "2026-12-31", "expiry_date": "2026-01-01"},
        )
    ).status_code == 422
    assert (
        await upload("a.pdf", make_pdf(), dates={"effective_date": "not-a-date"})
    ).status_code == 422


async def test_reviewer_scope_and_assignment(
    client, admin_headers, reviewer_headers, make_user, make_pdf
):
    second = await make_user("reviewer2@example.test", full_name="Reviewer Two")
    created = await client.post(
        "/contracts",
        headers=admin_headers,
        data={"title": "Assigned Contract", "vendor_name": "Vendor"},
        files={"file": ("c.pdf", make_pdf(), "application/pdf")},
    )
    assert created.status_code == 201
    cid = created.json()["id"]

    # reviewer cannot upload or patch
    forbidden_upload = await client.post(
        "/contracts",
        headers=reviewer_headers,
        data={"title": "Nope", "vendor_name": "Vendor"},
        files={"file": ("c.pdf", make_pdf(), "application/pdf")},
    )
    assert forbidden_upload.status_code == 403
    assert (
        await client.patch(f"/contracts/{cid}", headers=reviewer_headers, json={"title": "x"})
    ).status_code == 403

    # unassigned: list empty, direct read 404, file 404
    listing = await client.get("/contracts", headers=reviewer_headers)
    assert listing.status_code == 200
    assert listing.json()["total"] == 0
    assert (await client.get(f"/contracts/{cid}", headers=reviewer_headers)).status_code == 404
    assert (await client.get(f"/contracts/{cid}/file", headers=reviewer_headers)).status_code == 404

    # assignment validations
    me_admin = await client.get("/auth/me", headers=admin_headers)
    admin_id = me_admin.json()["id"]
    assert (
        await client.put(f"/contracts/{cid}/assignments/{admin_id}", headers=admin_headers)
    ).status_code == 422
    assert (
        await client.put(f"/contracts/{cid}/assignments/{uuid.uuid4()}", headers=admin_headers)
    ).status_code == 404
    assert (
        await client.put(f"/contracts/{uuid.uuid4()}/assignments/{second}", headers=admin_headers)
    ).status_code == 404

    me_reviewer = await client.get("/auth/me", headers=reviewer_headers)
    reviewer_id = me_reviewer.json()["id"]
    assert (
        await client.put(f"/contracts/{cid}/assignments/{reviewer_id}", headers=reviewer_headers)
    ).status_code == 403
    assert (
        await client.put(f"/contracts/{cid}/assignments/{reviewer_id}", headers=admin_headers)
    ).status_code == 204
    assert (
        await client.put(f"/contracts/{cid}/assignments/{reviewer_id}", headers=admin_headers)
    ).status_code == 204

    assignments = await client.get(f"/contracts/{cid}/assignments", headers=admin_headers)
    assert assignments.status_code == 200
    assert {a["reviewer_id"] for a in assignments.json()} == {str(reviewer_id)}

    listing = await client.get("/contracts", headers=reviewer_headers)
    assert listing.json()["total"] == 1
    assert (await client.get(f"/contracts/{cid}", headers=reviewer_headers)).status_code == 200
    assert (await client.get(f"/contracts/{cid}/file", headers=reviewer_headers)).status_code == 200

    # second reviewer still sees nothing
    second_headers = {
        "Authorization": "Bearer "
        + (
            await client.post(
                "/auth/login",
                json={"email": "reviewer2@example.test", "password": REVIEWER_PASSWORD},
            )
        ).json()["access_token"]
    }
    assert (await client.get(f"/contracts/{cid}", headers=second_headers)).status_code == 404

    # unassignment is idempotent and removes visibility
    assert (
        await client.delete(f"/contracts/{cid}/assignments/{reviewer_id}", headers=admin_headers)
    ).status_code == 204
    assert (
        await client.delete(f"/contracts/{cid}/assignments/{reviewer_id}", headers=admin_headers)
    ).status_code == 204
    assert (await client.get(f"/contracts/{cid}", headers=reviewer_headers)).status_code == 404


async def test_list_users_for_assignment_picker(client, admin_headers, reviewer_headers, make_user):
    await make_user("inactive-reviewer@example.test", is_active=False)
    response = await client.get("/users?role=reviewer", headers=admin_headers)
    assert response.status_code == 200
    emails = [u["email"] for u in response.json()["items"]]
    assert "reviewer@example.test" in emails
    assert "inactive-reviewer@example.test" not in emails
    assert (await client.get("/users", headers=reviewer_headers)).status_code == 403


async def test_delete_contract_hard_and_soft(client, admin_headers, db, upload_contract):
    contract = await upload_contract("To Delete", "Vendor")
    cid = contract["id"]
    assert (await client.delete(f"/contracts/{cid}", headers=admin_headers)).status_code == 204
    assert await db.fetchval("SELECT count(*) FROM contracts WHERE id = $1", uuid.UUID(cid)) == 0
    assert (await client.get(f"/contracts/{cid}", headers=admin_headers)).status_code == 404

    contract2 = await upload_contract("Has Run", "Vendor")
    cid2 = uuid.UUID(contract2["id"])
    admin_id = await db.fetchval("SELECT id FROM users WHERE role = 'admin'")
    await db.execute(
        """
        INSERT INTO review_runs (contract_id, run_no, triggered_by, thread_id, graph_version,
                                 llm_model, embedding_model, prompt_version)
        VALUES ($1, 1, $2, $3, 'v1', 'qwen3:8b', 'nomic-embed-text:v1.5', 'v1')
        """,
        cid2,
        admin_id,
        str(cid2),
    )
    assert (await client.delete(f"/contracts/{cid2}", headers=admin_headers)).status_code == 204
    deleted_at = await db.fetchval("SELECT deleted_at FROM contracts WHERE id = $1", cid2)
    assert deleted_at is not None
    assert (await client.get("/contracts", headers=admin_headers)).json()["total"] == 0
    assert (await client.get(f"/contracts/{cid2}", headers=admin_headers)).status_code == 404


async def test_contract_pagination(client, admin_headers, upload_contract):
    for index in range(3):
        await upload_contract(f"Contract {index}", "Vendor")
    page = await client.get("/contracts?limit=2&offset=0", headers=admin_headers)
    assert page.status_code == 200
    body = page.json()
    assert body["total"] == 3
    assert len(body["items"]) == 2
    assert body["limit"] == 2 and body["offset"] == 0
    page2 = await client.get("/contracts?limit=2&offset=2", headers=admin_headers)
    assert len(page2.json()["items"]) == 1
