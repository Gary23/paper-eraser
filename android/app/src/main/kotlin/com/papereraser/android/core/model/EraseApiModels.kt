package com.papereraser.android.core.model

/**
 * Backend HTTP Gateway DTO contracts aligned 1:1 with:
 *  - `backend/src/paper_eraser/api/schemas.py`
 *  - `frontend/src/contracts/erase-api.ts`

 */

enum class EraseMode(val wireValue: String) {
    RAW_ERASE("raw_erase"),
    /** Reserved for Phase 2 dual-mode (NOT implemented in Phase 1). */
    RECONSTRUCT("reconstruct"),
}

enum class TaskStatus(val wireValue: String) {
    PENDING("pending"),
    PREPROCESSING("preprocessing"),
    ERASING("erasing"),
    COMPLETED("completed"),
    FAILED("failed"),
}

enum class ImageFormat(val wireValue: String, val mimeType: String) {
    JPEG("jpeg", "image/jpeg"),
    PNG("png", "image/png"),
    WEBP("webp", "image/webp"),
    BMP("bmp", "image/bmp"),
    /** Mobile camera input format; transcoded to JPEG/PNG before TextIn call. */
    HEIC("heic", "image/heic"),
}

enum class BrushToolKind(val wireValue: String) {
    MANUAL_ERASE("manual_erase"),
    RESTORE_ORIGINAL("restore_original"),
}

enum class AuthRole(val wireValue: String) {
    ADMIN("admin"),
    TESTER("tester"),
}

data class AuthUserDto(
    val id: String,
    val username: String,
    val role: AuthRole,
    val isActive: Boolean,
)

data class AuthSessionDto(
    val accessToken: String,
    val tokenType: String,
    val expiresAtEpochS: Long,
    val user: AuthUserDto,
) {
    override fun toString(): String =
        "AuthSessionDto(tokenType=$tokenType, expiresAtEpochS=$expiresAtEpochS, user=$user)"
}

data class LoginRequestDto(
    val username: String,
    val password: String,
) {
    override fun toString(): String = "LoginRequestDto(username=$username)"
}

data class InviteLoginRequestDto(
    val inviteCode: String,
    val deviceLabel: String? = null,
) {
    override fun toString(): String = "InviteLoginRequestDto(deviceLabel=$deviceLabel)"
}

/**
 * Mirrors backend `ClientUploadConstraintsDTO`.
 * Guides `PreUploadImagePreparer` on EXIF normalization & long-edge downscaling.
 */
data class ClientUploadConstraintsDto(
    val maxUploadBytes: Long = 8L * 1024L * 1024L,
    val recommendedMaxLongEdgePx: Int = 2400,
    val recommendedJpegQuality: Int = 90,
    val acceptedInputFormats: List<ImageFormat> = listOf(
        ImageFormat.JPEG,
        ImageFormat.PNG,
        ImageFormat.WEBP,
        ImageFormat.BMP,
        ImageFormat.HEIC,
    ),
    val normalizedOutputFormats: List<ImageFormat> = listOf(
        ImageFormat.JPEG,
        ImageFormat.PNG,
    ),
    val recommendClientExifOrient: Boolean = true,
)

/** Mirrors backend `HealthStatusDTO` (`GET /api/v1/health`). */
data class HealthStatusDto(
    val status: String,
    val supportedModes: List<EraseMode>,
    val providerName: String,
    val artifactUrlPrefix: String,
    val uploadConstraints: ClientUploadConstraintsDto,
)

/** Crop bounds in the rotated image, normalized to [0f, 1f]. */
data class NormalizedCropRectDto(
    val left: Float = 0f,
    val top: Float = 0f,
    val right: Float = 1f,
    val bottom: Float = 1f,
)

/** Mirrors backend `PreprocessOptions` / `PreprocessOptionsDTO`. */
data class PreprocessOptionsDto(
    val autoOrient: Boolean = true,
    val autoCropDewarp: Boolean = true,
    val normalizeSize: Boolean = true,
    val maxLongEdgePx: Int? = null,
    val manualRotationDegrees: Int? = null, // Clockwise: 0, 90, 180, or 270
    val manualCropRect: NormalizedCropRectDto? = null,
)

/**
 * Mirrors backend `CoordinateSpaceDTO`.
 * Shared canonical pixel coordinate space for `erased` and `restore_source` layers.
 */
data class CoordinateSpaceDto(
    val width: Int,
    val height: Int,
    val rotationAppliedDegrees: Int = 0, // One of {0, 90, 180, 270}
    val cropped: Boolean = false,
    val dewarped: Boolean = false,
    val scaleFactor: Float = 1.0f,
)

/**
 * Mirrors backend `ManualFallbackDTO`.
 * `restoreSourceArtifactId` / `restoreSourceImageUrl` point to the canonical
 * preprocessed image (pixel-aligned 1:1 with `erasedImageUrl`).
 */
data class ManualFallbackDto(
    val erasedArtifactId: String,
    val erasedImageUrl: String,
    val restoreSourceArtifactId: String,
    val restoreSourceImageUrl: String,
    val coordinateSpace: CoordinateSpaceDto,
    val supportedTools: List<BrushToolKind> = listOf(
        BrushToolKind.MANUAL_ERASE,
        BrushToolKind.RESTORE_ORIGINAL,
    ),
    val recommendedBackgroundHex: String = "#FFFFFF",
)

/** Mirrors backend `EraseTimingsDTO`. */
data class EraseTimingsDto(
    val preprocessMs: Long,
    val providerMs: Long,
    val totalMs: Long,
)

/** Mirrors backend `EraseResponseDTO` (`POST /api/v1/erase` & `GET /api/v1/tasks/{task_id}`). */
data class EraseResponseDto(
    val taskId: String,
    val mode: EraseMode,
    val status: TaskStatus,
    val originalArtifactId: String,
    val preprocessedArtifactId: String,
    val erasedArtifactId: String,
    val fallback: ManualFallbackDto,
    val providerName: String,
    val providerRequestId: String,
    val timings: EraseTimingsDto,
)

/** Mirrors backend `ApiErrorDTO`. */
data class ApiErrorDto(
    val code: String,
    val message: String,
    val retryable: Boolean,
    val providerRequestId: String? = null,
)
