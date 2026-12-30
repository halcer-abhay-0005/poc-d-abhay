import math
import uuid

from langchain_core.documents import Document

from app.retrieval.retrievers import (
    ContractChunkRetriever,
    SnapshotRuleRetriever,
    retrieve_rule_candidates,
)

DIM = 768


def _vector(first: float, second: float = 0.0) -> list[float]:
    vector = [0.0] * DIM
    vector[0] = first
    vector[1] = second
    return vector


def _unit(vector: list[float]) -> str:
    norm = math.sqrt(sum(value * value for value in vector)) or 1.0
    return "[" + ",".join(str(value / norm) for value in vector) + "]"


async def _seed_retrieval_rows(db, admin_headers, upload_contract):
    contract = await upload_contract("Retrieval Contract", "Vendor")
    cid = uuid.UUID(contract["id"])
    admin_id = await db.fetchval("SELECT id FROM users WHERE role = 'admin'")
    close = _unit(_vector(1.0, 0.0))
    mid = _unit(_vector(0.8, 0.6))
    far = _unit(_vector(0.0, 1.0))

    async def insert_rule(key: str, clause_type: str, embedding: str, model: str) -> tuple[uuid.UUID, uuid.UUID]:
        rule_id = await db.fetchval("INSERT INTO rules (created_by) VALUES ($1) RETURNING id", admin_id)
        version_id = await db.fetchval(
            """
            INSERT INTO rule_versions (rule_id, version_no, clause_type, title, preferred_wording,
                                       unacceptable_wording, severity, embedding, embedding_model, created_by)
            VALUES ($1, 1, $2, $3, 'preferred', 'unacceptable', 'high', $4::vector, $5, $6)
            RETURNING id
            """,
            rule_id,
            clause_type,
            f"Rule {key}",
            embedding,
            model,
            admin_id,
        )
        await db.execute("UPDATE rules SET current_version_id = $1 WHERE id = $2", version_id, rule_id)
        return rule_id, version_id

    r1_id, r1_v = await insert_rule("close-liability", "liability_cap", close, "test-emb")
    r2_id, r2_v = await insert_rule("mid-payment", "payment_terms", mid, "test-emb")
    r3_id, r3_v = await insert_rule("far-liability", "liability_cap", far, "test-emb")
    r4_id, r4_v = await insert_rule("wrong-model", "liability_cap", close, "other-emb")
    r5_id, r5_v = await insert_rule("not-in-snapshot", "liability_cap", close, "test-emb")

    run_id = await db.fetchval(
        """
        INSERT INTO review_runs (contract_id, run_no, triggered_by, thread_id, graph_version,
                                 llm_model, embedding_model, prompt_version)
        VALUES ($1, 1, $2, $3, 'v1', 'fake-chat', 'test-emb', 'v1') RETURNING id
        """,
        cid,
        admin_id,
        f"thread-{cid}",
    )
    for rule_id, version_id in ((r1_id, r1_v), (r2_id, r2_v), (r3_id, r3_v)):
        await db.execute(
            "INSERT INTO run_rule_snapshots (run_id, rule_id, rule_version_id) VALUES ($1, $2, $3)",
            run_id,
            rule_id,
            version_id,
        )
    return {
        "cid": cid,
        "run_id": run_id,
        "admin_id": admin_id,
        "ids": {
            "r1": r1_v,
            "r2": r2_v,
            "r3": r3_v,
            "r4": r4_v,
            "r5": r5_v,
        },
        "close": close,
        "mid": mid,
        "far": far,
    }


async def test_vector_only_and_hybrid_rule_retrieval_respect_snapshot_and_threshold(db, owner_core, admin_headers, upload_contract):
    data = await _seed_retrieval_rows(db, admin_headers, upload_contract)
    _, owner_factory = owner_core
    query = _vector(1.0, 0.0)
    async with owner_factory() as session:
        vector_only = await retrieve_rule_candidates(
            session,
            run_id=data["run_id"],
            clause_type="liability_cap",
            query_embedding=query,
            embedding_model="test-emb",
            mode="vector_only",
            threshold=0.5,
            top_k=5,
        )
        assert {str(c.rule_version_id) for c in vector_only} == {
            str(data["ids"]["r1"]),
            str(data["ids"]["r2"]),
        }
        strict = await retrieve_rule_candidates(
            session,
            run_id=data["run_id"],
            clause_type="liability_cap",
            query_embedding=query,
            embedding_model="test-emb",
            mode="vector_only",
            threshold=0.9,
            top_k=5,
        )
        assert {str(c.rule_version_id) for c in strict} == {str(data["ids"]["r1"])}

        hybrid = await retrieve_rule_candidates(
            session,
            run_id=data["run_id"],
            clause_type="liability_cap",
            query_embedding=query,
            embedding_model="test-emb",
            mode="hybrid",
            threshold=0.5,
            top_k=5,
        )
        assert {str(c.rule_version_id) for c in hybrid} == {
            str(data["ids"]["r1"]),
            str(data["ids"]["r2"]),
            str(data["ids"]["r3"]),
        }
        hybrid_strict = await retrieve_rule_candidates(
            session,
            run_id=data["run_id"],
            clause_type="liability_cap",
            query_embedding=query,
            embedding_model="test-emb",
            mode="hybrid",
            threshold=0.9,
            top_k=5,
        )
        # exact clause-type match is included regardless of similarity
        assert {str(c.rule_version_id) for c in hybrid_strict} == {
            str(data["ids"]["r1"]),
            str(data["ids"]["r3"]),
        }
        # wrong embedding model and non-snapshot rules never appear
        all_ids = {str(c.rule_version_id) for c in hybrid + vector_only}
        assert str(data["ids"]["r4"]) not in all_ids
        assert str(data["ids"]["r5"]) not in all_ids


async def test_snapshot_rule_retriever_langchain_interface(db, owner_core, admin_headers, upload_contract):
    data = await _seed_retrieval_rows(db, admin_headers, upload_contract)
    _, owner_factory = owner_core
    async with owner_factory() as session:
        retriever = SnapshotRuleRetriever(
            session=session,
            run_id=data["run_id"],
            clause_type="liability_cap",
            query_embedding=_vector(1.0, 0.0),
            embedding_model="test-emb",
            mode="hybrid",
            threshold=0.5,
            top_k=5,
        )
        docs = await retriever.ainvoke("liability clause")
    assert len(docs) == 3
    assert all(isinstance(doc, Document) for doc in docs)
    metadata = [doc.metadata for doc in docs]
    assert all("rule_version_id" in item and "clause_type" in item for item in metadata)
    assert {item["rule_version_id"] for item in metadata} == {
        str(data["ids"]["r1"]),
        str(data["ids"]["r2"]),
        str(data["ids"]["r3"]),
    }


async def test_contract_chunk_retriever_filters_deleted_contracts(db, owner_core, admin_headers, upload_contract):
    contract = await upload_contract("Chunk Retrieval", "Vendor")
    cid = uuid.UUID(contract["id"])
    close = _unit(_vector(1.0, 0.0))
    clause_id = await db.fetchval(
        """
        INSERT INTO clauses (contract_id, clause_index, text, page_start, page_end, char_start, char_end)
        VALUES ($1, 0, 'Clause text.', 1, 1, 0, 12) RETURNING id
        """,
        cid,
    )
    await db.execute(
        """
        INSERT INTO clause_chunks (clause_id, contract_id, chunk_index, text, page_start, page_end,
                                   char_start, char_end, token_count, embedding, embedding_model)
        VALUES ($1, $2, 0, 'Clause text.', 1, 1, 0, 12, 3, $3::vector, 'test-emb')
        """,
        clause_id,
        cid,
        close,
    )
    _, owner_factory = owner_core
    async with owner_factory() as session:
        retriever = ContractChunkRetriever(
            session=session,
            contract_id=cid,
            query_embedding=_vector(1.0, 0.0),
            embedding_model="test-emb",
            top_k=3,
        )
        docs = await retriever.ainvoke("clause")
        assert len(docs) == 1
        assert docs[0].metadata["clause_id"] == str(clause_id)
    await db.execute("UPDATE contracts SET deleted_at = now() WHERE id = $1", cid)
    async with owner_factory() as session:
        retriever = ContractChunkRetriever(
            session=session,
            contract_id=cid,
            query_embedding=_vector(1.0, 0.0),
            embedding_model="test-emb",
            top_k=3,
        )
        docs = await retriever.ainvoke("clause")
        assert docs == []
