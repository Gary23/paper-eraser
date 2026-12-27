"""TextIn (handwritten_erase) provider adapter skeleton.

Implements the exact interface contract, header builder, base64 decoder, and
error-code mapping specified in ``docs/kb/03-textin-api-and-security.md``.
Actual HTTP transport is intentionally deferred (TODO) in Phase 1 architecture.
"""

from __future__ import annotations

import base64
import binascii
from collections.abc import Mapping
from typing import Any

from paper_eraser.config.settings import TextInSettings
from paper_eraser.domain.enums import ImageFormat
from paper_eraser.domain.errors import (
    InsufficientBalanceError,
    ProviderAuthError,
    ProviderClientError,
    ProviderResponseInvalidError,
    ProviderTransientError,
)
from paper_eraser.domain.models import ImagePayload, ProviderEraseOutput


def decode_textin_image_base64(encoded: str) -> bytes:
    """Decode TextIn ``result.image`` base64 string, stripping optional data URI prefix."""
    cleaned = encoded.strip()
    if not cleaned:
        raise ProviderResponseInvalidError("TextIn response contained empty result.image.")
    if cleaned.startswith("data:") and "," in cleaned:
        _, cleaned = cleaned.split(",", 1)
    try:
        return base64.b64decode(cleaned, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ProviderResponseInvalidError(
            "Failed to base64-decode TextIn result.image payload."
        ) from exc


class TextInEraserProvider:
    """Adapter skeleton for ``POST https://api.textin.com/ai/service/v1/handwritten_erase``."""

    def __init__(self, settings: TextInSettings) -> None:
        self._settings = settings

    @property
    def provider_name(self) -> str:
        return "textin"

    def build_headers(self) -> dict[str, str]:
        """Build TextIn authentication headers (never log the returned dict)."""
        self._settings.validate_for_live_call()
        return {
            "x-ti-app-id": self._settings.app_id,
            "x-ti-secret-code": self._settings.secret_code,
            "Content-Type": "application/octet-stream",
        }

    def parse_response_payload(
        self,
        payload: Mapping[str, Any],
        *,
        expected_format: ImageFormat = ImageFormat.JPEG,
        width: int | None = None,
        height: int | None = None,
    ) -> ProviderEraseOutput:
        """Validate TextIn JSON body, map error codes, and decode ``result.image``.

        Error mapping contract (docs/kb/03-textin-api-and-security.md):
          - ``code == 200`` -> success
          - ``code == 40003`` -> InsufficientBalanceError (fail-fast, retryable=False)
          - ``401 / 403 / 401xx`` -> ProviderAuthError (fail-fast, retryable=False)
          - other ``4xx / 4xxxx`` -> ProviderClientError (fail-fast, retryable=False)
          - ``5xx / 5xxxx`` -> ProviderTransientError (retryable=True)
        """
        request_id = str(payload.get("x_request_id") or "")
        raw_code = payload.get("code")
        message = str(payload.get("message") or "Unknown TextIn error")

        if not isinstance(raw_code, int):
            raise ProviderResponseInvalidError(
                "TextIn response missing integer 'code' field.",
                provider_request_id=request_id or None,
            )

        if raw_code != 200:
            self._raise_for_error_code(raw_code, message, request_id=request_id or None)

        result_obj = payload.get("result")
        if not isinstance(result_obj, Mapping) or not isinstance(result_obj.get("image"), str):
            raise ProviderResponseInvalidError(
                "TextIn response missing 'result.image' string.",
                provider_request_id=request_id or None,
            )

        image_bytes = decode_textin_image_base64(result_obj["image"])
        duration_ms = int(payload.get("duration") or 0)

        return ProviderEraseOutput(
            image=ImagePayload(
                content=image_bytes,
                image_format=expected_format,
                width=width,
                height=height,
            ),
            provider_name=self.provider_name,
            provider_request_id=request_id,
            provider_duration_ms=duration_ms,
        )

    @staticmethod
    def _raise_for_error_code(
        code: int,
        message: str,
        *,
        request_id: str | None,
    ) -> None:
        if code == 40003:
            raise InsufficientBalanceError(
                f"TextIn insufficient balance (code=40003): {message}",
                provider_request_id=request_id,
            )
        if code in {401, 403, 40101, 40102, 40103, 40301, 40302}:
            raise ProviderAuthError(
                f"TextIn authentication error (code={code}): {message}",
                provider_request_id=request_id,
            )
        if 400 <= code < 500 or 40000 <= code < 50000:
            raise ProviderClientError(
                f"TextIn client error (code={code}): {message}",
                provider_request_id=request_id,
            )
        if 500 <= code < 600 or 50000 <= code < 60000:
            raise ProviderTransientError(
                f"TextIn transient server error (code={code}): {message}",
                provider_request_id=request_id,
            )
        raise ProviderResponseInvalidError(
            f"Unexpected TextIn status code={code}: {message}",
            provider_request_id=request_id,
        )

    def erase(self, preprocessed_image: ImagePayload) -> ProviderEraseOutput:
        """Send preprocessed image binary to TextIn ``handwritten_erase``.

        TODO(phase1-impl): Implement HTTP transport using httpx:
          1. Build headers via ``self.build_headers()``;
          2. POST ``preprocessed_image.content`` to ``self._settings.endpoint``
             with ``timeout=self._settings.timeout_seconds`` (30s~60s);
          3. Apply finite exponential backoff retry ONLY on network timeouts
             or ``ProviderTransientError`` (HTTP 5xx);
          4. Fail fast on ``InsufficientBalanceError`` (40003) and 4xx errors;
          5. Log ``x_request_id`` and ``duration`` without logging headers/secrets;
          6. Parse JSON via ``self.parse_response_payload(...)``.
        """
        raise NotImplementedError(
            "TextInEraserProvider.erase HTTP transport is not implemented in the "
            "Phase 1 architecture skeleton. Use MockEraserProvider for offline tests."
        )
