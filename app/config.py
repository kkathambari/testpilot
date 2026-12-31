"""Typed application configuration, capability flags, and local token management."""

from __future__ import annotations

import ipaddress
import os
import secrets
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.runners.screenshot_privacy import DEFAULT_SENSITIVE_SELECTORS

# Named low-memory operating profiles for 8 GB Windows laptops
MEMORY_PROFILES: dict[str, dict[str, int]] = {
    "standard": {
        "warn_pct": 85,
        "suspend_pct": 90,
        "shutdown_pct": 95,
        "ai_context_tokens": 2048,
        "ai_case_batch": 2,
        "idle_timeout_seconds": 300,
    },
    "low_memory": {
        "warn_pct": 75,
        "suspend_pct": 85,
        "shutdown_pct": 92,
        "ai_context_tokens": 1536,
        "ai_case_batch": 1,
        "idle_timeout_seconds": 120,
    },
    "ultra_low": {
        "warn_pct": 70,
        "suspend_pct": 80,
        "shutdown_pct": 88,
        "ai_context_tokens": 1024,
        "ai_case_batch": 1,
        "idle_timeout_seconds": 60,
    },
}


def _is_loopback_host(host: str) -> bool:
    normalized = host.strip().lower().strip("[]")
    if normalized == "localhost":
        return True
    try:
        return ipaddress.ip_address(normalized).is_loopback
    except ValueError:
        return False


class Settings(BaseSettings):
    """Typed settings loaded from environment / .env with hard safety rails."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Loopback-only binding (NFR-02)
    app_host: str = Field(default="127.0.0.1")
    api_port: int = Field(default=8000, ge=1024, le=65535)
    ui_port: int = Field(default=8501, ge=1024, le=65535)

    # Local Ollama inference (Section 5.1)
    ollama_url: str = Field(default="http://127.0.0.1:11434")
    ollama_model: str = Field(default="qwen3:4b-instruct-2507-q4_K_M")
    ai_provider: Literal["ollama", "mock", "disabled"] = Field(default="disabled")

    # Storage paths (no hard-coded absolute paths; NFR-12)
    data_dir: Path = Field(default=Path("data"))
    db_url: str = Field(default="")

    # Display timezone (all DB timestamps stored in UTC; NFR-12)
    app_timezone: str = Field(default="Asia/Kolkata")

    # AI resource budgets (8 GB RAM CPU-first baseline; NFR-03, NFR-05)
    ai_context_tokens: int = Field(default=2048, ge=512, le=32768)
    ai_max_output_tokens: int = Field(default=768, ge=128, le=4096)
    ai_keep_alive: str = Field(default="5m", max_length=32)
    ai_timeout_seconds: int = Field(default=180, ge=10, le=600)
    ai_case_batch: int = Field(default=2, ge=1, le=10)
    ai_temperature: float = Field(default=0.2, ge=0.0, le=1.0)
    ai_mentor_model: str = Field(default="", max_length=128)

    # Worker, memory safeguard & automation limits (NFR-03, NFR-05; 8 GB Windows baseline)
    max_active_jobs: int = Field(default=1, ge=1, le=1)
    environment_mode: Literal["production", "development", "test"] = Field(default="production")
    memory_profile: Literal["standard", "low_memory", "ultra_low", "custom"] = Field(default="standard")
    memory_safeguards_enabled: bool = Field(default=True)
    memory_warn_pct: int = Field(default=85, ge=50, le=99)
    memory_suspend_pct: int = Field(default=90, ge=55, le=99)
    memory_shutdown_pct: int = Field(default=95, ge=60, le=100)
    emergency_cleanup_enabled: bool = Field(default=True)
    job_lease_seconds: int = Field(default=240, ge=30, le=1800)
    run_step_timeout_seconds: int = Field(default=30, ge=5, le=300)
    run_timeout_seconds: int = Field(default=300, ge=30, le=1800)
    approval_ttl_minutes: int = Field(default=15, ge=1, le=60)

    # Screenshot privacy masking (default ON; protects password/token/sensitive elements)
    screenshot_mask_sensitive: bool = Field(default=True)
    screenshot_mask_selectors: str = Field(default="")
    screenshot_mask_color: str = Field(default="#1f2937", max_length=32)

    # In-memory staging Playwright auth state TTL (never written to disk/DB; v1.1.0)
    auth_state_ttl_seconds: int = Field(default=14400, ge=60, le=86400)

    # Upload & retention limits (Section 11)
    max_upload_mb: int = Field(default=10, ge=1, le=50)
    max_image_mb: int = Field(default=5, ge=1, le=20)
    max_log_or_pdf_evidence_mb: int = Field(default=20, ge=1, le=50)
    max_extracted_chars: int = Field(default=200_000, ge=1000, le=1_000_000)
    max_pdf_pages: int = Field(default=100, ge=1, le=500)
    evidence_retention_days: int = Field(default=30, ge=1, le=3650)

    # Capability flags (SRS v2.0 phases disabled until verified)
    enable_browser: bool = Field(default=False)
    enable_ui_checks: bool = Field(default=False)
    enable_api_lab: bool = Field(default=False)
    enable_reporting: bool = Field(default=False)
    enable_agent: bool = Field(default=False)
    enable_automation: bool = Field(default=False)
    enable_android: bool = Field(default=False)
    enable_vision: bool = Field(default=False)

    # Hard safety rails (not user-overridable in baseline; Section 13)
    enable_telemetry: bool = Field(default=False)
    allow_production: bool = Field(default=False)

    # Local API bearer token (auto-generated if empty; NFR-02)
    app_token: str = Field(default="")

    # Internal testing flag (do not set in production usage)
    inline_jobs: bool = Field(default=False)

    @field_validator("app_host")
    @classmethod
    def validate_loopback_host(cls, v: str) -> str:
        if not _is_loopback_host(v):
            raise ValueError("APP_HOST must be a loopback address (127.0.0.1, localhost, or ::1).")
        return v

    @field_validator("ollama_url")
    @classmethod
    def validate_loopback_ollama(cls, v: str) -> str:
        parsed = urlparse(v.strip())
        if parsed.scheme not in {"http", "https"}:
            raise ValueError("OLLAMA_URL must use http or https scheme.")
        if not parsed.hostname or not _is_loopback_host(parsed.hostname):
            raise ValueError(
                "OLLAMA_URL must point to a loopback host (127.0.0.1/localhost) in baseline mode."
            )
        return v.rstrip("/")

    @field_validator("app_timezone")
    @classmethod
    def validate_timezone(cls, v: str) -> str:
        try:
            ZoneInfo(v)
        except ZoneInfoNotFoundError as exc:
            raise ValueError(f"Unknown IANA timezone: {v}") from exc
        return v

    @field_validator("enable_telemetry", "allow_production")
    @classmethod
    def enforce_hard_false(cls, v: bool) -> bool:
        if v:
            raise ValueError(
                "Telemetry and production execution are disabled in SRS v2.0 baseline."
            )
        return False

    @field_validator("emergency_cleanup_enabled")
    @classmethod
    def enforce_emergency_cleanup_true(cls, v: bool) -> bool:
        if not v:
            raise ValueError(
                "Emergency browser cleanup cannot be disabled in production."
            )
        return True

    def effective_memory_thresholds(self) -> tuple[int, int, int]:
        """Resolve (warn_pct, suspend_pct, shutdown_pct) from active memory_profile."""
        if self.memory_profile in MEMORY_PROFILES:
            prof = MEMORY_PROFILES[self.memory_profile]
            return prof["warn_pct"], prof["suspend_pct"], prof["shutdown_pct"]
        warn = min(self.memory_warn_pct, self.memory_suspend_pct - 1)
        susp = min(self.memory_suspend_pct, self.memory_shutdown_pct - 1)
        return warn, susp, self.memory_shutdown_pct

    def effective_memory_profile_spec(self) -> dict[str, object]:
        warn, susp, shut = self.effective_memory_thresholds()
        prof = MEMORY_PROFILES.get(self.memory_profile)
        return {
            "profile": self.memory_profile,
            "safeguards_enabled": self.memory_safeguards_enabled,
            "emergency_cleanup_enforced": True
            if self.environment_mode == "production"
            else self.emergency_cleanup_enabled,
            "warn_pct": warn,
            "suspend_pct": susp,
            "shutdown_pct": shut,
            "ai_context_tokens": prof["ai_context_tokens"] if prof else self.ai_context_tokens,
            "ai_case_batch": prof["ai_case_batch"] if prof else self.ai_case_batch,
            "idle_timeout_seconds": prof["idle_timeout_seconds"] if prof else 300,
        }

    def effective_screenshot_mask_selectors(self) -> list[str]:
        """Return configured comma-separated selectors or built-in sensitive field defaults."""
        if self.screenshot_mask_selectors.strip():
            return [s.strip() for s in self.screenshot_mask_selectors.split(",") if s.strip()]
        return list(DEFAULT_SENSITIVE_SELECTORS)

    @property
    def resolved_data_dir(self) -> Path:
        return self.data_dir.resolve()

    @property
    def resolved_db_url(self) -> str:
        if self.db_url:
            return self.db_url
        db_path = self.resolved_data_dir / "testpilot.db"
        return f"sqlite:///{db_path.as_posix()}"

    @property
    def attachments_dir(self) -> Path:
        return self.resolved_data_dir / "attachments"

    @property
    def sources_dir(self) -> Path:
        return self.resolved_data_dir / "sources"

    @property
    def exports_dir(self) -> Path:
        return self.resolved_data_dir / "exports"

    @property
    def backups_dir(self) -> Path:
        return self.resolved_data_dir / "backups"

    @property
    def token_file(self) -> Path:
        return self.resolved_data_dir / ".app_token"

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    def ensure_directories(self) -> None:
        for path in (
            self.resolved_data_dir,
            self.attachments_dir,
            self.sources_dir,
            self.exports_dir,
            self.backups_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)

    def get_or_create_token(self) -> str:
        """Return configured APP_TOKEN or load/create a random per-install token."""
        if self.app_token and len(self.app_token) >= 16:
            return self.app_token
        self.ensure_directories()
        if self.token_file.exists():
            token = self.token_file.read_text(encoding="utf-8").strip()
            if len(token) >= 16:
                return token
        token = secrets.token_urlsafe(32)
        tmp = self.token_file.with_suffix(".tmp")
        tmp.write_text(token, encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, self.token_file)
        return token

    def capabilities(self) -> dict[str, object]:
        """Safe non-secret capability flags for UI & health diagnostics (SRS v2.0)."""
        from app.ai.prompts import PROMPT_VERSION

        return {
            "srs_version": "2.0",
            "phase_1_manual_qa": True,
            "ai_generation_status": "experimental",
            "nfr_07_ai_quality_gate": "unmet_experimental",
            "prompt_version": PROMPT_VERSION,
            "phase_2_browser": self.enable_browser,
            "phase_3_ui_checks": self.enable_ui_checks,
            "phase_4_api_lab": self.enable_api_lab,
            "phase_5_reporting": self.enable_reporting,
            "phase_6_agent": self.enable_agent,
            "enable_automation": self.enable_automation,
            "enable_android": self.enable_android,
            "enable_vision": self.enable_vision,
            "telemetry_enabled": False,
            "production_allowed": False,
            "ai_provider": self.ai_provider,
            "ollama_url": self.ollama_url,
            "ollama_model": self.ollama_model,
            "ai_case_batch": self.ai_case_batch,
            "ai_context_tokens": self.ai_context_tokens,
            "memory_profile": self.memory_profile,
            "memory_safeguards_enabled": self.memory_safeguards_enabled,
            "emergency_cleanup_enforced": True
            if self.environment_mode == "production"
            else self.emergency_cleanup_enabled,
            "screenshot_mask_sensitive": self.screenshot_mask_sensitive,
            "timezone": self.app_timezone,
        }


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    settings = Settings()
    settings.ensure_directories()
    return settings
