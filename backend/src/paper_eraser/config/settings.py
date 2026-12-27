"""Typed configuration contracts and environment loader.

Security rules (see AGENTS.md & docs/kb/03-textin-api-and-security.md):
  - Never hardcode real TEXTIN_APP_ID or TEXTIN_SECRET_CODE values.
  - Redact sensitive fields in ``__repr__`` so logs cannot leak secrets.
  - Default provider to ``mock`` when unspecified so offline runs stay safe.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

from dotenv import load_dotenv

from paper_eraser.domain.errors import ConfigurationError
from paper_eraser.domain.models import ClientUploadConstraints, PreprocessOptions

DEFAULT_TEXTIN_ENDPOINT = "https://api.textin.com/ai/service/v1/handwritten_erase"


def load_dotenv_into_env(env_path: Path | str = ".env", *, override: bool = False) -> bool:
    """Load literal values from a local .env file into the process environment."""
    return load_dotenv(dotenv_path=env_path, override=override, interpolate=False)


@dataclass(frozen=True, slots=True)
class TextInSettings:
    """Configuration contract for the TextIn ``handwritten_erase`` provider."""

    endpoint: str = DEFAULT_TEXTIN_ENDPOINT
    app_id: str = field(default="", repr=False)
    secret_code: str = field(default="", repr=False)
    timeout_seconds: float = 45.0
    max_retries: int = 2
    retry_backoff_seconds: float = 1.0

    def __repr__(self) -> str:
        app_id_mask = "***" if self.app_id else "<empty>"
        secret_mask = "***" if self.secret_code else "<empty>"
        return (
            f"TextInSettings(endpoint={self.endpoint!r}, "
            f"app_id={app_id_mask!r}, secret_code={secret_mask!r}, "
            f"timeout_seconds={self.timeout_seconds!r}, "
            f"max_retries={self.max_retries!r})"
        )

    def validate_for_live_call(self) -> None:
        """Ensure credentials, endpoint trust, and timeout bounds are valid for TextIn."""
        if not self.app_id.strip() or not self.secret_code.strip():
            raise ConfigurationError(
                "TEXTIN_APP_ID and TEXTIN_SECRET_CODE must be configured via environment "
                "variables when using the live TextIn provider."
            )
        parsed = urlparse(self.endpoint.strip())
        if (
            parsed.scheme.lower() != "https"
            or (parsed.hostname or "").lower() != "api.textin.com"
            or parsed.username is not None
            or parsed.password is not None
            or bool(parsed.query)
            or bool(parsed.fragment)
        ):
            raise ConfigurationError(
                "TEXTIN_ENDPOINT must be a clean https://api.textin.com URL without "
                "embedded credentials or query parameters."
            )
        if self.timeout_seconds <= 0:
            raise ConfigurationError("TEXTIN_TIMEOUT_SECONDS must be positive.")
        if self.max_retries < 0:
            raise ConfigurationError("TEXTIN_MAX_RETRIES must be >= 0.")


@dataclass(frozen=True, slots=True)
class PreprocessSettings:
    """Default preprocessing limits loaded from environment."""

    max_long_edge_px: int = 2400
    max_payload_mb: int = 8
    jpeg_quality: int = 90

    def to_options(self) -> PreprocessOptions:
        return PreprocessOptions(
            max_long_edge_px=self.max_long_edge_px,
            max_payload_bytes=self.max_payload_mb * 1024 * 1024,
            jpeg_quality=self.jpeg_quality,
        )

    def to_upload_constraints(self) -> ClientUploadConstraints:
        return ClientUploadConstraints(
            max_upload_bytes=self.max_payload_mb * 1024 * 1024,
            recommended_max_long_edge_px=self.max_long_edge_px,
            recommended_jpeg_quality=self.jpeg_quality,
        )


@dataclass(frozen=True, slots=True)
class AppSettings:
    """Top-level application settings."""

    app_env: str = "development"
    log_level: str = "INFO"
    eraser_provider: str = "mock"  # "mock" | "textin"
    api_host: str = "127.0.0.1"
    api_port: int = 8000
    public_base_url: str = ""
    artifact_ttl_seconds: int = 1800
    textin: TextInSettings = field(default_factory=TextInSettings)
    preprocess: PreprocessSettings = field(default_factory=PreprocessSettings)

    def build_artifact_url_prefix(self, route_prefix: str = "/api/v1/artifacts") -> str:
        """Build an absolute URL prefix for mobile clients or fall back to relative path."""
        normalized_route = "/" + route_prefix.strip("/")
        base = self.public_base_url.strip().rstrip("/")
        if not base:
            return normalized_route
        return f"{base}{normalized_route}"

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> AppSettings:
        """Load settings from an environment mapping (defaults to ``os.environ``)."""
        source = os.environ if env is None else env
        provider = source.get("ERASER_PROVIDER", "mock").strip().lower()
        if provider not in {"mock", "textin"}:
            raise ConfigurationError(
                f"Unsupported ERASER_PROVIDER '{provider}'. Expected 'mock' or 'textin'."
            )

        textin_settings = TextInSettings(
            endpoint=source.get("TEXTIN_ENDPOINT", DEFAULT_TEXTIN_ENDPOINT).strip(),
            app_id=source.get("TEXTIN_APP_ID", ""),
            secret_code=source.get("TEXTIN_SECRET_CODE", ""),
            timeout_seconds=float(source.get("TEXTIN_TIMEOUT_SECONDS", "45")),
            max_retries=int(source.get("TEXTIN_MAX_RETRIES", "2")),
            retry_backoff_seconds=float(source.get("TEXTIN_RETRY_BACKOFF_SECONDS", "1.0")),
        )
        preprocess_settings = PreprocessSettings(
            max_long_edge_px=int(source.get("PREPROCESS_MAX_LONG_EDGE_PX", "2400")),
            max_payload_mb=int(source.get("PREPROCESS_MAX_PAYLOAD_MB", "8")),
            jpeg_quality=int(source.get("PREPROCESS_JPEG_QUALITY", "90")),
        )
        return cls(
            app_env=source.get("APP_ENV", "development").strip(),
            log_level=source.get("APP_LOG_LEVEL", "INFO").strip().upper(),
            eraser_provider=provider,
            api_host=source.get("API_HOST", "127.0.0.1").strip(),
            api_port=int(source.get("API_PORT", "8000")),
            public_base_url=source.get("PUBLIC_BASE_URL", "").strip().rstrip("/"),
            artifact_ttl_seconds=int(source.get("ARTIFACT_TTL_SECONDS", "1800")),
            textin=textin_settings,
            preprocess=preprocess_settings,
        )
