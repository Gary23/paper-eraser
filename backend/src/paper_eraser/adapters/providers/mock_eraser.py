"""Offline Mock/Fake EraserProvider for unit tests and local development.

Security & cost policy (AGENTS.md):
Automated tests MUST use this mock provider and NEVER invoke paid cloud APIs.
"""

from __future__ import annotations

import uuid

from paper_eraser.domain.models import ImagePayload, ProviderEraseOutput


class MockEraserProvider:
    """Deterministic offline ``EraserProvider`` returning the preprocessed image."""

    def __init__(self, *, simulated_duration_ms: int = 12) -> None:
        self._simulated_duration_ms = simulated_duration_ms

    @property
    def provider_name(self) -> str:
        return "mock"

    def erase(self, preprocessed_image: ImagePayload) -> ProviderEraseOutput:
        request_id = f"mock-req-{uuid.uuid4().hex[:12]}"
        erased_payload = ImagePayload(
            content=preprocessed_image.content,
            image_format=preprocessed_image.image_format,
            width=preprocessed_image.width,
            height=preprocessed_image.height,
            filename=f"erased_{preprocessed_image.filename or 'paper'}",
        )
        return ProviderEraseOutput(
            image=erased_payload,
            provider_name=self.provider_name,
            provider_request_id=request_id,
            provider_duration_ms=self._simulated_duration_ms,
        )
