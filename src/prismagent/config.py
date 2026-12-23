from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration loaded from environment variables (PRISM_*) or .env."""

    model_config = SettingsConfigDict(
        env_prefix="PRISM_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    llm_provider: Literal["openai_compatible", "mock"] = "mock"
    api_key: str = ""
    base_url: str = "https://api.minimaxi.com/v1"

    # Model Routing tiers (MiniMax Token Plan latest defaults)
    fast_model: str = "MiniMax-M3.1-Flash"
    reasoning_model: str = "MiniMax-M4"

    # Search provider (Tavily optional; falls back to DuckDuckGo HTML / mock)
    tavily_api_key: str = ""

    # Workspace, Security & Sandbox
    workspace_root: Path = Path(".")
    approval_mode: Literal["suggest", "auto-edit", "full-auto"] = "auto-edit"
    sandbox_backend: Literal["auto", "seatbelt", "bubblewrap", "noop"] = "auto"
    allow_sandbox_network: bool = False

    # Storage & Context Engineering limits
    db_path: Path = Path("data/prismagent.db")
    artifacts_dir: Path = Path("data/artifacts")
    mcp_config_path: Path | None = None
    max_agent_steps: int = 25
    max_subagent_steps: int = 6
    max_context_tokens: int = 96_000
    max_context_chars: int = 24_000
    tool_timeout_seconds: float = 60.0
    max_parallel_subagents: int = 4


def get_settings() -> Settings:
    return Settings()
