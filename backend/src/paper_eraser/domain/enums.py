"""Domain enumerations for Paper Eraser Phase 1 architecture."""

from enum import StrEnum


class EraseMode(StrEnum):
    """Pipeline execution mode.

    Phase 1 supports only ``RAW_ERASE``. ``RECONSTRUCT`` is reserved as a
    Phase 2 dual-mode extension seam (see docs/kb/04-roadmap-phase2-dual-mode.md)
    and MUST NOT be implemented in Phase 1.
    """

    RAW_ERASE = "raw_erase"
    RECONSTRUCT = "reconstruct"  # Phase 2 reserved (not implemented in Phase 1)


class TaskStatus(StrEnum):
    """Lifecycle status of an erasure task."""

    PENDING = "pending"
    PREPROCESSING = "preprocessing"
    ERASING = "erasing"
    COMPLETED = "completed"
    FAILED = "failed"


class ImageFormat(StrEnum):
    """Supported raster image formats for mobile/web upload and normalized output.

    ``HEIC`` is accepted as a mobile camera input format and MUST be transcoded
    to a normalized output format (``JPEG`` or ``PNG``) before calling TextIn.
    """

    JPEG = "jpeg"
    PNG = "png"
    WEBP = "webp"
    BMP = "bmp"
    HEIC = "heic"

    @property
    def mime_type(self) -> str:
        return f"image/{self.value}"

    @property
    def is_normalized_output_format(self) -> bool:
        """Return True for formats valid as canonical preprocessed/erased outputs."""
        return self in {ImageFormat.JPEG, ImageFormat.PNG}


class BrushToolKind(StrEnum):
    """Manual Brush Fallback tool kinds exposed to the frontend Canvas editor."""

    MANUAL_ERASE = "manual_erase"
    RESTORE_ORIGINAL = "restore_original"


class ErrorCode(StrEnum):
    """Stable machine-readable error codes returned by backend services & API."""

    INVALID_IMAGE = "INVALID_IMAGE"
    IMAGE_TOO_LARGE = "IMAGE_TOO_LARGE"
    UNSUPPORTED_MODE = "UNSUPPORTED_MODE"
    PREPROCESSING_FAILED = "PREPROCESSING_FAILED"
    PROVIDER_AUTH_ERROR = "PROVIDER_AUTH_ERROR"
    PROVIDER_INSUFFICIENT_BALANCE = "PROVIDER_INSUFFICIENT_BALANCE"
    PROVIDER_CLIENT_ERROR = "PROVIDER_CLIENT_ERROR"
    PROVIDER_TRANSIENT_ERROR = "PROVIDER_TRANSIENT_ERROR"
    PROVIDER_RESPONSE_INVALID = "PROVIDER_RESPONSE_INVALID"
    ARTIFACT_NOT_FOUND = "ARTIFACT_NOT_FOUND"
    TASK_NOT_FOUND = "TASK_NOT_FOUND"
    TASK_ALREADY_EXISTS = "TASK_ALREADY_EXISTS"
    CONFIGURATION_ERROR = "CONFIGURATION_ERROR"
    NOT_IMPLEMENTED = "NOT_IMPLEMENTED"
    UNAUTHORIZED = "UNAUTHORIZED"
    RATE_LIMITED = "RATE_LIMITED"
    INVALID_AUTH_REQUEST = "INVALID_AUTH_REQUEST"
    REQUEST_TOO_LARGE = "REQUEST_TOO_LARGE"
    MISTAKE_NOT_FOUND = "MISTAKE_NOT_FOUND"
    INVALID_MISTAKE_REQUEST = "INVALID_MISTAKE_REQUEST"
    MISTAKE_CONFLICT = "MISTAKE_CONFLICT"
    MISTAKE_QUOTA_EXCEEDED = "MISTAKE_QUOTA_EXCEEDED"


class PdfLayoutMode(StrEnum):
    SINGLE_COLUMN = "single_column"
    TWO_COLUMN = "two_column"


class AuthRole(StrEnum):
    ADMIN = "admin"
    TESTER = "tester"
