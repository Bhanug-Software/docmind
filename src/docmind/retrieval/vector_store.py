from qdrant_client import QdrantClient
from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    FilterSelector,
    MatchValue,
    PointStruct,
    VectorParams,
)
from src.docmind.ingestion.models import DocumentChunk
from src.docmind.retrieval.embeddings import get_embedding, EMBEDDING_DIMENSIONS
from src.docmind.config.settings import settings
from src.docmind.utils.logger import logger


client = QdrantClient(url=settings.qdrant_url)

COLLECTION_NAME = "docmind"


def create_collection():
    existing = [c.name for c in client.get_collections().collections]

    if COLLECTION_NAME not in existing:
        client.create_collection(
            collection_name=COLLECTION_NAME,
            vectors_config=VectorParams(
                size=EMBEDDING_DIMENSIONS,
                distance=Distance.COSINE,
            ),
        )
        logger.info(f"Created Qdrant collection: {COLLECTION_NAME}")
    else:
        logger.info(f"Collection already exists: {COLLECTION_NAME}")


def clear_collection():
    existing = [c.name for c in client.get_collections().collections]

    if COLLECTION_NAME in existing:
        client.delete_collection(COLLECTION_NAME)
        logger.info(f"Cleared Qdrant collection: {COLLECTION_NAME}")

    client.create_collection(
        collection_name=COLLECTION_NAME,
        vectors_config=VectorParams(
            size=EMBEDDING_DIMENSIONS,
            distance=Distance.COSINE,
        ),
    )
    logger.info(f"Recreated Qdrant collection: {COLLECTION_NAME}")


def collection_exists() -> bool:
    return any(c.name == COLLECTION_NAME for c in client.get_collections().collections)


def _document_filter(document_name: str) -> Filter:
    return Filter(must=[FieldCondition(key="document_name", match=MatchValue(value=document_name))])


def store_chunks(chunks: list[DocumentChunk], replace: bool = False, replace_document: bool = False):
    """Embed and store chunks.

    replace=True deletes every stored document first.
    replace_document=True deletes only the earlier chunks of the same document,
    so ingesting a file twice does not store it twice.
    """
    points = []
    for chunk in chunks:
        embedding = get_embedding(chunk.content)

        point = PointStruct(
            id=chunk.chunk_id,
            vector=embedding,
            payload={
                "document_name": chunk.document_name,
                "content": chunk.content,
                "chunk_index": chunk.chunk_index,
                "total_chunks": chunk.total_chunks,
            },
        )
        points.append(point)
        logger.debug(f"Prepared chunk {chunk.chunk_index + 1} of {chunk.total_chunks}")

    # Only touch the stored data once every embedding has succeeded
    if replace:
        clear_collection()
    else:
        create_collection()
        if replace_document:
            for name in {chunk.document_name for chunk in chunks}:
                delete_document(name)

    client.upsert(
        collection_name=COLLECTION_NAME,
        points=points,
    )

    logger.info(f"Stored {len(points)} chunks in Qdrant")


def delete_document(document_name: str) -> int:
    """Delete every chunk of one document. Returns how many chunks were deleted."""
    if not collection_exists():
        return 0

    doc_filter = _document_filter(document_name)
    count = client.count(collection_name=COLLECTION_NAME, count_filter=doc_filter, exact=True).count

    if count:
        client.delete(collection_name=COLLECTION_NAME, points_selector=FilterSelector(filter=doc_filter))
        logger.info(f"Deleted {count} chunks of document: {document_name}")

    return count


def list_documents() -> list[dict]:
    """Return each stored document's name and number of chunks, sorted by name."""
    if not collection_exists():
        return []

    counts: dict[str, int] = {}
    offset = None
    while True:
        points, offset = client.scroll(
            collection_name=COLLECTION_NAME,
            with_payload=["document_name"],
            with_vectors=False,
            limit=256,
            offset=offset,
        )
        for point in points:
            name = point.payload["document_name"]
            counts[name] = counts.get(name, 0) + 1
        if offset is None:
            break

    return [{"document_name": name, "chunks": counts[name]} for name in sorted(counts)]


def search_chunks(query: str, top_k: int = 5, score_threshold: float = 0.15) -> list[dict]:
    if not collection_exists():
        logger.warning("Search called before any document was ingested")
        return []

    query_embedding = get_embedding(query)

    results = client.query_points(
        collection_name=COLLECTION_NAME,
        query=query_embedding,
        limit=top_k,
    ).points

    chunks = []
    for result in results:
        if result.score >= score_threshold:
            chunks.append({
                "content": result.payload["content"],
                "document_name": result.payload["document_name"],
                "chunk_index": result.payload["chunk_index"],
                "score": result.score,
            })

    logger.info(f"Found {len(chunks)} relevant chunks (score >= {score_threshold}) for query: '{query[:50]}'")

    return chunks
