"""Passthrough ImagePreprocessor stub for offline architecture & contract tests."""

from __future__ import annotations

from paper_eraser.adapters.preprocessing.image_probe import probe_image_dimensions
from paper_eraser.domain.models import (
    CanonicalCoordinateSpace,
    ImagePayload,
    PreprocessOptions,
    PreprocessResult,
)


class NoopPreprocessor:
    """Zero-dependency stub implementing ``ImagePreprocessor`` without mutating bytes.

    Probes actual raster dimensions from image headers when available and falls
    back to nominal dimensions only for synthetic non-image unit fixtures.
    """

    @property
    def name(self) -> str:
        return "noop-preprocessor"

    def preprocess(
        self,
        image: ImagePayload,
        options: PreprocessOptions,
    ) -> PreprocessResult:
        probed = (
            probe_image_dimensions(image.content, image.image_format)
            if image.width is None or image.height is None
            else None
        )
        width = image.width or (probed[0] if probed is not None else 1000)
        height = image.height or (probed[1] if probed is not None else 1400)
        resolved_image = (
            image
            if image.width == width and image.height == height
            else ImagePayload(
                content=image.content,
                image_format=image.image_format,
                width=width,
                height=height,
                filename=image.filename,
            )
        )
        coordinate_space = CanonicalCoordinateSpace(
            width=width,
            height=height,
            rotation_applied_degrees=0,
            cropped=False,
            dewarped=False,
            scale_factor=1.0,
        )
        return PreprocessResult(
            image=resolved_image,
            coordinate_space=coordinate_space,
            duration_ms=0,
        )
