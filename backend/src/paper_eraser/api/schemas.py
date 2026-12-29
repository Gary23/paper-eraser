"""Backend HTTP Gateway DTO schemas (aligned with Android & TS contract layers).

Security boundary:
  - Responses NEVER contain TextIn credentials, auth headers, or raw upstream secrets.
  - Only safe diagnostics (``provider_name``, ``provider_request_id``, timings) are returned.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from paper_eraser.domain.auth import AuthUser
from paper_eraser.domain.enums import AuthRole, ImageFormat, PdfLayoutMode
from paper_eraser.domain.models import (
    CanonicalCoordinateSpace,
    ClientUploadConstraints,
    EraseTaskResult,
)


@dataclass(frozen=True, slots=True)
class AuthUserDTO:
    id: str
    username: str
    role: AuthRole
    is_active: bool

    @classmethod
    def from_domain(cls, user: AuthUser) -> AuthUserDTO:
        return cls(user.id, user.username, user.role, user.is_active)


@dataclass(frozen=True, slots=True)
class AuthSessionDTO:
    access_token: str = field(repr=False)
    token_type: Literal["bearer"]
    expires_at_epoch_s: int
    user: AuthUserDTO


@dataclass(frozen=True, slots=True)
class LoginRequestDTO:
    username: str
    password: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class InviteLoginRequestDTO:
    invite_code: str = field(repr=False)
    device_label: str | None = None


@dataclass(frozen=True, slots=True)
class ClientUploadConstraintsDTO:
    """Serialized mobile upload constraints & client-side pre-compression hints."""

    max_upload_bytes: int
    recommended_max_long_edge_px: int
    recommended_jpeg_quality: int
    accepted_input_formats: tuple[str, ...]
    normalized_output_formats: tuple[str, ...]
    recommend_client_exif_orient: bool

    @classmethod
    def from_domain(
        cls,
        constraints: ClientUploadConstraints,
    ) -> ClientUploadConstraintsDTO:
        return cls(
            max_upload_bytes=constraints.max_upload_bytes,
            recommended_max_long_edge_px=constraints.recommended_max_long_edge_px,
            recommended_jpeg_quality=constraints.recommended_jpeg_quality,
            accepted_input_formats=tuple(fmt.value for fmt in constraints.accepted_input_formats),
            normalized_output_formats=tuple(
                fmt.value for fmt in constraints.normalized_output_formats
            ),
            recommend_client_exif_orient=constraints.recommend_client_exif_orient,
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class HealthStatusDTO:
    """Response payload for ``GET /api/v1/health``."""

    status: str
    supported_modes: tuple[str, ...]
    provider_name: str
    artifact_url_prefix: str
    upload_constraints: ClientUploadConstraintsDTO

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class CoordinateSpaceDTO:
    """Serialized canonical coordinate space shared by erased & restore_source layers."""

    width: int
    height: int
    rotation_applied_degrees: int
    cropped: bool
    dewarped: bool
    scale_factor: float

    @classmethod
    def from_domain(cls, space: CanonicalCoordinateSpace) -> CoordinateSpaceDTO:
        return cls(
            width=space.width,
            height=space.height,
            rotation_applied_degrees=space.rotation_applied_degrees,
            cropped=space.cropped,
            dewarped=space.dewarped,
            scale_factor=space.scale_factor,
        )


@dataclass(frozen=True, slots=True)
class ManualFallbackDTO:
    """Payload contract powering frontend Canvas Manual Brush Fallback."""

    erased_artifact_id: str
    erased_image_url: str
    restore_source_artifact_id: str
    restore_source_image_url: str
    coordinate_space: CoordinateSpaceDTO
    supported_tools: tuple[str, ...]
    recommended_background_hex: str


@dataclass(frozen=True, slots=True)
class EraseTimingsDTO:
    """Stage-level latency breakdown (milliseconds)."""

    preprocess_ms: int
    provider_ms: int
    total_ms: int


@dataclass(frozen=True, slots=True)
class EraseResponseDTO:
    """JSON response contract for ``POST /api/v1/erase``."""

    task_id: str
    mode: str
    status: str
    original_artifact_id: str
    preprocessed_artifact_id: str
    erased_artifact_id: str
    fallback: ManualFallbackDTO
    provider_name: str
    provider_request_id: str
    timings: EraseTimingsDTO

    @classmethod
    def from_task_result(
        cls,
        result: EraseTaskResult,
        *,
        artifact_url_prefix: str = "/api/v1/artifacts",
    ) -> EraseResponseDTO:
        prefix = artifact_url_prefix.rstrip("/")
        bundle = result.fallback_bundle
        return cls(
            task_id=result.task_id,
            mode=result.mode.value,
            status=result.status.value,
            original_artifact_id=result.original_artifact_id,
            preprocessed_artifact_id=result.preprocessed_artifact_id,
            erased_artifact_id=result.erased_artifact_id,
            fallback=ManualFallbackDTO(
                erased_artifact_id=bundle.erased_artifact_id,
                erased_image_url=f"{prefix}/{bundle.erased_artifact_id}",
                restore_source_artifact_id=bundle.restore_source_artifact_id,
                restore_source_image_url=f"{prefix}/{bundle.restore_source_artifact_id}",
                coordinate_space=CoordinateSpaceDTO.from_domain(bundle.coordinate_space),
                supported_tools=tuple(tool.value for tool in bundle.supported_tools),
                recommended_background_hex=bundle.recommended_background_hex,
            ),
            provider_name=result.provider_name,
            provider_request_id=result.provider_request_id,
            timings=EraseTimingsDTO(
                preprocess_ms=result.preprocess_duration_ms,
                provider_ms=result.provider_duration_ms,
                total_ms=result.total_duration_ms,
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class ApiErrorDTO:
    """Standardized API error envelope."""

    code: str
    message: str
    retryable: bool
    provider_request_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class MistakeItemDTO:
    id: str
    title: str
    category: str
    tags: tuple[str, ...]
    practice_count: int
    correct_count: int
    image_url: str
    image_format: ImageFormat
    width: int
    height: int
    file_size_bytes: int
    created_at_epoch_s: int
    updated_at_epoch_s: int
    deleted_at_epoch_s: int | None


@dataclass(frozen=True, slots=True)
class MistakeListResponseDTO:
    items: tuple[MistakeItemDTO, ...]
    total: int
    trashed: bool


@dataclass(frozen=True, slots=True)
class MistakeMetaDTO:
    categories: tuple[str, ...]
    tags: tuple[str, ...]
    preset_categories: tuple[str, ...]
    preset_tags: tuple[str, ...]
    max_pdf_items: int


@dataclass(frozen=True, slots=True)
class UpdateMistakeRequestDTO:
    title: str | None = None
    category: str | None = None
    tags: tuple[str, ...] | None = None
    practice_count: int | None = None
    correct_count: int | None = None


@dataclass(frozen=True, slots=True)
class ExportMistakePdfRequestDTO:
    mistake_ids: tuple[str, ...]
    layout: PdfLayoutMode
    sheet_title: str | None = None


@dataclass(frozen=True, slots=True)
class MistakeDeleteResponseDTO:
    id: str
    status: str
