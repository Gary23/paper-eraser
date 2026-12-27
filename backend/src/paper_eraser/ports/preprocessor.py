"""Port contract for independent image preprocessing stage.

Decouples orientation correction, paper edge cropping/dewarping, and size/format
normalization from the cloud handwriting erasure engine (TextIn).
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from paper_eraser.domain.models import ImagePayload, PreprocessOptions, PreprocessResult


@runtime_checkable
class ImagePreprocessor(Protocol):
    """Pre-stage processor executed strictly BEFORE ``EraserProvider``.

    Implementations MUST:
      1. Correct orientation (0/90/180/270 deg) when ``options.auto_orient`` is True;
      2. Detect paper boundaries, crop desktop clutter, and dewarp perspective
         when ``options.auto_crop_dewarp`` is True;
      3. Normalize image resolution/size/format when ``options.normalize_size`` is True;
      4. Emit a ``CanonicalCoordinateSpace`` matching the output image dimensions so
         downstream erased images and frontend manual-restore brushes align 1:1.
    """

    @property
    def name(self) -> str:
        """Human-readable identifier for logging and diagnostics."""
        ...

    def preprocess(
        self,
        image: ImagePayload,
        options: PreprocessOptions,
    ) -> PreprocessResult:
        """Transform raw uploaded image into a canonical preprocessed image."""
        ...
