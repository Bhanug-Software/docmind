"""MCP server tests. Each test talks to the server through a real MCP client
session (in memory), the same protocol Claude Code and Cursor use. DocMind's
storage, ingestion and RAG agent are replaced with fakes, so nothing touches
Qdrant, OpenAI or Claude."""

import os
import subprocess
import sys

import httpx
import pytest
from mcp.shared.memory import create_connected_server_and_client_session
from qdrant_client.http.exceptions import ResponseHandlingException

from src.docmind import mcp_server
from src.docmind.config.settings import PROJECT_ROOT
from src.docmind.retrieval import vector_store

pytestmark = pytest.mark.anyio


@pytest.fixture
async def client():
    async with create_connected_server_and_client_session(mcp_server.mcp._mcp_server) as session:
        yield session


def error_text(result) -> str:
    assert result.isError, "expected the tool call to fail"
    return result.content[0].text


async def test_lists_all_five_tools_with_safety_hints(client):
    tools = {tool.name: tool for tool in (await client.list_tools()).tools}

    assert set(tools) == {
        "search_documents",
        "ask_documents",
        "list_documents",
        "ingest_document",
        "delete_document",
    }
    assert tools["search_documents"].annotations.readOnlyHint is True
    assert tools["delete_document"].annotations.destructiveHint is True
    assert tools["ingest_document"].annotations.readOnlyHint is False


async def test_search_schema_requires_query_and_defaults_top_k(client):
    tools = {tool.name: tool for tool in (await client.list_tools()).tools}
    schema = tools["search_documents"].inputSchema

    assert schema["required"] == ["query"]
    assert schema["properties"]["top_k"]["default"] == 5


async def test_search_documents_returns_passages(client, monkeypatch):
    calls = []

    def fake_search(query, top_k):
        calls.append((query, top_k))
        return [{"document_name": "guide.pdf", "chunk_index": 3, "score": 0.81, "content": "Run make deploy."}]

    monkeypatch.setattr(vector_store, "search_chunks", fake_search)

    result = await client.call_tool("search_documents", {"query": "how to deploy", "top_k": 2})

    assert not result.isError
    assert calls == [("how to deploy", 2)]
    assert result.structuredContent == {
        "query": "how to deploy",
        "passages": [{"document_name": "guide.pdf", "chunk_index": 3, "score": 0.81, "content": "Run make deploy."}],
    }


async def test_search_rejects_top_k_out_of_range(client):
    result = await client.call_tool("search_documents", {"query": "x", "top_k": 500})

    assert result.isError


async def test_qdrant_down_gives_a_clear_message(client, monkeypatch):
    def unreachable(*args):
        raise ResponseHandlingException(httpx.ConnectError("connection refused"))

    monkeypatch.setattr(vector_store, "search_chunks", unreachable)

    result = await client.call_tool("search_documents", {"query": "x"})

    assert "docker compose up -d qdrant" in error_text(result)


async def test_ask_documents_returns_answer_and_sources(client, monkeypatch):
    monkeypatch.setattr(
        mcp_server,
        "run_rag_agent",
        lambda question: {
            "answer": "Use make deploy.",
            "chunks": [{"document_name": "guide.pdf", "chunk_index": 3, "score": 0.81, "content": "..."}],
            "retry_count": 1,
        },
    )

    result = await client.call_tool("ask_documents", {"question": "How do I deploy?"})

    assert result.structuredContent == {
        "answer": "Use make deploy.",
        "sources": [{"document_name": "guide.pdf", "chunk_index": 3, "score": 0.81}],
        "retries": 1,
    }


async def test_list_documents(client, monkeypatch):
    monkeypatch.setattr(vector_store, "list_documents", lambda: [{"document_name": "a.pdf", "chunks": 4}])

    result = await client.call_tool("list_documents", {})

    assert result.structuredContent == {"documents": [{"document_name": "a.pdf", "chunks": 4}]}


async def test_delete_document(client, monkeypatch):
    monkeypatch.setattr(vector_store, "delete_document", lambda name: 7)

    result = await client.call_tool("delete_document", {"document_name": "a.pdf"})

    assert result.structuredContent == {"document_name": "a.pdf", "chunks_deleted": 7}


async def test_ingest_document_stores_the_pdf(client, monkeypatch, tmp_path):
    pdf = tmp_path / "guide.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    seen = []

    def fake_ingest(path):
        seen.append(path)
        return mcp_server.IngestResult(document_name=path.name, pages=2, chunks=5)

    monkeypatch.setattr(mcp_server, "ingest_pdf", fake_ingest)

    result = await client.call_tool("ingest_document", {"file_path": str(pdf)})

    assert seen == [pdf.resolve()]
    assert result.structuredContent == {"document_name": "guide.pdf", "pages": 2, "chunks": 5}


@pytest.mark.parametrize(
    "make_path, message",
    [
        (lambda tmp: "relative/guide.pdf", "absolute path"),
        (lambda tmp: str(tmp / "missing.pdf"), "File not found"),
        (lambda tmp: str(tmp / "notes.txt"), "Only PDF files"),
    ],
)
async def test_ingest_document_rejects_bad_paths(client, tmp_path, make_path, message):
    (tmp_path / "notes.txt").write_text("hi")

    result = await client.call_tool("ingest_document", {"file_path": make_path(tmp_path)})

    assert message in error_text(result)


def test_ingest_root_blocks_files_outside_it(monkeypatch, tmp_path):
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    inside = allowed / "ok.pdf"
    inside.write_bytes(b"%PDF")
    outside = tmp_path / "secret.pdf"
    outside.write_bytes(b"%PDF")
    monkeypatch.setattr(mcp_server.settings, "mcp_ingest_root", str(allowed))

    assert mcp_server.resolve_pdf_path(str(inside)) == inside.resolve()
    with pytest.raises(ValueError, match="Only files inside"):
        mcp_server.resolve_pdf_path(str(outside))
    with pytest.raises(ValueError, match="Only files inside"):
        mcp_server.resolve_pdf_path(str(allowed / ".." / "secret.pdf"))


def test_logs_go_to_stderr_not_stdout():
    """The stdio transport owns stdout; a log line there would corrupt the protocol.
    Runs in a fresh process, as an MCP client would start the server."""
    result = subprocess.run(
        [sys.executable, "-c", "from src.docmind.utils.logger import logger; logger.info('hello from the test')"],
        cwd=PROJECT_ROOT,
        env={**os.environ},
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout == ""
    assert "hello from the test" in result.stderr
