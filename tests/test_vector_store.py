"""Vector store tests against Qdrant's in-memory mode, with a fake embedding,
so they need no Docker, no network and no API key."""

import hashlib

import pytest
from qdrant_client import QdrantClient

from src.docmind.ingestion.models import DocumentChunk
from src.docmind.retrieval import vector_store
from src.docmind.retrieval.embeddings import EMBEDDING_DIMENSIONS


def fake_embedding(text: str) -> list[float]:
    """The same text always gives the same vector, so a query finds its own chunk."""
    seed = hashlib.sha256(text.encode()).digest()
    return [(seed[i % len(seed)] + 1) / 256 for i in range(EMBEDDING_DIMENSIONS)]


@pytest.fixture(autouse=True)
def memory_qdrant(monkeypatch):
    monkeypatch.setattr(vector_store, "client", QdrantClient(":memory:"))
    monkeypatch.setattr(vector_store, "get_embedding", fake_embedding)


def make_chunks(document_name: str, texts: list[str]) -> list[DocumentChunk]:
    import uuid

    return [
        DocumentChunk(
            chunk_id=str(uuid.uuid4()),
            document_name=document_name,
            content=text,
            chunk_index=i,
            total_chunks=len(texts),
        )
        for i, text in enumerate(texts)
    ]


def test_empty_store_has_no_documents_and_search_returns_nothing():
    assert vector_store.list_documents() == []
    assert vector_store.search_chunks("anything") == []
    assert vector_store.delete_document("missing.pdf") == 0


def test_list_documents_counts_chunks_per_document():
    vector_store.store_chunks(make_chunks("a.pdf", ["one", "two"]))
    vector_store.store_chunks(make_chunks("b.pdf", ["three"]))

    assert vector_store.list_documents() == [
        {"document_name": "a.pdf", "chunks": 2},
        {"document_name": "b.pdf", "chunks": 1},
    ]


def test_replace_document_replaces_only_that_document():
    vector_store.store_chunks(make_chunks("a.pdf", ["old 1", "old 2", "old 3"]))
    vector_store.store_chunks(make_chunks("b.pdf", ["keep me"]))

    vector_store.store_chunks(make_chunks("a.pdf", ["new 1"]), replace_document=True)

    assert vector_store.list_documents() == [
        {"document_name": "a.pdf", "chunks": 1},
        {"document_name": "b.pdf", "chunks": 1},
    ]


def test_delete_document_removes_only_that_document():
    vector_store.store_chunks(make_chunks("a.pdf", ["one", "two"]))
    vector_store.store_chunks(make_chunks("b.pdf", ["three"]))

    assert vector_store.delete_document("a.pdf") == 2
    assert vector_store.list_documents() == [{"document_name": "b.pdf", "chunks": 1}]


def test_search_finds_the_matching_chunk():
    vector_store.store_chunks(make_chunks("guide.pdf", ["deploy to staging", "rotate keys"]))

    results = vector_store.search_chunks("rotate keys", top_k=1)

    assert results[0]["document_name"] == "guide.pdf"
    assert results[0]["content"] == "rotate keys"
    assert results[0]["score"] == pytest.approx(1.0)
