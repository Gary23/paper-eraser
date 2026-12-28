"""Backend HTTP adapter for TextIn handwritten_erase."""

from __future__ import annotations

import base64
import binascii
import logging
import time
from collections.abc import Callable, Mapping
from typing import Any, NoReturn

import httpx

from paper_eraser.adapters.preprocessing.image_probe import probe_image_dimensions
from paper_eraser.config.settings import TextInSettings
from paper_eraser.domain.enums import ImageFormat
from paper_eraser.domain.errors import (
    ConfigurationError,
    EraserProviderError,
    InsufficientBalanceError,
    InvalidImageError,
    ProviderAuthError,
    ProviderClientError,
    ProviderResponseInvalidError,
    ProviderTransientError,
)
from paper_eraser.domain.models import ImagePayload, ProviderEraseOutput

logger = logging.getLogger(__name__)


def decode_textin_image_base64(encoded: str) -> bytes:
    """Decode TextIn ``result.image`` base64 string, stripping optional data URI prefix."""
    cleaned = encoded.strip()
    if not cleaned:
        raise ProviderResponseInvalidError("TextIn response contained empty result.image.")
    if cleaned.startswith("data:") and "," in cleaned:
        _, cleaned = cleaned.split(",", 1)
    try:
        decoded = base64.b64decode(cleaned, validate=True)
    except (binascii.Error, ValueError):
        raise ProviderResponseInvalidError(
            "Failed to base64-decode TextIn result.image payload."
        ) from None
    if not decoded:
        raise ProviderResponseInvalidError("TextIn response contained empty result.image.")
    return decoded


class TextInEraserProvider:
    """Send normalized images to TextIn using a reusable HTTP client."""

    def __init__(
        self,
        settings: TextInSettings,
        *,
        client: httpx.Client | None = None,
        transport: httpx.BaseTransport | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        if client is not None and transport is not None:
            raise ValueError("Supply either an HTTP client or a transport.")
        self._settings = settings
        self._owns_client = client is None
        self._client = client if client is not None else httpx.Client(transport=transport)
        self._sleep_fn = sleep_fn

    def close(self) -> None:
        """Close the provider-owned client; an injected client remains caller-owned."""
        if self._owns_client:
            self._client.close()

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

        Use local error messages because upstream messages may echo credentials.
        """
        request_id = self._request_id(payload)
        raw_code = payload.get("code")

        if type(raw_code) is not int:
            raise ProviderResponseInvalidError(
                "TextIn response missing integer 'code' field.",
                provider_request_id=request_id,
            )

        if raw_code != 200:
            self._raise_for_error_code(raw_code, request_id=request_id)

        result_obj = payload.get("result")
        if not isinstance(result_obj, Mapping) or not isinstance(result_obj.get("image"), str):
            raise ProviderResponseInvalidError(
                "TextIn response missing 'result.image' string.",
                provider_request_id=request_id,
            )

        try:
            image_bytes = decode_textin_image_base64(result_obj["image"])
        except ProviderResponseInvalidError as exc:
            raise ProviderResponseInvalidError(
                exc.message, provider_request_id=request_id,
            ) from None
        raw_duration = payload.get("duration")
        try:
            duration_ms = 0 if raw_duration is None else int(raw_duration)
        except (TypeError, ValueError, OverflowError):
            raise ProviderResponseInvalidError(
                "TextIn response contained an invalid duration.",
                provider_request_id=request_id,
            ) from None

        probed_dimensions = probe_image_dimensions(image_bytes, expected_format)
        if (
            probed_dimensions is not None
            and width is not None
            and height is not None
            and probed_dimensions != (width, height)
        ):
            raise ProviderResponseInvalidError(
                "TextIn returned image dimensions that do not match the canonical input.",
                provider_request_id=request_id,
            )
        resolved_width = width if width is not None else (
            probed_dimensions[0] if probed_dimensions is not None else None
        )
        resolved_height = height if height is not None else (
            probed_dimensions[1] if probed_dimensions is not None else None
        )

        return ProviderEraseOutput(
            image=ImagePayload(
                content=image_bytes,
                image_format=expected_format,
                width=resolved_width,
                height=resolved_height,
            ),
            provider_name=self.provider_name,
            provider_request_id=request_id or "",
            provider_duration_ms=duration_ms,
        )

    def _request_id(self, payload: Mapping[str, Any]) -> str | None:
        request_id = payload.get("x_request_id")
        if not isinstance(request_id, str) or not request_id.isprintable():
            return None
        for credential in (self._settings.app_id, self._settings.secret_code):
            if credential and credential in request_id:
                return None
        return request_id

    @staticmethod
    def _raise_for_error_code(
        code: int,
        *,
        request_id: str | None,
    ) -> NoReturn:
        if code == 40003:
            raise InsufficientBalanceError(
                "TextIn insufficient balance (code=40003).",
                provider_request_id=request_id,
            )
        if 40301 <= code <= 40309:
            raise ProviderClientError(
                f"TextIn client image error (code={code}).",
                provider_request_id=request_id,
            )
        if code in {401, 403} or code // 100 in {401, 403}:
            raise ProviderAuthError(
                f"TextIn authentication error (code={code}).",
                provider_request_id=request_id,
            )
        if 400 <= code < 500 or 40000 <= code < 50000:
            raise ProviderClientError(
                f"TextIn client error (code={code}).",
                provider_request_id=request_id,
            )
        if 500 <= code < 600 or 50000 <= code < 60000:
            raise ProviderTransientError(
                f"TextIn transient server error (code={code}).",
                provider_request_id=request_id,
            )
        raise ProviderResponseInvalidError(
            "Unexpected TextIn status code.",
            provider_request_id=request_id,
        )

    def erase(self, preprocessed_image: ImagePayload) -> ProviderEraseOutput:
        """Send normalized bytes to TextIn, retrying transient failures with backoff."""
        if not preprocessed_image.content:
            raise InvalidImageError("TextIn requires non-empty image bytes.")
        if not preprocessed_image.image_format.is_normalized_output_format:
            raise InvalidImageError("TextIn requires a normalized JPEG or PNG image.")

        headers = self.build_headers()
        attempt = 0
        while True:
            started = time.monotonic()
            request_id: str | None = None
            duration_ms: int | None = None
            error_detail: str | None = None
            try:
                output = self._erase_once(preprocessed_image, headers)
                request_id = output.provider_request_id
                duration_ms = output.provider_duration_ms
                return output
            except EraserProviderError as exc:
                request_id = exc.provider_request_id
                error_detail = exc.message
                if (
                    not isinstance(exc, ProviderTransientError)
                    or attempt >= self._settings.max_retries
                ):
                    raise
            finally:
                if duration_ms is None:
                    duration_ms = round((time.monotonic() - started) * 1000)
                fields = {
                    "provider": self.provider_name,
                    "x_request_id": request_id or "",
                    "duration_ms": duration_ms,
                    "attempt": attempt + 1,
                    "error_detail": error_detail or "ok",
                }
                log_fn = logger.warning if error_detail else logger.info
                log_fn(
                    "provider=%(provider)s x_request_id=%(x_request_id)s "
                    "duration_ms=%(duration_ms)s attempt=%(attempt)s status=%(error_detail)s",
                    fields,
                    extra=fields,
                )
            self._sleep_fn(self._settings.retry_backoff_seconds * 2**attempt)
            attempt += 1

    def _erase_once(
        self, image: ImagePayload, headers: dict[str, str],
    ) -> ProviderEraseOutput:
        try:
            response = self._client.post(
                self._settings.endpoint,
                headers=headers,
                content=image.content,
                timeout=self._settings.timeout_seconds,
                follow_redirects=False,
            )
        except httpx.TransportError:
            # The original exception may contain request headers or a URL.
            raise ProviderTransientError("TextIn HTTP transport failed.") from None
        except (httpx.InvalidURL, UnicodeError):
            raise ConfigurationError("Invalid TextIn HTTP configuration.") from None
        except httpx.DecodingError:
            raise ProviderResponseInvalidError("Invalid TextIn HTTP response encoding.") from None

        try:
            body = response.json()
        except (ValueError, RecursionError):
            body = None
        payload: Mapping[str, Any] = body if isinstance(body, dict) else {}
        status = response.status_code
        if status != 200:
            self._raise_for_http_status(status, payload)
        if not isinstance(body, dict):
            raise ProviderResponseInvalidError("TextIn response must be a JSON object.")
        return self.parse_response_payload(
            payload,
            expected_format=image.image_format,
            width=image.width,
            height=image.height,
        )

    def _raise_for_http_status(self, status: int, payload: Mapping[str, Any]) -> NoReturn:
        request_id = self._request_id(payload)
        code = payload.get("code")
        if type(code) is int and (code == 40003 or 400 <= code < 500 or 40000 <= code < 50000):
            self._raise_for_error_code(code, request_id=request_id)
        if status >= 500:
            raise ProviderTransientError(
                f"TextIn transient HTTP error (status={status}).",
                provider_request_id=request_id,
            )
        if status in {401, 403}:
            self._raise_for_error_code(status, request_id=request_id)
        if 400 <= status < 500:
            self._raise_for_error_code(status, request_id=request_id)
        raise ProviderResponseInvalidError(
            f"Unexpected TextIn HTTP status={status}.",
            provider_request_id=request_id,
        )
