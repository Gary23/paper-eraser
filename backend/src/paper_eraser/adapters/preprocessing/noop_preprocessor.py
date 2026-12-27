"""Passthrough ImagePreprocessor stub for offline architecture & contract tests."""

from __future__ import annotations

from paper_eraser.domain.models import (
    CanonicalCoordinateSpace,
    ImagePayload,
    PreprocessOptions,
    PreprocessResult,
)


class NoopPreprocessor:
    """Zero-dependency stub implementing ``ImagePreprocessor`` without mutating bytes.

    Intended strictly for architecture smoke tests and local wiring checks.
    """

    @property
    def name(self) -> str:
        return "noop-preprocessor"

    def preprocess(
        self,
        image: ImagePayload,
        options: PreprocessOptions,
    ) -> PreprocessResult:
        width = image.width or 1000
        height = image.height or 1400
        coordinate_space = CanonicalCoordinateSpace(
            width=width,
            height=height,
            rotation_applied_degrees=0,
            cropped=False,
            dewarped=False,
            scale_factor=1.0,
        )
        return PreprocessResult(
            image=image,
            coordinate_space=coordinate_space,
            duration_ms=0,
        )
