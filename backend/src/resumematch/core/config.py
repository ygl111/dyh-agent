from functools import lru_cache
import os
from pathlib import Path
from decimal import Decimal
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


PROJECT_ROOT = Path(__file__).resolve().parents[4]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        # Tests must never inherit credentials or service URLs from a developer .env.
        env_file=None if os.getenv("APP_ENV", "").lower() == "test" else PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        env_ignore_empty=True,
    )

    app_env: Literal["development", "test", "production"] = "development"
    app_name: str = "ResumeMatch"
    api_v1_prefix: str = "/api/v1"
    log_level: str = "INFO"

    jwt_secret_key: SecretStr
    jwt_algorithm: Literal["HS256", "HS384", "HS512"] = "HS256"
    jwt_access_token_minutes: int = Field(default=60, ge=5, le=1440)
    pii_encryption_key: SecretStr
    llm_response_encryption_key_file: Path | None = None
    llm_response_retention_days: int = Field(default=7, ge=1, le=365)

    database_url: str = "postgresql+psycopg://localhost:5432/resumematch"
    redis_url: str = "redis://localhost:6379/0"
    celery_broker_url: str = "redis://localhost:6379/0"
    celery_result_backend: str = "redis://localhost:6379/1"
    celery_task_always_eager: bool = False

    storage_root: Path = PROJECT_ROOT / "storage"
    max_upload_size_bytes: int = Field(default=10 * 1024 * 1024, ge=1024)
    max_batch_files: int = Field(default=20, ge=1, le=200)
    max_pdf_pages: int = Field(default=100, ge=1, le=1000)
    docx_max_uncompressed_bytes: int = Field(default=50 * 1024 * 1024, ge=1024)
    docx_max_zip_entries: int = Field(default=2000, ge=10)
    pdf_scan_min_printable_chars_per_page: int = Field(default=20, ge=0)
    pdf_scan_page_ratio: float = Field(default=0.8, ge=0, le=1)

    deepseek_api_key: SecretStr | None = None
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_model: str = "deepseek-chat"
    deepseek_tokenizer_path: Path = PROJECT_ROOT / "models" / "deepseek-v4.1-flash-1017"
    llm_fallback_enabled: bool = False
    llm_fallback_provider: str = "openai-compatible-fallback"
    llm_fallback_api_key: SecretStr | None = None
    llm_fallback_base_url: str | None = None
    llm_fallback_model: str | None = None
    llm_connect_timeout_seconds: float = Field(default=10, gt=0)
    llm_read_timeout_seconds: float = Field(default=90, gt=0)
    llm_total_timeout_seconds: float = Field(default=120, gt=0)
    llm_operation_timeout_seconds: float = Field(default=240, gt=0)
    llm_max_attempts: int = Field(default=3, ge=1, le=3)
    llm_fallback_max_attempts: int = Field(default=1, ge=1, le=1)
    llm_retry_initial_seconds: float = Field(default=0.5, ge=0, le=30)
    llm_retry_max_seconds: float = Field(default=8, gt=0, le=60)
    llm_circuit_breaker_enabled: bool = True
    llm_circuit_breaker_threshold: int = Field(default=3, ge=1, le=20)
    llm_circuit_breaker_cooldown_seconds: float = Field(default=30.0, gt=0, le=600)
    llm_max_input_chars: int = Field(default=80_000, ge=1000, le=500_000)
    llm_max_resume_segments: int = Field(default=4, ge=1, le=20)
    llm_resume_output_tokens: int = Field(default=4096, ge=256, le=8192)
    llm_job_output_tokens: int = Field(default=2048, ge=128, le=4096)
    llm_match_output_tokens: int = Field(default=2048, ge=128, le=4096)
    llm_provider_max_concurrency: int = Field(default=2, ge=1, le=32)
    llm_provider_requests_per_minute: int = Field(default=30, ge=1, le=600)
    llm_provider_gate_enabled: bool | None = None
    llm_provider_lease_seconds: int | None = Field(default=None, ge=5, le=3600)
    llm_provider_timeout_drain_seconds: int = Field(default=10, ge=0, le=600)
    llm_request_claims_enabled: bool | None = None
    llm_requests_enabled: bool = True
    llm_response_cache_days: int = Field(default=30, ge=1, le=365)
    llm_batch_max_http_requests: int | None = Field(default=None, ge=1, le=10000)
    deepseek_currency: str | None = None
    deepseek_input_price_per_million: Decimal | None = Field(default=None, ge=0)
    deepseek_output_price_per_million: Decimal | None = Field(default=None, ge=0)
    deepseek_batch_budget: Decimal | None = Field(default=None, gt=0)
    fallback_currency: str | None = None
    fallback_input_price_per_million: Decimal | None = Field(default=None, ge=0)
    fallback_output_price_per_million: Decimal | None = Field(default=None, ge=0)
    fallback_batch_budget: Decimal | None = Field(default=None, gt=0)
    resume_task_soft_time_limit_seconds: int = Field(default=300, ge=30, le=3600)
    resume_task_hard_time_limit_seconds: int = Field(default=330, ge=31, le=3660)
    processing_lease_seconds: int = Field(default=600, ge=60, le=7200)
    processing_max_recoveries: int = Field(default=2, ge=0, le=20)

    embedding_model_name: str = "BAAI/bge-m3"
    embedding_model_path: Path | None = None
    embedding_model_version: str = "bge-m3-v1"
    embedding_local_files_only: bool = True
    embedding_batch_size: int = Field(default=32, ge=1, le=256)
    embedding_partial_threshold: float = Field(default=0.55, ge=-1, le=1)
    embedding_match_threshold: float = Field(default=0.78, ge=-1, le=1)

    @model_validator(mode="after")
    def validate_secrets(self) -> "Settings":
        # Unit-test settings stay isolated by default, while an explicit opt-in
        # permits true Redis/PostgreSQL integration tests under APP_ENV=test.
        if self.llm_provider_gate_enabled is None:
            self.llm_provider_gate_enabled = self.app_env != "test"
        if self.llm_request_claims_enabled is None:
            self.llm_request_claims_enabled = self.app_env != "test"
        if self.llm_provider_lease_seconds is None:
            self.llm_provider_lease_seconds = max(
                30,
                int(self.llm_total_timeout_seconds + self.llm_provider_timeout_drain_seconds + 5),
            )
        if self.llm_provider_lease_seconds <= (
            self.llm_total_timeout_seconds + self.llm_provider_timeout_drain_seconds
        ):
            raise ValueError(
                "Provider lease must exceed the HTTP timeout plus the timeout drain window"
            )
        if self.app_env == "production" and len(self.jwt_secret_key.get_secret_value()) < 32:
            raise ValueError("JWT_SECRET_KEY must contain at least 32 characters in production")
        if self.embedding_partial_threshold >= self.embedding_match_threshold:
            raise ValueError("Embedding partial threshold must be lower than match threshold")
        if self.llm_fallback_enabled and not all([
            self.llm_fallback_api_key,
            self.llm_fallback_base_url,
            self.llm_fallback_model,
        ]):
            raise ValueError("Fallback LLM requires API key, base URL, and model")
        if self.resume_task_hard_time_limit_seconds <= self.resume_task_soft_time_limit_seconds:
            raise ValueError("Resume task hard time limit must exceed soft time limit")
        if self.llm_operation_timeout_seconds >= self.resume_task_soft_time_limit_seconds:
            raise ValueError("LLM operation timeout must be lower than the task soft time limit")
        if self.llm_total_timeout_seconds > self.llm_operation_timeout_seconds:
            raise ValueError("Single LLM request timeout cannot exceed operation timeout")
        if self.processing_lease_seconds <= self.resume_task_hard_time_limit_seconds:
            raise ValueError("Processing lease must exceed the task hard time limit")
        for value in (self.deepseek_currency, self.fallback_currency):
            if value is not None and (len(value) != 3 or not value.isalpha() or value != value.upper()):
                raise ValueError("LLM currency codes must be uppercase ISO-style three-letter codes")
        return self

    @property
    def uploads_path(self) -> Path:
        return self.storage_root / "uploads"

    @property
    def quarantine_path(self) -> Path:
        return self.storage_root / "quarantine"


@lru_cache
def get_settings() -> Settings:
    return Settings()

