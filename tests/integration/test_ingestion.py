import uuid
from pathlib import Path

from sqlalchemy import func, select

from app.db.models import Clause, ClauseChunk, Contract
from app.providers.fake import FakeEmbeddingProvider
from app.services.ingestion import IngestionError, ingest_contract
from app.services.storage import get_storage


async def _upload_file(client, admin_headers, path: Path, mime: str, title: str):
    response = await client.post(
        "/contracts",
        headers=admin_headers,
        data={"title": title, "vendor_name": "Vendor"},
        files={"file": (path.name, path.read_bytes(), mime)},
    )
    assert response.status_code == 201, response.text
    return uuid.UUID(response.json()["id"])


async def test_ingest_pdf_contract_clauses_chunks_and_cache(
    client, admin_headers, worker_core, settings, tmp_path, sample_path
):
    _, factory = worker_core
    pdf = sample_path / "contracts" / "C-01_nimbus_analytics_saas.pdf"
    cid = await _upload_file(client, admin_headers, pdf, "application/pdf", "C-01")
    provider = FakeEmbeddingProvider()
    async with factory() as session:
        contract = await session.get(Contract, cid)
        result = await ingest_contract(session, contract, get_storage(settings), settings, provider)
        await session.commit()
        assert result.cached is False
        assert result.page_count == 9
        assert result.clauses == 27
        assert result.chunks >= 27
        clauses = list(
            (
                await session.execute(
                    select(Clause).where(Clause.contract_id == cid).order_by(Clause.clause_index)
                )
            ).scalars()
        )
        assert len(clauses) == 27
        assert clauses[0].section_label is not None
        assert clauses[0].page_start == 1
        assert clauses[-1].page_start == 9
        assert all(c.char_end > c.char_start for c in clauses)
        chunks = list(
            (
                await session.execute(select(ClauseChunk).where(ClauseChunk.contract_id == cid))
            ).scalars()
        )
        assert all(len(c.embedding) == 768 for c in chunks)
        assert all(c.embedding_model == "fake-embedding-768" for c in chunks)
        contract = await session.get(Contract, cid)
        assert contract.page_count == 9

        # cached second call does not re-embed
        calls_before = len(provider.calls)
        cached = await ingest_contract(session, contract, get_storage(settings), settings, provider)
        assert cached.cached is True
        assert len(provider.calls) == calls_before
        await session.commit()


async def test_ingest_long_contract_clause_coverage(
    client, admin_headers, worker_core, settings, sample_path
):
    _, factory = worker_core
    pdf = sample_path / "contracts" / "C-09_northstar_enterprise_msa_long.pdf"
    cid = await _upload_file(client, admin_headers, pdf, "application/pdf", "C-09")
    provider = FakeEmbeddingProvider()

    async with factory() as session:
        contract = await session.get(Contract, cid)
        result = await ingest_contract(session, contract, get_storage(settings), settings, provider)
        await session.commit()
        assert result.page_count == 55
        assert result.clauses == 165
        clause_count = await session.scalar(
            select(func.count()).select_from(Clause).where(Clause.contract_id == cid)
        )
        assert clause_count == 165


async def test_ingest_missing_file_raises(client, admin_headers, worker_core, settings):
    _, factory = worker_core
    cid = uuid.UUID(
        (
            await client.post(
                "/contracts",
                headers=admin_headers,
                data={"title": "Missing file", "vendor_name": "Vendor"},
                files={"file": ("c.pdf", b"%PDF-1.4\nx", "application/pdf")},
            )
        ).json()["id"]
    )

    storage = get_storage(settings)
    async with factory() as session:
        contract = await session.get(Contract, cid)
        storage.delete(contract.storage_key)
        try:
            await ingest_contract(session, contract, storage, settings, FakeEmbeddingProvider())
            raise AssertionError("expected IngestionError")
        except IngestionError as exc:
            assert exc.code == "file_missing"
