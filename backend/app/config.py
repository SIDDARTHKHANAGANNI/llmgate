"""Application settings loaded from environment via pydantic-settings."""
from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "LLMGate"
    environment: Literal["dev", "test", "prod"] = "dev"
    log_level: str = "INFO"
    cors_origins: str = "http://localhost:3000,http://localhost:5173"
    auto_create_tables: bool = False

    database_url: str = "postgresql+asyncpg://llmgate:llmgate@localhost:5432/llmgate"
    redis_url: str = "redis://localhost:6379/0"

    jwt_secret: str = "dev-only-change-me"
    jwt_algorithm: str = "HS256"
    jwt_expires_minutes: int = 720

    rate_limit_capacity: int = 60
    rate_limit_refill_per_second: float = 1.0
    rate_limit_cost: int = 1

    cache_enabled: bool = True
    cache_threshold: float = 0.92
    cache_ttl_seconds: int = 3600
    cache_max_entries: int = 200
    embeddings_backend: Literal["sentence-transformers", "hash"] = "hash"
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    embedding_dim: int = 384

    provider_timeout_seconds: float = 30.0
    provider_max_retries: int = 2
    provider_backoff_base_seconds: float = 0.2
    fallback_provider: str = "mock"
    enable_mock_fallback: bool = True

    circuit_failure_threshold: int = 5
    circuit_reset_seconds: int = 30
    circuit_half_open_probe_seconds: int = 5

    openai_api_key: str | None = None
    openai_base_url: str = "https://api.openai.com/v1"
    anthropic_api_key: str | None = None
    anthropic_base_url: str = "https://api.anthropic.com/v1"
    anthropic_version: str = "2023-06-01"

    default_monthly_budget_usd: float = 50.0
    default_max_tokens: int = 512

    log_stream: str = "llmgate:logs"
    log_group: str = "llmgate-workers"
    worker_batch_size: int = 100
    worker_block_ms: int = 5000
    worker_consumer: str = "worker-1"

    demo_user_email: str = "demo@llmgate.dev"
    demo_user_password: str = "demo12345"
    demo_api_key: str = "llmg_demo_0123456789abcdef0123456789abcdef"

    @field_validator("jwt_secret")
    @classmethod
    def _secret_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("JWT_SECRET must not be empty")
        return value

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def is_prod(self) -> bool:
        return self.environment == "prod"

    @property
    def sync_database_url(self) -> str:
        return self.database_url.replace("+asyncpg", "").replace("+aiosqlite", "")


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
