"""Configuration management for ChangeImpact Forge AI engine."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent
PLACEHOLDER_API_KEY = "your_openai_api_key_here"
GEMINI_OPENAI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"


@dataclass(frozen=True)
class Settings:
    """Runtime settings loaded from environment variables."""

    openai_api_key: str | None
    openai_model: str = "gpt-4o-mini"
    openai_base_url: str | None = None
    openai_timeout_seconds: float = 60.0
    openai_max_retries: int = 2

    def require_openai_api_key(self) -> str:
        """Return a configured LLM API key or raise a clear configuration error."""
        key = (self.openai_api_key or "").strip()
        if not key or key == PLACEHOLDER_API_KEY:
            raise ValueError(
                "OPENAI_API_KEY (or GEMINI_API_KEY) is missing or still set to the placeholder value. "
                "Add a valid key to your local .env file or environment."
            )
        return key


def _parse_positive_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    value = float(raw)
    if value <= 0:
        raise ValueError(f"{name} must be positive, got {value}")
    return value


def _parse_non_negative_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    value = int(raw)
    if value < 0:
        raise ValueError(f"{name} must be non-negative, got {value}")
    return value


def load_settings(env_path: Path | None = None) -> Settings:
    """Load environment configuration from .env (if present) and OS env vars."""
    target = env_path if env_path is not None else PROJECT_ROOT / ".env"
    if target.is_file():
        load_dotenv(dotenv_path=target, override=False)

    openai_key = (os.getenv("OPENAI_API_KEY") or "").strip()
    gemini_key = (os.getenv("GEMINI_API_KEY") or "").strip()
    api_key = openai_key or gemini_key or None

    raw_base_url = (os.getenv("OPENAI_BASE_URL") or "").strip()
    if raw_base_url:
        base_url: str | None = raw_base_url
    elif not openai_key and gemini_key:
        base_url = GEMINI_OPENAI_BASE_URL
    else:
        base_url = None

    default_model = "gemini-3.5-flash-lite" if base_url == GEMINI_OPENAI_BASE_URL else "gpt-4o-mini"
    model = (os.getenv("OPENAI_MODEL") or default_model).strip()
    timeout_seconds = _parse_positive_float("OPENAI_TIMEOUT_SECONDS", 60.0)
    max_retries = _parse_non_negative_int("OPENAI_MAX_RETRIES", 2)

    return Settings(
        openai_api_key=api_key,
        openai_model=model,
        openai_base_url=base_url,
        openai_timeout_seconds=timeout_seconds,
        openai_max_retries=max_retries,
    )


def redact_secrets(text: str) -> str:
    """Mask known API key patterns and configured credentials in logs or reports."""
    if not text:
        return text
    import re

    redacted = text
    for env_name in ("OPENAI_API_KEY", "GEMINI_API_KEY"):
        secret = (os.getenv(env_name) or "").strip()
        if secret and secret != PLACEHOLDER_API_KEY and secret in redacted:
            redacted = redacted.replace(secret, "[REDACTED]")
    redacted = re.sub(r"\bsk-[A-Za-z0-9_-]{10,}\b", "[REDACTED_KEY]", redacted)
    redacted = re.sub(r"\bAQ\.[A-Za-z0-9_-]{10,}\b", "[REDACTED_KEY]", redacted)
    redacted = re.sub(r"\bAIza[A-Za-z0-9_-]{10,}\b", "[REDACTED_KEY]", redacted)
    return redacted
