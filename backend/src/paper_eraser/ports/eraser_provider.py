"""Port contract for pluggable handwriting erasure engines (TextIn / Mock)."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from paper_eraser.domain.models import ImagePayload, ProviderEraseOutput


@runtime_checkable
class EraserProvider(Protocol):
    """Abstraction over handwriting removal engines.

    Phase 1 binds ``TextInEraserProvider`` for production traffic and
    ``MockEraserProvider`` for offline development and automated tests.
    """

    @property
    def provider_name(self) -> str:
        """Stable identifier of the provider (e.g. ``'textin'``, ``'mock'``)."""
        ...

    def erase(self, preprocessed_image: ImagePayload) -> ProviderEraseOutput:
        """Erase handwriting from an already preprocessed canonical paper image.

        Implementations MUST:
          - Accept canonical preprocessed image bytes (do NOT assume raw rotation);
          - Preserve input coordinate space dimensions;
          - Record provider request tracing ID (e.g. TextIn ``x_request_id``);
          - Raise typed ``EraserProviderError`` subclasses distinguishing
            fail-fast errors (40003 / 4xx) from retryable errors (timeout / 5xx).
        """
        ...
