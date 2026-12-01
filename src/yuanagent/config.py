from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration loaded from environment variables or .env."""

    model_config = SettingsConfigDict(
        env_prefix="YUAN_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    llm_provider: Literal["openai_compatible", "mock"] = "mock"
    api_key: str = ""
    base_url: str = "https://api.deepseek.com/v1"

    # Model Routing tiers
    fast_model: str = "deepseek-chat"
    reasoning_model: str = "deepseek-reasoner"

    # Search provider (Tavily optional; falls back to DuckDuckGo HTML / mock)
    tavily_api_key: str = ""

    # Storage & Context Engineering limits
    db_path: Path = Path("data/yuanagent.db")
    artifacts_dir: Path = Path("data/artifacts")
    mcp_config_path: Path | None = None
    max_subagent_steps: int = 6
    max_context_chars: int = 24_000
    tool_timeout_seconds: float = 15.0
    max_parallel_subagents: int = 4


def get_settings() -> Settings:
    return Settings()
