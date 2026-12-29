"""Typed configuration contracts and environment loader.

Security rules (see AGENTS.md & docs/kb/03-textin-api-and-security.md):
  - Never hardcode real TEXTIN_APP_ID or TEXTIN_SECRET_CODE values.
  - Redact sensitive fields in ``__repr__`` so logs cannot leak secrets.
  - Default provider to ``mock`` when unspecified so offline runs stay safe.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

from dotenv import load_dotenv

from paper_eraser.domain.errors import ConfigurationError
from paper_eraser.domain.models import ClientUploadConstraints, PreprocessOptions

DEFAULT_TEXTIN_ENDPOINT = "https://api.textin.com/ai/service/v1/handwritten_erase"
DEFAULT_AUTH_DB_PATH = "tmp/paper_eraser_auth.db"
DEFAULT_MISTAKE_DB_PATH = "tmp/paper_eraser_mistakes.db"
DEFAULT_MISTAKE_MEDIA_DIR = "tmp/mistakes_media"
_ROOT_PATH_SEGMENT = re.compile(r"[A-Za-z0-9._~-]+")


def _normalize_api_root_path(value: str) -> str:
    if not value.strip():
        return ""
    segments = [segment for segment in value.split("/") if segment]
    if any(
        not _ROOT_PATH_SEGMENT.fullmatch(segment) or segment in {".", ".."}
        for segment in segments
    ):
        raise ConfigurationError("API_ROOT_PATH must contain only URL path segments.")
    return "".join(f"/{segment}" for segment in segments)


def _parse_minimum_int(value: str, name: str, minimum: int) -> int:
    message = f"{name} must be an integer >= {minimum}."
    try:
        parsed = int(value)
    except ValueError:
        raise ConfigurationError(message) from None
    if parsed < minimum:
        raise ConfigurationError(message)
    return parsed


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
    api_root_path: str = ""
    preprocess_concurrency: int = 2
    gateway_access_token: str = field(default="", repr=False)
    max_in_flight_erases: int | None = None
    artifact_max_total_mb: int = 256
    auth_jwt_secret: str = field(default="", repr=False)
    auth_db_path: str = DEFAULT_AUTH_DB_PATH
    auth_token_ttl_seconds: int = 604800
    auth_rate_limit_max_attempts: int = 10
    auth_rate_limit_window_seconds: int = 60
    mistake_db_path: str = DEFAULT_MISTAKE_DB_PATH
    mistake_media_dir: str = DEFAULT_MISTAKE_MEDIA_DIR
    mistake_max_items_per_user: int = 500
    mistake_max_media_total_mb: int = 1024
    mistake_pdf_max_items: int = 50
    mistake_pdf_font_path: str = ""

    def __post_init__(self) -> None:
        token = self.gateway_access_token.strip()
        object.__setattr__(self, "gateway_access_token", token)
        jwt_secret = self.auth_jwt_secret.strip()
        object.__setattr__(self, "auth_jwt_secret", jwt_secret)
        if self.app_env.strip().lower() == "production" and self.eraser_provider == "textin":
            if len(token) < 16:
                raise ConfigurationError("GATEWAY_ACCESS_TOKEN must contain at least 16 characters.")
            if len(jwt_secret) < 32:
                raise ConfigurationError("AUTH_JWT_SECRET must contain at least 32 characters.")
        for name, value, minimum in (
            ("AUTH_TOKEN_TTL_SECONDS", self.auth_token_ttl_seconds, 60),
            ("AUTH_RATE_LIMIT_MAX_ATTEMPTS", self.auth_rate_limit_max_attempts, 1),
            ("AUTH_RATE_LIMIT_WINDOW_SECONDS", self.auth_rate_limit_window_seconds, 1),
            ("MISTAKE_MAX_ITEMS_PER_USER", self.mistake_max_items_per_user, 10),
            ("MISTAKE_MAX_MEDIA_TOTAL_MB", self.mistake_max_media_total_mb, 32),
            ("MISTAKE_PDF_MAX_ITEMS", self.mistake_pdf_max_items, 1),
        ):
            if type(value) is not int or value < minimum:
                raise ConfigurationError(f"{name} must be an integer >= {minimum}.")
        if self.mistake_pdf_max_items > 100:
            raise ConfigurationError("MISTAKE_PDF_MAX_ITEMS must be <= 100.")
        if not self.mistake_db_path.strip():
            raise ConfigurationError("MISTAKE_DB_PATH must be nonempty.")
        if not self.mistake_media_dir.strip():
            raise ConfigurationError("MISTAKE_MEDIA_DIR must be nonempty.")
        if not self.auth_db_path.strip():
            raise ConfigurationError("AUTH_DB_PATH must be nonempty.")
        if self.max_in_flight_erases is not None and self.max_in_flight_erases < 1:
            raise ConfigurationError("MAX_IN_FLIGHT_ERASES must be an integer >= 1.")
        if self.artifact_max_total_mb < 8:
            raise ConfigurationError("ARTIFACT_MAX_TOTAL_MB must be an integer >= 8.")

    def __repr__(self) -> str:
        masked = "***" if self.gateway_access_token else "<empty>"
        jwt_mask = "***" if self.auth_jwt_secret else "<empty>"
        return (
            f"AppSettings(app_env={self.app_env!r}, eraser_provider={self.eraser_provider!r}, "
            f"textin={self.textin!r}, gateway_access_token={masked!r}, "
            f"auth_jwt_secret={jwt_mask!r})"
        )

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
        in_flight = source.get("MAX_IN_FLIGHT_ERASES", "").strip()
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
            api_root_path=_normalize_api_root_path(source.get("API_ROOT_PATH", "")),
            preprocess_concurrency=_parse_minimum_int(
                source.get("PREPROCESS_CONCURRENCY", "2"), "PREPROCESS_CONCURRENCY", 1
            ),
            gateway_access_token=source.get("GATEWAY_ACCESS_TOKEN", ""),
            max_in_flight_erases=(
                _parse_minimum_int(in_flight, "MAX_IN_FLIGHT_ERASES", 1) if in_flight else None
            ),
            artifact_max_total_mb=_parse_minimum_int(
                source.get("ARTIFACT_MAX_TOTAL_MB", "256"), "ARTIFACT_MAX_TOTAL_MB", 8
            ),
            auth_jwt_secret=source.get("AUTH_JWT_SECRET", ""),
            auth_db_path=source.get("AUTH_DB_PATH", DEFAULT_AUTH_DB_PATH).strip(),
            auth_token_ttl_seconds=_parse_minimum_int(
                source.get("AUTH_TOKEN_TTL_SECONDS", "604800"), "AUTH_TOKEN_TTL_SECONDS", 60
            ),
            auth_rate_limit_max_attempts=_parse_minimum_int(
                source.get("AUTH_RATE_LIMIT_MAX_ATTEMPTS", "10"),
                "AUTH_RATE_LIMIT_MAX_ATTEMPTS", 1,
            ),
            auth_rate_limit_window_seconds=_parse_minimum_int(
                source.get("AUTH_RATE_LIMIT_WINDOW_SECONDS", "60"),
                "AUTH_RATE_LIMIT_WINDOW_SECONDS", 1,
            ),
            mistake_db_path=source.get("MISTAKE_DB_PATH", DEFAULT_MISTAKE_DB_PATH).strip(),
            mistake_media_dir=source.get("MISTAKE_MEDIA_DIR", DEFAULT_MISTAKE_MEDIA_DIR).strip(),
            mistake_max_items_per_user=_parse_minimum_int(
                source.get("MISTAKE_MAX_ITEMS_PER_USER", "500"), "MISTAKE_MAX_ITEMS_PER_USER", 10
            ),
            mistake_max_media_total_mb=_parse_minimum_int(
                source.get("MISTAKE_MAX_MEDIA_TOTAL_MB", "1024"), "MISTAKE_MAX_MEDIA_TOTAL_MB", 32
            ),
            mistake_pdf_max_items=_parse_minimum_int(
                source.get("MISTAKE_PDF_MAX_ITEMS", "50"), "MISTAKE_PDF_MAX_ITEMS", 1
            ),
            mistake_pdf_font_path=source.get("MISTAKE_PDF_FONT_PATH", "").strip(),
        )
