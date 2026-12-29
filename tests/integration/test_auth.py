import os
import subprocess
import sys

import pytest

from tests.conftest import ADMIN_PASSWORD, REVIEWER_PASSWORD


async def test_register_creates_reviewer_only(client):
    response = await client.post(
        "/auth/register",
        json={
            "email": "New.User@Example.Test",
            "password": "A-long-enough-password-1",
            "full_name": "New User",
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["email"] == "new.user@example.test"
    assert body["role"] == "reviewer"

    login = await client.post(
        "/auth/login",
        json={"email": "new.user@example.test", "password": "A-long-enough-password-1"},
    )
    assert login.status_code == 200
    me = await client.get(
        "/auth/me", headers={"Authorization": f"Bearer {login.json()['access_token']}"}
    )
    assert me.status_code == 200
    assert me.json()["full_name"] == "New User"


async def test_register_rejects_role_field_duplicate_and_weak_password(client):
    payload = {
        "email": "dup@example.test",
        "password": "A-long-enough-password-1",
        "full_name": "Dup",
    }
    assert (
        await client.post("/auth/register", json={**payload, "role": "admin"})
    ).status_code == 422
    assert (await client.post("/auth/register", json=payload)).status_code == 201
    dup = await client.post("/auth/register", json={**payload, "email": "DUP@example.test"})
    assert dup.status_code == 409
    assert dup.json()["error"]["code"] == "email_taken"
    weak = await client.post(
        "/auth/register",
        json={"email": "weak@example.test", "password": "short", "full_name": "Weak"},
    )
    assert weak.status_code == 422
    assert weak.json()["error"]["code"] == "weak_password"


async def test_login_same_error_for_unknown_email_and_wrong_password(client, make_user):
    await make_user("reviewer@example.test")
    wrong_pw = await client.post(
        "/auth/login", json={"email": "reviewer@example.test", "password": "WrongPass12345!"}
    )
    unknown = await client.post(
        "/auth/login", json={"email": "nobody@example.test", "password": "WrongPass12345!"}
    )
    assert wrong_pw.status_code == unknown.status_code == 401
    for response in (wrong_pw, unknown):
        body = response.json()["error"]
        assert body["code"] == "invalid_credentials"
        assert body["message"] == "Invalid email or password."


async def test_login_rate_limit_returns_429_with_retry_after(client, make_user):
    await make_user("reviewer@example.test")
    for _ in range(3):
        response = await client.post(
            "/auth/login", json={"email": "reviewer@example.test", "password": "BadPass12345!"}
        )
        assert response.status_code == 401
    blocked = await client.post(
        "/auth/login",
        json={"email": "reviewer@example.test", "password": "ReviewerPass12345!"},
    )
    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "rate_limited"
    assert int(blocked.headers["Retry-After"]) >= 1


async def test_inactive_user_cannot_login(client, make_user):
    await make_user("inactive@example.test", is_active=False)
    response = await client.post(
        "/auth/login", json={"email": "inactive@example.test", "password": REVIEWER_PASSWORD}
    )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_credentials"


async def test_me_requires_valid_token(client, reviewer_headers):
    assert (await client.get("/auth/me")).status_code == 401
    assert (
        await client.get("/auth/me", headers={"Authorization": "Bearer not-a-token"})
    ).status_code == 401
    ok = await client.get("/auth/me", headers=reviewer_headers)
    assert ok.status_code == 200
    assert ok.json()["role"] == "reviewer"


@pytest.mark.integration
async def test_admin_seed_cli_is_idempotent(client, db):
    env = dict(os.environ)
    env["MIGRATION_DATABASE_URL"] = os.environ["MIGRATION_DATABASE_URL"]
    cmd = [
        sys.executable,
        "-m",
        "app.cli.seed_admin",
        "--email",
        "seed-admin@example.test",
        "--password",
        ADMIN_PASSWORD,
        "--full-name",
        "Seed Admin",
    ]
    first = subprocess.run(cmd, env=env, capture_output=True, text=True)
    second = subprocess.run(cmd, env=env, capture_output=True, text=True)
    assert first.returncode == 0, first.stderr
    assert second.returncode == 0, second.stderr
    count = await db.fetchval("SELECT count(*) FROM users WHERE role = 'admin'")
    assert count == 1
    login = await client.post(
        "/auth/login", json={"email": "seed-admin@example.test", "password": ADMIN_PASSWORD}
    )
    assert login.status_code == 200
