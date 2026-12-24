"""DocMind as an MCP server.

Any MCP client (Claude Code, Claude Desktop, Cursor, devdocs-mcp) can connect
and use DocMind's documents through five tools:

    search_documents  find the passages that match a query (no LLM call)
    ask_documents     answer a question with DocMind's own RAG agent (Claude)
    list_documents    show which documents are stored
    ingest_document   parse, chunk, embed and store a PDF
    delete_document   remove one document

Two transports:
    stdio  (default)  the client starts this process and talks over stdin/stdout
    http              a long-running server at http://<host>:<port>/mcp
"""

import argparse
import threading
from pathlib import Path
from typing import Any, Callable

import anyio
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field
from qdrant_client.http.exceptions import ResponseHandlingException

from src.docmind.config.settings import settings
from src.docmind.retrieval import vector_store
from src.docmind.utils.logger import logger


INSTRUCTIONS = """DocMind holds documents (PDFs) the user has ingested, such as internal
guides, specs and reports. Call list_documents to see what is stored.
To answer from them yourself, call search_documents and cite the document names
it returns. To get DocMind's own finished answer instead, call ask_documents.
If nothing relevant is found, say so rather than guessing."""

mcp = FastMCP(
    "DocMind",
    instructions=INSTRUCTIONS,
    host=settings.mcp_host,
    port=settings.mcp_port,
)

# Ingestion replaces a document's chunks, so run one ingestion at a time.
ingest_lock = threading.Lock()


# ── Tool results ──────────────────────────────────────────────────────────────

class Passage(BaseModel):
    document_name: str
    chunk_index: int
    score: float = Field(description="Cosine similarity, higher is more relevant")
    content: str


class SearchResult(BaseModel):
    query: str
    passages: list[Passage]


class Source(BaseModel):
    document_name: str
    chunk_index: int
    score: float


class Answer(BaseModel):
    answer: str
    sources: list[Source]
    retries: int = Field(description="How many times the agent rephrased the query")


class DocumentInfo(BaseModel):
    document_name: str
    chunks: int


class DocumentList(BaseModel):
    documents: list[DocumentInfo]


class IngestResult(BaseModel):
    document_name: str
    pages: int
    chunks: int


class DeleteResult(BaseModel):
    document_name: str
    chunks_deleted: int


# ── Helpers ───────────────────────────────────────────────────────────────────

async def run_blocking(fn: Callable[..., Any], *args: Any) -> Any:
    """Run DocMind's blocking code in a worker thread, so the server keeps answering
    other requests, and turn a Qdrant connection failure into a clear message."""
    try:
        return await anyio.to_thread.run_sync(fn, *args)
    except ResponseHandlingException as e:
        raise RuntimeError(
            f"DocMind cannot reach its vector database (Qdrant) at {settings.qdrant_url}. "
            "Start it with: docker compose up -d qdrant"
        ) from e


def resolve_pdf_path(file_path: str) -> Path:
    """Check that a path names an existing PDF, inside MCP_INGEST_ROOT when one is set."""
    path = Path(file_path).expanduser()

    if not path.is_absolute():
        raise ValueError(f"Give an absolute path to the PDF, not a relative one: {file_path}")

    path = path.resolve()

    if settings.mcp_ingest_root:
        root = Path(settings.mcp_ingest_root).expanduser().resolve()
        if not path.is_relative_to(root):
            raise ValueError(f"Only files inside {root} can be ingested.")

    if path.suffix.lower() != ".pdf":
        raise ValueError("Only PDF files are supported.")

    if not path.is_file():
        raise ValueError(f"File not found: {path}")

    return path


def ingest_pdf(path: Path) -> IngestResult:
    # Docling is slow to import, so load it only when a document is ingested;
    # MCP clients expect the server to start quickly.
    from src.docmind.ingestion.chunker import chunk_document
    from src.docmind.ingestion.parser import parse_document

    with ingest_lock:
        parsed = parse_document(str(path))
        chunked = chunk_document(parsed)

        if not chunked.chunks:
            raise ValueError("No text found in this PDF. It may be a scanned image.")

        vector_store.store_chunks(chunked.chunks, replace_document=True)

    return IngestResult(
        document_name=parsed.document_name,
        pages=parsed.total_pages,
        chunks=len(chunked.chunks),
    )


def run_rag_agent(question: str) -> dict:
    from src.docmind.agents.rag_agent import rag_app

    return rag_app.invoke({
        "question": question,
        "search_query": "",
        "chunks": [],
        "answer": "",
        "has_context": False,
        "retry_count": 0,
    })


# ── Tools ─────────────────────────────────────────────────────────────────────

@mcp.tool(
    title="Search documents",
    annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
)
async def search_documents(
    query: str = Field(description="What to look for, in plain words"),
    top_k: int = Field(default=5, ge=1, le=20, description="How many passages to return"),
) -> SearchResult:
    """Find the passages in the ingested documents that best match a query.

    Returns the raw passages with their document name and relevance score, so you
    can answer from them and cite the source. Makes no LLM call.
    """
    logger.info(f"MCP search_documents: {query[:60]}")
    chunks = await run_blocking(vector_store.search_chunks, query, top_k)
    return SearchResult(query=query, passages=[Passage(**c) for c in chunks])


@mcp.tool(
    title="Ask documents",
    annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
)
async def ask_documents(
    question: str = Field(description="The question to answer from the documents"),
) -> Answer:
    """Answer a question with DocMind's RAG agent.

    The agent searches the documents, rephrases the query up to two times when the
    results are weak, and answers only from what it found, or says it found nothing.
    Slower than search_documents because it calls Claude.
    """
    logger.info(f"MCP ask_documents: {question[:60]}")
    result = await run_blocking(run_rag_agent, question)
    sources = [
        Source(document_name=c["document_name"], chunk_index=c["chunk_index"], score=c["score"])
        for c in result.get("chunks", [])
    ]
    return Answer(answer=result["answer"], sources=sources, retries=result.get("retry_count", 0))


@mcp.tool(
    title="List documents",
    annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
)
async def list_documents() -> DocumentList:
    """List the documents DocMind has stored, with the number of chunks in each."""
    documents = await run_blocking(vector_store.list_documents)
    return DocumentList(documents=[DocumentInfo(**d) for d in documents])


@mcp.tool(
    title="Ingest document",
    annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False
    ),
)
async def ingest_document(
    file_path: str = Field(description="Absolute path to a PDF on the machine running DocMind"),
) -> IngestResult:
    """Parse a PDF, split it into chunks, embed them and store them for search.

    Ingesting a document again replaces its earlier version. Other documents are kept.
    """
    path = resolve_pdf_path(file_path)
    logger.info(f"MCP ingest_document: {path}")
    return await run_blocking(ingest_pdf, path)


@mcp.tool(
    title="Delete document",
    annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=False
    ),
)
async def delete_document(
    document_name: str = Field(description="The document name, as list_documents shows it"),
) -> DeleteResult:
    """Delete one document and all of its chunks from DocMind."""
    logger.info(f"MCP delete_document: {document_name}")
    deleted = await run_blocking(vector_store.delete_document, document_name)
    return DeleteResult(document_name=document_name, chunks_deleted=deleted)


# ── Entry point ───────────────────────────────────────────────────────────────

def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Run DocMind as an MCP server.")
    parser.add_argument(
        "--transport",
        choices=["stdio", "http"],
        default="stdio",
        help="stdio: started by the client (default). http: long-running server at /mcp.",
    )
    args = parser.parse_args(argv)

    if args.transport == "http":
        logger.info(f"DocMind MCP server listening on http://{settings.mcp_host}:{settings.mcp_port}/mcp")
        mcp.run(transport="streamable-http")
    else:
        logger.info("DocMind MCP server running over stdio")
        mcp.run(transport="stdio")
