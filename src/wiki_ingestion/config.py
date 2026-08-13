"""Runtime configuration, loaded from environment / .env."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

StoreBackend = Literal["local", "paradedb"]
LLMProvider = Literal["anthropic", "openai_compatible", "null"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_prefix="WIKI_", extra="ignore", case_sensitive=False
    )

    # -- storage ------------------------------------------------------------
    store_backend: StoreBackend = "local"
    data_root: Path = Path("./data")

    # -- ParadeDB -----------------------------------------------------------
    db_url: str = "postgresql+psycopg://postgres:postgres@localhost:5432/wiki"
    embedding_dim: int = 1024

    # -- LLM ----------------------------------------------------------------
    llm_provider: LLMProvider = "anthropic"
    llm_model: str = "claude-opus-5"
    llm_base_url: str = "http://localhost:4000/v1"
    llm_api_key: str = ""
    llm_max_tokens: int = 16000
    llm_effort: Literal["low", "medium", "high", "xhigh", "max"] = "high"

    # -- audit --------------------------------------------------------------
    actor: str = "system"

    # -- MCP ----------------------------------------------------------------
    mcp_transport: Literal["stdio", "http"] = "stdio"
    mcp_host: str = "127.0.0.1"
    mcp_port: int = 8931
    mcp_default_principal: str = "agent"

    # -- retrieval tuning ---------------------------------------------------
    search_limit: int = 10
    retrieve_page_limit: int = 4
    expand_terms: int = 8
    anthropic_api_key: str = Field(default="", alias="ANTHROPIC_API_KEY")

    @property
    def root(self) -> Path:
        return self.data_root.expanduser().resolve()

    @property
    def namespaces_dir(self) -> Path:
        return self.root / "namespaces"

    @property
    def local_index_path(self) -> Path:
        return self.root / "_index" / "index.jsonl"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
