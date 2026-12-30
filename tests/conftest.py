import asyncio
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import asyncpg
import pytest
from httpx import ASGITransport, AsyncClient

TEST_DB = os.environ.get("TEST_DB_NAME", "project_d_test")
OWNER_PASS = "change-me-local-db-admin-password"
API_PASS = "change-me-local-app-api-password"
WORKER_PASS = "change-me-local-app-worker-password"
TEST_OWNER_URL = f"postgresql+asyncpg://project_d_admin:{OWNER_PASS}@localhost:5432/{TEST_DB}"
TEST_APP_URL = f"postgresql+asyncpg://app_api:{API_PASS}@localhost:5432/{TEST_DB}"
TEST_WORKER_URL = f"postgresql+asyncpg://app_worker:{WORKER_PASS}@localhost:5432/{TEST_DB}"
OWNER_DSN = f"postgresql://project_d_admin:{OWNER_PASS}@localhost:5432/{TEST_DB}"
API_DSN = f"postgresql://app_api:{API_PASS}@localhost:5432/{TEST_DB}"
WORKER_DSN = f"postgresql://app_worker:{WORKER_PASS}@localhost:5432/{TEST_DB}"
UPLOAD_TMP = tempfile.mkdtemp(prefix="project-d-test-uploads-")

os.environ.update(
    {
        "APP_DATABASE_URL": TEST_APP_URL,
        "WORKER_DATABASE_URL": TEST_WORKER_URL,
        "MIGRATION_DATABASE_URL": TEST_OWNER_URL,
        "EMBEDDING_PROVIDER": "fake",
        "LLM_PROVIDER": "fake",
        "OLLAMA_CHAT_MODEL": "fake-chat",
        "OLLAMA_EMBED_MODEL": "fake-embedding-768",
        "RETRIEVAL_MODE": "hybrid",
        "RETRIEVAL_THRESHOLD": "0.35",
        "UPLOAD_DIR": UPLOAD_TMP,
        "MAX_UPLOAD_MB": "2",
        "JWT_SECRET": "test-secret-that-is-long-enough-for-tests",
        "JWT_EXPIRES_MINUTES": "30",
        "LOGIN_RATE_LIMIT_EMAIL": "3",
        "LOGIN_RATE_LIMIT_IP": "50",
        "LOGIN_RATE_WINDOW_MINUTES": "15",
        "LOG_LEVEL": "WARNING",
        "LANGSMITH_TRACING": "false",
    }
)


def _recreate_database() -> None:
    async def run() -> None:
        conn = await asyncpg.connect(
            host="localhost",
            port=5432,
            user="project_d_admin",
            password=OWNER_PASS,
            database="postgres",
        )
        try:
            await conn.execute(f'DROP DATABASE IF EXISTS "{TEST_DB}" WITH (FORCE)')
            await conn.execute(f'CREATE DATABASE "{TEST_DB}"')
        finally:
            await conn.close()

    asyncio.run(run())
    env = dict(os.environ)
    env["MIGRATION_DATABASE_URL"] = TEST_OWNER_URL
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        env=env,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"alembic upgrade failed:\n{result.stdout}\n{result.stderr}")


_recreate_database()

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.db.session import dispose_engine  # noqa: E402
from app.main import app  # noqa: E402
from app.security.passwords import hash_password  # noqa: E402

ADMIN_PASSWORD = "AdminPass12345!"
REVIEWER_PASSWORD = "ReviewerPass12345!"


@pytest.fixture(scope="session")
def password_hashes():
    return {
        "admin": hash_password(ADMIN_PASSWORD),
        "reviewer": hash_password(REVIEWER_PASSWORD),
    }


@pytest.fixture(autouse=True)
async def reset_state():
    conn = await asyncpg.connect(dsn=OWNER_DSN)
    try:
        await conn.execute("TRUNCATE TABLE users, login_attempts RESTART IDENTITY CASCADE")
    finally:
        await conn.close()
    root = Path(UPLOAD_TMP)
    for child in root.iterdir():
        if child.is_dir():
            shutil.rmtree(child)
        else:
            child.unlink()
    yield
    await dispose_engine()


@pytest.fixture
async def db():
    conn = await asyncpg.connect(dsn=OWNER_DSN)
    yield conn
    await conn.close()


@pytest.fixture
async def client():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


@pytest.fixture
async def make_user(db, password_hashes):
    async def _make(
        email: str,
        role: str = "reviewer",
        full_name: str = "Test User",
        is_active: bool = True,
    ):
        password_hash = password_hashes["admin" if role == "admin" else "reviewer"]
        return await db.fetchval(
            """
            INSERT INTO users (email, password_hash, full_name, role, is_active)
            VALUES ($1, $2, $3, $4, $5)
            RETURNING id
            """,
            email.lower(),
            password_hash,
            full_name,
            role,
            is_active,
        )

    return _make


async def _login(client: AsyncClient, email: str, password: str) -> dict[str, str]:
    response = await client.post("/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    token = response.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
async def admin_headers(client, make_user):
    await make_user("admin@example.test", role="admin", full_name="Admin")
    return await _login(client, "admin@example.test", ADMIN_PASSWORD)


@pytest.fixture
async def reviewer_headers(client, make_user):
    await make_user("reviewer@example.test", role="reviewer", full_name="Reviewer One")
    return await _login(client, "reviewer@example.test", REVIEWER_PASSWORD)


@pytest.fixture
def make_pdf():
    def _make(text: str = "Contract body text.") -> bytes:
        return f"%PDF-1.4\n1 0 obj\n<< /Length {len(text)} >>\nstream\n{text}\nendstream\nendobj\n%%EOF".encode()

    return _make


@pytest.fixture
def make_docx():
    import io
    import zipfile

    def _make() -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("[Content_Types].xml", "<Types/>")
            zf.writestr("word/document.xml", "<w:document/>")
        return buf.getvalue()

    return _make


@pytest.fixture
async def upload_contract(client, admin_headers, make_pdf):
    async def _upload(title: str = "Test Contract", vendor: str = "Vendor Co"):
        response = await client.post(
            "/contracts",
            headers=admin_headers,
            data={"title": title, "vendor_name": vendor},
            files={"file": ("contract.pdf", make_pdf(), "application/pdf")},
        )
        assert response.status_code == 201, response.text
        return response.json()

    return _upload


@pytest.fixture
def settings():
    return get_settings()


@pytest.fixture
async def owner_core():
    engine = create_async_engine(TEST_OWNER_URL)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield engine, factory
    await engine.dispose()


@pytest.fixture
async def worker_core():
    engine = create_async_engine(TEST_WORKER_URL)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield engine, factory
    await engine.dispose()


@pytest.fixture
def sample_path():
    return Path(__file__).resolve().parents[1] / "sample_data"
