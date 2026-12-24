import os

import pytest

# Settings require API keys at import time. Tests never call OpenAI or Claude,
# so placeholders are enough when no real .env is present (for example in CI).
os.environ.setdefault("ANTHROPIC_API_KEY", "test-key")
os.environ.setdefault("OPENAI_API_KEY", "test-key")


@pytest.fixture
def anyio_backend():
    """Async tests run on asyncio through anyio's pytest plugin (installed with the MCP SDK)."""
    return "asyncio"
