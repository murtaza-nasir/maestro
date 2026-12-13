"""Integration test for PGVectorStore against a real Postgres + pgvector.

Skipped unless MAESTRO_TEST_PG_URL is set, e.g.
  docker run -d -p 55440:5432 -e POSTGRES_PASSWORD=x pgvector/pgvector:pg15
  MAESTRO_TEST_PG_URL=postgresql+psycopg2://postgres:x@localhost:55440/postgres \
    PYTHONPATH=maestro_backend pytest tests/test_pgvector_store_integration.py
"""
import os
import uuid

import numpy as np
import pytest

PG_URL = os.getenv("MAESTRO_TEST_PG_URL")
pytestmark = pytest.mark.skipif(not PG_URL, reason="MAESTRO_TEST_PG_URL not set")

sqlalchemy = pytest.importorskip("sqlalchemy")


@pytest.fixture()
def store(monkeypatch):
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import sessionmaker
    from ai_researcher.core_rag import pgvector_store as pv

    engine = create_engine(PG_URL)
    with engine.begin() as c:
        c.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        c.execute(text("DROP TABLE IF EXISTS document_chunks"))
        c.execute(text("""CREATE TABLE document_chunks (
            id SERIAL PRIMARY KEY, doc_id UUID NOT NULL, chunk_id VARCHAR(255) UNIQUE NOT NULL,
            chunk_index INTEGER NOT NULL, chunk_text TEXT NOT NULL, dense_embedding vector(1024),
            sparse_embedding JSONB NOT NULL DEFAULT '{}', chunk_metadata JSONB NOT NULL DEFAULT '{}',
            created_at TIMESTAMPTZ DEFAULT now())"""))
        c.execute(text("CREATE INDEX ON document_chunks USING gin (sparse_embedding)"))
    Session = sessionmaker(bind=engine)

    def fake_get_db():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    monkeypatch.setattr(pv, "get_db", fake_get_db)
    monkeypatch.setattr(pv.PGVectorStore, "_check_pgvector", lambda self: None)
    yield pv.PGVectorStore()
    with engine.begin() as c:
        c.execute(text("DROP TABLE IF EXISTS document_chunks"))


def _vec(i):
    v = np.zeros(1024, dtype=np.float32)
    v[i % 1024] = 1.0
    return v


def test_sparse_ranking_filter_and_upsert(store):
    doc_a, doc_b = str(uuid.uuid4()), str(uuid.uuid4())
    chunks = [{"text": f"chunk {i}", "metadata": {"n": i}} for i in range(4)]
    sparse = [{1: 1.0}, {1: 1.0, 2: 1.0}, {2: 1.0}, {9: 1.0}]
    store.add_chunks(doc_a, chunks, [_vec(i) for i in range(4)], sparse, batch_size=2)
    store.add_chunks(doc_b, chunks[:1], [_vec(7)], [{1: 5.0}])
    # Re-adding is an upsert, not a duplicate-key error
    store.add_chunks(doc_a, chunks, [_vec(i) for i in range(4)], sparse, batch_size=3)
    assert store.get_document_chunk_count(doc_a) == 4

    # Query only on token 1 + 2: chunk 1 shares both, so it must outrank chunk 3 (no overlap)
    res = store.query(_vec(100), {1: 1.0, 2: 1.0}, n_results=3, dense_weight=0.0, sparse_weight=1.0)
    ids = [r["id"] for r in res]
    assert ids[0].endswith("_1") or ids[0].startswith(doc_b)
    assert f"{doc_a}_3" not in ids

    # Bound-parameter filters (single id and $in list)
    only_a = store.query(_vec(0), {1: 1.0}, n_results=10, filter_metadata={"doc_id": doc_a})
    assert only_a and all(r["doc_id"] == uuid.UUID(doc_a) or str(r["doc_id"]) == doc_a for r in only_a)
    either = store.query(_vec(0), {1: 1.0}, n_results=10, filter_metadata={"doc_id": {"$in": [doc_a, doc_b]}})
    assert len(either) >= 2


def test_query_error_propagates(store):
    with pytest.raises(Exception):
        store.query(_vec(0), {1: 1.0}, filter_metadata={"doc_id": "not-a-uuid"})
