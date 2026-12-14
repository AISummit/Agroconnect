"""Typed, environment-driven configuration for AGROCONNECT AI.

Every external integration is optional: when a credential is absent the
platform uses an explicitly-labelled fallback (see ``runtime_mode``), never a
silently mocked production path.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
import json
from typing import Annotated, Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
REPO_DIR = BACKEND_DIR.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(str(REPO_DIR / ".env"), str(BACKEND_DIR / ".env")),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # ---- platform ------------------------------------------------------- #
    app_name: str = "AGROCONNECT AI"
    environment: Literal["development", "test", "production"] = "development"
    debug: bool = True
    api_v1_prefix: str = "/api/v1"
    demo_mode: bool = True
    demo_reset_on_start: bool = False
    public_base_url: str = "http://localhost:8000"
    frontend_base_url: str = "http://localhost:3000"
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: [
            "http://localhost:3000",
            "http://127.0.0.1:3000",
            "http://localhost:8081",
            "http://localhost:19006",
        ]
    )

    # ---- database ------------------------------------------------------- #
    database_url: str = f"sqlite:///{BACKEND_DIR / 'agroconnect.db'}"
    db_echo: bool = False
    db_pool_size: int = 10
    db_max_overflow: int = 20

    # ---- auth ----------------------------------------------------------- #
    jwt_secret: str = "dev-only-change-me-7f3a1c9b2e5d"
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 60
    refresh_token_days: int = 14
    password_min_length: int = 8
    max_login_attempts: int = 8
    login_lockout_minutes: int = 15
    mfa_issuer: str = "AGROCONNECT AI"

    # ---- infrastructure ------------------------------------------------- #
    redis_url: str | None = None
    celery_broker_url: str | None = None
    celery_result_backend: str | None = None
    jobs_eager: bool = True
    rate_limit_per_minute: int = 240
    rate_limit_auth_per_minute: int = 30

    # ---- storage -------------------------------------------------------- #
    storage_backend: Literal["local", "s3"] = "local"
    upload_dir: str = str(BACKEND_DIR / "uploads")
    max_upload_bytes: int = 5 * 1024 * 1024
    s3_bucket: str | None = None
    s3_region: str | None = None
    s3_endpoint_url: str | None = None
    s3_access_key_id: str | None = None
    s3_secret_access_key: str | None = None
    s3_public_base_url: str | None = None

    # ---- AI ------------------------------------------------------------- #
    llm_provider: Literal["heuristic", "openai", "anthropic", "openai_compatible"] = "heuristic"
    llm_model: str = "gpt-4o-mini"
    llm_api_key: str | None = None
    llm_base_url: str | None = None
    llm_temperature: float = 0.2
    llm_timeout_seconds: float = 30.0
    llm_max_tokens: int = 1200
    vision_provider: Literal["heuristic", "openai"] = "heuristic"
    vision_model: str = "gpt-4o-mini"
    agent_max_retries: int = 2
    agent_timeout_seconds: float = 20.0
    agent_checkpoint_backend: Literal["db", "memory"] = "db"

    # ---- market data ---------------------------------------------------- #
    market_data_provider: Literal["seed", "remote"] = "seed"
    market_data_url: str | None = None
    market_data_max_age_hours: int = 72

    # ---- payments ------------------------------------------------------- #
    payment_provider: Literal["demo", "paystack", "flutterwave"] = "demo"
    paystack_secret_key: str | None = None
    paystack_public_key: str | None = None
    paystack_webhook_secret: str | None = None
    flutterwave_secret_key: str | None = None
    flutterwave_webhook_hash: str | None = None
    payment_callback_url: str = "http://localhost:3000/payments/callback"

    # ---- messaging ------------------------------------------------------ #
    whatsapp_phone_number_id: str | None = None
    whatsapp_token: str | None = None
    whatsapp_app_secret: str | None = None
    whatsapp_verify_token: str = "agroconnect-verify"
    whatsapp_api_version: str = "v21.0"
    whatsapp_dry_run: bool = True
    sms_provider: Literal["console", "termii", "twilio"] = "console"
    termii_api_key: str | None = None
    termii_sender_id: str = "AGROCONN"
    twilio_account_sid: str | None = None
    twilio_auth_token: str | None = None
    twilio_from_number: str | None = None
    email_provider: Literal["console", "smtp"] = "console"
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_user: str | None = None
    smtp_password: str | None = None
    smtp_from: str = "no-reply@agroconnect.local"
    fcm_server_key: str | None = None
    fcm_project_id: str | None = None

    # ---- maps ----------------------------------------------------------- #
    maps_provider: Literal["internal", "google", "osm"] = "internal"
    google_maps_api_key: str | None = None
    osm_route_url: str | None = None
    default_fuel_price_ngn: float = 1250.0
    logistics_cost_per_km_per_tonne: float = 42.0
    logistics_base_fee: float = 7500.0

    # ---- observability --------------------------------------------------
    log_level: str = "INFO"
    log_json: bool = False
    sentry_dsn: str | None = None
    request_id_header: str = "X-Request-ID"

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, v):  # pragma: no cover - env parsing helper
        """Accept either a JSON array or a comma-separated list.

        ``NoDecode`` keeps pydantic-settings from JSON-decoding the raw value
        first, so ``CORS_ORIGINS=http://a,http://b`` in ``.env`` works as-is.
        """
        if isinstance(v, str):
            raw = v.strip()
            if raw.startswith("["):
                try:
                    parsed = json.loads(raw)
                except json.JSONDecodeError:
                    parsed = None
                if isinstance(parsed, list):
                    return [str(item).strip() for item in parsed if str(item).strip()]
            return [item.strip() for item in raw.split(",") if item.strip()]
        return v

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    @property
    def runtime_mode(self) -> dict[str, str]:
        """Explicit label of which providers are live vs labelled fallback."""
        return {
            "llm": "live" if self.llm_provider != "heuristic" and self.llm_api_key else "deterministic_fallback",
            "vision": "live" if self.vision_provider != "heuristic" and self.llm_api_key else "deterministic_fallback",
            "payments": self.payment_provider if self.payment_provider != "demo" else "sandbox_demo",
            "whatsapp": "live" if (self.whatsapp_token and self.whatsapp_phone_number_id) else "dry_run",
            "sms": self.sms_provider,
            "email": self.email_provider,
            "maps": self.maps_provider,
            "storage": self.storage_backend,
            "queue": "celery" if self.celery_broker_url else "in_process",
        }


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
