"""Forge configuration and model routing.

Central settings for the Forge backend, loaded from environment variables
(with sane local-dev defaults). Includes the Ollama context-length override
(32768 — the default 4096 is insufficient for agent workloads) and per-role
model routing used by the LiteLLM gateway.
"""

from __future__ import annotations

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="FORGE_",
        env_file=".env",
        extra="ignore",
    )

    # --- Database (Forge Postgres, canonical knowledge graph) ---
    # The application connects as the least-privilege `forge_app` role.
    # Local-dev defaults only; override any part via FORGE_DB_* env vars.
    db_user: str = Field(default="forge_app")
    db_password: str = Field(default="forge_app")
    db_host: str = Field(default="localhost")
    db_port: int = Field(default=5433)
    db_name: str = Field(default="forge")

    # Superuser credentials for idempotent schema migrations (DDL).
    # forge_app is NOSUPERUSER and cannot CREATE TABLE / ALTER TABLE,
    # so the migration runner connects as the admin role to apply
    # incremental schema changes (M6 governance additions).
    db_admin_user: str = Field(default="forge")
    db_admin_password: str = Field(default="forge")

    @property
    def database_url(self) -> str:
        return (
            f"postgresql+asyncpg://{self.db_user}:{self.db_password}"
            f"@{self.db_host}:{self.db_port}/{self.db_name}"
        )

    @property
    def database_admin_url(self) -> str:
        return (
            f"postgresql+asyncpg://{self.db_admin_user}:{self.db_admin_password}"
            f"@{self.db_host}:{self.db_port}/{self.db_name}"
        )

    # --- Ollama (existing shared service, do not restart/reconfigure) ---
    ollama_base_url: str = Field(default="http://localhost:11434")
    # CRITICAL: default 4096 is insufficient for agent workloads.
    ollama_context_length: int = Field(default=32768)

    # --- Model routing (per role, via LiteLLM -> Ollama) ---
    model_orchestrator: str = Field(default="qwen2.5:32b")
    model_worker: str = Field(default="qwen2.5-coder")
    model_reviewer: str = Field(default="deepseek-r1")
    model_embedding: str = Field(default="nomic-embed-text")

    # --- Temporal ---
    temporal_address: str = Field(default="localhost:7233")
    temporal_namespace: str = Field(default="default")

    # --- Langfuse (existing shared service) ---
    # NOTE: use 127.0.0.1 (IPv4) — an orphaned Python SimpleHTTPServer on
    # IPv6 ::1:3000 intercepts `localhost` on this host. The SSH tunnel
    # forwarding to the Langfuse container is on IPv4.
    langfuse_host: str = Field(default="http://127.0.0.1:3000")
    langfuse_public_key: str = Field(default="pk-lf-lorax-demo")
    langfuse_secret_key: str = Field(default="sk-lf-lorax-demo")

    # --- Task tracking ---
    # Huly is gated behind the "huly" docker-compose profile. On this machine
    # the RAM budget cannot fit the Huly stack, so the lightweight
    # `task_tracking` table (Forge Postgres) + Next.js TaskBoard is used.
    huly_enabled: bool = Field(default=False)
    huly_url: str = Field(default="http://localhost:8087")

    # --- Docker sandbox ---
    # Whether to use Docker-based sandboxing for worker execution (OpenHands).
    # Default False for local dev (LocalSandbox is used), True for production.
    # Override via FORGE_USE_DOCKER_SANDBOX env var.
    use_docker_sandbox: bool = Field(default=False)

    # --- Web / CORS ---
    frontend_origin: str = Field(default="http://localhost:3101")
    api_port: int = Field(default=3100)


settings = Settings()
