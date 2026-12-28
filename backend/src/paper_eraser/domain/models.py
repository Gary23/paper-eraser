"""Core domain data models for Paper Eraser Phase 1 architecture.

All models are pure Python dataclasses with zero third-party runtime dependencies.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime

from paper_eraser.domain.enums import BrushToolKind, EraseMode, ImageFormat, TaskStatus
from paper_eraser.domain.errors import InvalidImageError


@dataclass(frozen=True, slots=True)
class Point2D:
    """2D pixel coordinate in an image plane."""

    x: float
    y: float


@dataclass(frozen=True, slots=True)
class ImagePayload:
    """In-memory binary image payload passed between pipeline stages."""

    content: bytes
    image_format: ImageFormat
    width: int | None = None
    height: int | None = None
    filename: str | None = None

    @property
    def size_bytes(self) -> int:
        return len(self.content)


@dataclass(frozen=True, slots=True)
class ClientUploadConstraints:
    """Upload guardrails & client-side pre-compression hints for mobile clients.

    Guides Android clients to perform EXIF orientation correction, HEIC->JPEG
    transcoding, and long-edge downscaling prior to upload so weak cellular
    links avoid multi-megabyte raw camera payloads.
    """

    max_upload_bytes: int = 8 * 1024 * 1024
    recommended_max_long_edge_px: int = 2400
    recommended_jpeg_quality: int = 90
    accepted_input_formats: tuple[ImageFormat, ...] = (
        ImageFormat.JPEG,
        ImageFormat.PNG,
        ImageFormat.WEBP,
        ImageFormat.BMP,
        ImageFormat.HEIC,
    )
    normalized_output_formats: tuple[ImageFormat, ...] = (
        ImageFormat.JPEG,
        ImageFormat.PNG,
    )
    recommend_client_exif_orient: bool = True


@dataclass(frozen=True, slots=True)
class NormalizedCropRect:
    """Crop bounds in the rotated image, normalized to [0.0, 1.0]."""

    left: float = 0.0
    top: float = 0.0
    right: float = 1.0
    bottom: float = 1.0

    def validate(self) -> None:
        bounds = (self.left, self.top, self.right, self.bottom)
        if not (
            all(type(value) in (int, float) for value in bounds)
            and 0 <= self.left < self.right <= 1
            and 0 <= self.top < self.bottom <= 1
        ):
            raise InvalidImageError("Invalid normalized crop bounds.")


@dataclass(frozen=True, slots=True)
class PreprocessOptions:
    """Configuration flags controlling the independent preprocessing stage.

    Addresses field-tested TextIn pain point #1: TextIn does not automatically
    orient rotated smartphone photos or crop/dewarp messy desktop backgrounds.
    """

    auto_orient: bool = True
    auto_crop_dewarp: bool = True
    normalize_size: bool = True
    max_long_edge_px: int = 2400
    max_payload_bytes: int = 8 * 1024 * 1024
    target_format: ImageFormat = ImageFormat.JPEG
    jpeg_quality: int = 90
    manual_rotation_degrees: int | None = None  # Clockwise: 0, 90, 180, or 270
    manual_crop_rect: NormalizedCropRect | None = None


@dataclass(frozen=True, slots=True)
class CanonicalCoordinateSpace:
    """Shared coordinate space established by the Preprocessor stage.

    Both the preprocessed canonical image (restore source) and the TextIn erased
    image live in this exact pixel coordinate space, guaranteeing 1:1 alignment for:
      1. Phase 1 frontend Manual Brush Fallback (restore-from-original brush);
      2. Phase 2 layout detection / illustration cropping reuse.
    """

    width: int
    height: int
    rotation_applied_degrees: int = 0  # One of {0, 90, 180, 270}
    cropped: bool = False
    dewarped: bool = False
    crop_quad: tuple[Point2D, Point2D, Point2D, Point2D] | None = None
    scale_factor: float = 1.0


@dataclass(frozen=True, slots=True)
class PreprocessResult:
    """Output produced by ``ImagePreprocessor.preprocess``."""

    image: ImagePayload
    coordinate_space: CanonicalCoordinateSpace
    duration_ms: int = 0


@dataclass(frozen=True, slots=True)
class ProviderEraseOutput:
    """Normalized output returned by an ``EraserProvider`` implementation."""

    image: ImagePayload
    provider_name: str
    provider_request_id: str
    provider_duration_ms: int


@dataclass(frozen=True, slots=True)
class ManualFallbackBundle:
    """Output contract reserved for frontend Manual Brush Fallback editing.

    Addresses field-tested TextIn pain point #2: neat pencil notes or faint
    gridline ghosting (~5-15% edge cases) require manual brush touch-up.

    Crucially, ``restore_source_artifact_id`` points to the **preprocessed**
    canonical image (NOT the tilted/uncropped raw upload) so that the frontend
    Canvas restore brush aligns pixel-for-pixel with ``erased_artifact_id``.
    """

    erased_artifact_id: str
    restore_source_artifact_id: str
    coordinate_space: CanonicalCoordinateSpace
    supported_tools: tuple[BrushToolKind, ...] = (
        BrushToolKind.MANUAL_ERASE,
        BrushToolKind.RESTORE_ORIGINAL,
    )
    recommended_background_hex: str = "#FFFFFF"


@dataclass(frozen=True, slots=True)
class EraseTaskRequest:
    """Input contract submitted to ``ErasePipeline.execute``."""

    image: ImagePayload
    mode: EraseMode = EraseMode.RAW_ERASE
    preprocess_options: PreprocessOptions = field(default_factory=PreprocessOptions)
    task_id: str | None = None
    owner_user_id: str | None = None


@dataclass(frozen=True, slots=True)
class EraseTaskResult:
    """Standardized output contract returned by ``ErasePipeline.execute``.

    Preserves independent artifact IDs for original, preprocessed canonical,
    and erased images to satisfy both Phase 1 Manual Brush Fallback and
    Phase 2 dual-mode extensibility.
    """

    task_id: str
    mode: EraseMode
    status: TaskStatus
    original_artifact_id: str
    preprocessed_artifact_id: str
    erased_artifact_id: str
    fallback_bundle: ManualFallbackBundle
    provider_name: str
    provider_request_id: str
    preprocess_duration_ms: int
    provider_duration_ms: int
    total_duration_ms: int
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    owner_user_id: str | None = None
