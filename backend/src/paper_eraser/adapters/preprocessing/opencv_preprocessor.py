"""OpenCV-based ImagePreprocessor architecture skeleton (TODO: implementation phase).

Addresses field-tested TextIn pain point #1 (docs/kb/02-vendor-evaluation-textin.md):
TextIn ``handwritten_erase`` does not automatically rotate 90-degree phone captures
or crop/dewarp messy desktop borders.
"""

from __future__ import annotations

from paper_eraser.domain.models import (
    ImagePayload,
    PreprocessOptions,
    PreprocessResult,
)


class OpenCVPreprocessor:
    """Skeleton stub for the production OpenCV/Pillow image preprocessing stage.

    Planned sub-stages (to be implemented in the next batch):
      1. ``_detect_and_fix_orientation``: EXIF + text-line orientation (0/90/180/270 deg).
      2. ``_detect_paper_and_dewarp``: Paper contour detection + 4-point perspective warp.
      3. ``_normalize_resolution_and_format``: Clamp long edge & JPEG/PNG byte budget.
    """

    @property
    def name(self) -> str:
        return "opencv-preprocessor"

    def preprocess(
        self,
        image: ImagePayload,
        options: PreprocessOptions,
    ) -> PreprocessResult:
        """Transform raw paper photo into an oriented, cropped, normalized image.

        TODO(phase1-impl): Implement OpenCV/Pillow pipeline:
          - Decode raw bytes and apply EXIF / orientation correction if ``options.auto_orient``;
          - Detect paper quadrilateral and perspective-dewarp if ``options.auto_crop_dewarp``;
          - Resize long edge <= ``options.max_long_edge_px`` and re-encode within
            ``options.max_payload_bytes`` if ``options.normalize_size``;
          - Return ``PreprocessResult`` with exact ``CanonicalCoordinateSpace``.
        """
        raise NotImplementedError(
            "OpenCVPreprocessor.preprocess is an architecture skeleton stub. "
            "Implement in the CV implementation batch."
        )
