"""Application settings, loaded from environment variables (12-factor style).

Every knob has a safe default for local development; production deployments are
expected to override secrets and the database URL through the environment.
"""

from __future__ import annotations

import os
import secrets
import shutil
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]

_DEV_JWT_SECRET = "dev-insecure-secret-change-me-not-for-production"  # noqa: S105 - rejected in production


def _default_tesseract() -> str | None:
    found = shutil.which("tesseract")
    if found:
        return found
    win_default = Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe")
    return str(win_default) if win_default.exists() else None


def _default_ocr_workers() -> int:
    cpus = os.cpu_count() or 2
    return max(1, min(cpus - 1, 4))


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"), env_file_encoding="utf-8", extra="ignore",
        env_ignore_empty=True,  # `OCR_WORKERS=` in a .env file means "use the default", not an empty value
    )

    # --- General -----------------------------------------------------------
    app_name: str = "Verity Document Intelligence"
    environment: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"
    log_json: bool = True

    # --- Storage / database --------------------------------------------------
    data_dir: Path = BACKEND_DIR / "data"
    database_url: str = ""  # default derived from data_dir (SQLite) when empty
    db_pool_size: int = 10
    db_echo: bool = False

    # --- Uploads -------------------------------------------------------------
    max_upload_mb: int = 200
    max_files_per_upload: int = 50
    max_pdf_pages: int = 3000
    max_image_pixels: int = 150_000_000
    max_spreadsheet_rows: int = 250_000
    max_zip_uncompressed_mb: int = 600

    # --- Auth / security -----------------------------------------------------
    jwt_secret: str = _DEV_JWT_SECRET
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 480
    cookie_name: str = "verity_session"
    cookie_secure: bool = False
    admin_email: str = "admin@verity.local"
    admin_password: str = "ChangeMe!2024"  # noqa: S105 - dev default, rejected in production
    seed_demo_users: bool = True
    cors_origins: Annotated[list[str], NoDecode] = ["http://localhost:3000", "http://127.0.0.1:3000"]
    rate_limit_per_minute: int = 600
    upload_rate_limit_per_minute: int = 60
    login_rate_limit_per_minute: int = 10
    metrics_enabled: bool = True
    trust_proxy_headers: bool = False  # honour X-Forwarded-For (only behind a trusted reverse proxy)
    proxy_hops: int = 1  # trusted proxies in front of the API; the client is this many entries from the right

    # --- OCR -----------------------------------------------------------------
    tesseract_cmd: str | None = Field(default_factory=_default_tesseract)
    ocr_lang: str = "eng"
    ocr_dpi: int = 300
    ocr_workers: int = Field(default_factory=_default_ocr_workers)
    ocr_min_confidence_retry: float = 72.0
    pdf_text_min_chars: int = 40

    # --- Extraction / LLM ----------------------------------------------------
    extraction_mode: Literal["auto", "heuristic", "llm", "hybrid"] = "auto"
    anthropic_api_key: str | None = None
    llm_model: str = "claude-opus-5-5"
    llm_effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"
    llm_max_tokens: int = 16000
    llm_timeout_s: float = 180.0
    llm_max_retries: int = 2
    llm_server_fallback: bool = True
    llm_max_input_chars: int = 120_000
    # use credentials resolved by the SDK itself (e.g. `ant auth login` profile) when no key is set
    llm_use_sdk_credentials: bool = False
    llm_vision_max_pages: int = 4  # attach page images for low-confidence OCR segments up to this size
    llm_vision_ocr_threshold: float = 85.0
    llm_concurrency: int = 2

    # --- Embeddings / search -------------------------------------------------
    embedding_provider: Literal["fastembed", "hash"] = "fastembed"
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_dim: int = 384
    embedding_cache_dir: Path = BACKEND_DIR.parent / ".cache" / "fastembed"
    chunk_chars: int = 1200
    chunk_overlap: int = 200

    # --- Worker / jobs -------------------------------------------------------
    embedded_worker: bool = True  # run the worker inside the API process (single-command local setup)
    worker_concurrency: int = 1
    inline_embed_max_chunks: int = 24  # longer documents get page vectors from a background job
    auto_migrate: bool = True
    worker_poll_interval_s: float = 1.0
    job_max_attempts: int = 3
    job_stale_after_s: int = 900
    job_backoff_base_s: float = 5.0

    # --- Validation ----------------------------------------------------------
    amount_tolerance_abs: Decimal = Decimal("0.02")
    amount_tolerance_rel: Decimal = Decimal("0")  # off: 1e-6 of a 1.2 M total would already hide a 1.22 error
    low_confidence_threshold: float = 0.6
    max_reasonable_tax_rate: Decimal = Decimal("0.35")

    # ------------------------------------------------------------------------
    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, v: object) -> object:
        if isinstance(v, str):
            return [o.strip() for o in v.split(",") if o.strip()]
        return v

    @model_validator(mode="after")
    def _derive_defaults(self) -> Settings:
        self.data_dir = Path(self.data_dir).resolve()
        if not self.database_url:
            self.database_url = f"sqlite:///{(self.data_dir / 'verity.db').as_posix()}"
        if self.anthropic_api_key is None:
            self.anthropic_api_key = os.environ.get("ANTHROPIC_API_KEY") or None
        if self.environment == "production":
            if self.jwt_secret == _DEV_JWT_SECRET or len(self.jwt_secret) < 32:
                raise ValueError("JWT_SECRET must be set to a random value of 32+ chars in production")
            if self.admin_password == "ChangeMe!2024":  # noqa: S105
                raise ValueError("ADMIN_PASSWORD must be changed in production")
        return self

    # --- Derived helpers -------------------------------------------------------
    @property
    def storage_dir(self) -> Path:
        return self.data_dir / "storage"

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    @property
    def llm_credentials_available(self) -> bool:
        return bool(self.anthropic_api_key or os.environ.get("ANTHROPIC_AUTH_TOKEN") or self.llm_use_sdk_credentials)

    @property
    def llm_enabled(self) -> bool:
        if self.extraction_mode == "heuristic":
            return False
        return self.llm_credentials_available

    @property
    def effective_extraction_mode(self) -> str:
        """The mode that will actually run, given available credentials."""
        if self.extraction_mode == "heuristic" or not self.llm_credentials_available:
            return "heuristic"
        if self.extraction_mode == "auto":
            return "hybrid"
        return self.extraction_mode

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024


@lru_cache
def get_settings() -> Settings:
    return Settings()


def reset_settings_cache() -> None:
    get_settings.cache_clear()


def random_secret() -> str:
    return secrets.token_urlsafe(48)
