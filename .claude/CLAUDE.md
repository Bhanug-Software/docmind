# DocMind

## What this project is
An agentic RAG system for asking questions about PDF documents.
A PDF is parsed (Docling), split into chunks, embedded (OpenAI) and stored in Qdrant.
A LangGraph agent retrieves chunks, checks their quality, rephrases the query when
results are weak, and answers with Claude, or says honestly that nothing was found.

It can be used four ways, all sharing the same code in `src/docmind/`:
- **Chainlit UI** (`app.py`, port 8001): chat page; calls the FastAPI backend
- **FastAPI** (`api.py`, port 8080): `GET /health`, `POST /ingest`, `POST /ask`
- **MCP server** (`mcp_server.py`, stdio or HTTP on port 8090 at `/mcp`): lets Claude Code,
  Claude Desktop, Cursor and devdocs-mcp use DocMind as tools
- **Python** directly: `rag_app.invoke(...)` from `src.docmind.agents.rag_agent`

## Commands
- `uv sync` – install dependencies (Python 3.11, uv)
- `uv run pytest` – run the tests
- `docker compose up -d qdrant` – start Qdrant only (needed by everything except the tests)
- `docker compose up --build` – start Qdrant, API, UI and MCP server
- `uv run python mcp_server.py` – MCP server over stdio
- `uv run python mcp_server.py --transport http` – MCP server at http://127.0.0.1:8090/mcp
- `uv run uvicorn api:app --port 8080` – API without Docker
- `uv run chainlit run app.py --port 8001` – UI without Docker

## Where things are
- `src/docmind/config/settings.py` – settings from `.env` (Pydantic Settings); `PROJECT_ROOT`
- `src/docmind/utils/logger.py` – Loguru logger (stderr + `logs/docmind.log`)
- `src/docmind/ingestion/` – `parser.py` (Docling PDF → markdown), `chunker.py` (500-word chunks,
  50-word overlap), `models.py` (`ParsedDocument`, `DocumentChunk`)
- `src/docmind/retrieval/` – `embeddings.py` (OpenAI `text-embedding-3-small`, 1536 dims),
  `vector_store.py` (Qdrant collection `docmind`: store, search, list, delete)
- `src/docmind/agents/rag_agent.py` – LangGraph graph: retrieve → check → generate,
  or rephrase → retrieve (max 2 retries), or fallback
- `src/docmind/mcp_server.py` – MCP tools: `search_documents`, `ask_documents`,
  `list_documents`, `ingest_document`, `delete_document`
- `tests/` – pytest suite
- `test_*.py` in the repo root – old manual scripts that call real services; not part of pytest

## Rules (don't break these)
- **Never write to stdout** in code the MCP server runs (no `print`). The stdio transport sends
  protocol messages over stdout; use `logger`, which writes to stderr.
- Find files from `PROJECT_ROOT`, not the current directory: MCP clients start the server from any folder.
- Import Docling lazily in the MCP server (inside the ingest function). It is slow to import and
  MCP clients expect a fast start.
- Run blocking code in MCP tools with `run_blocking(...)` (worker thread), not directly in the async tool.
- Ingest behaviour differs on purpose: `POST /ingest` replaces **all** documents (`replace=True`);
  MCP `ingest_document` replaces only **that** document (`replace_document=True`).
- Changing the embedding model or its dimensions means the Qdrant collection must be recreated
  and every document ingested again.
- The HTTP MCP server has no authentication: keep it bound to localhost (`127.0.0.1`).
- Never commit `.env` or anything with an API key.

## Tests
- Tests never call OpenAI, Claude or a real Qdrant. Use Qdrant's in-memory mode
  (`QdrantClient(":memory:")`) and fake embeddings, and monkeypatch the RAG agent.
- MCP tools are tested through a real in-memory MCP client session
  (`create_connected_server_and_client_session`).
- Async tests use anyio's pytest plugin (`pytestmark = pytest.mark.anyio`), not pytest-asyncio:
  the MCP SDK needs its sessions opened and closed in the same task.
- Add tests with every change, and run `uv run pytest` before opening a PR.

## Git flow
- Feature branch → PR → merge → delete branch. Never commit to `main` directly.
- Commit prefixes: `feat:`, `fix:`, `test:`, `docs:`, `refactor:`.
