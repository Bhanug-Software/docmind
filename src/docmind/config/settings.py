from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field

# The repository root. MCP clients (Claude, Cursor) may start the server from any
# folder, so files are found from here rather than from the current directory.
PROJECT_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
    )

    # LLM
    anthropic_api_key: str = Field(..., description="Anthropic API key")
    openai_api_key: str = Field(..., description="OpenAI API key")

    # Vector DB
    qdrant_url: str = Field(default="http://localhost:6333")
    qdrant_api_key: str = Field(default="")

    # App
    app_env: str = Field(default="development")
    log_level: str = Field(default="DEBUG")

    # MCP server (HTTP transport only; stdio needs no host or port)
    mcp_host: str = Field(default="127.0.0.1")
    mcp_port: int = Field(default=8090)
    # When set, ingest_document only reads PDFs inside this folder
    mcp_ingest_root: str = Field(default="")


settings = Settings()
