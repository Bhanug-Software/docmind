"""Start DocMind's MCP server.

    uv run python mcp_server.py                    # stdio, for Claude Code / Cursor / Claude Desktop
    uv run python mcp_server.py --transport http   # HTTP at http://127.0.0.1:8090/mcp
"""

from src.docmind.mcp_server import main

if __name__ == "__main__":
    main()
