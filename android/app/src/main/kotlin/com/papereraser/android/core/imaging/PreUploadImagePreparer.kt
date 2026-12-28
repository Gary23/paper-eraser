package com.papereraser.android.core.imaging

import com.papereraser.android.core.model.ClientUploadConstraintsDto
import com.papereraser.android.core.model.ImageFormat
import com.papereraser.android.core.model.NormalizedCropRectDto
import com.papereraser.android.core.model.PreprocessOptionsDto
import com.papereraser.android.core.network.PreparedUploadPayload

/**
 * Raw image handle produced by CameraX capture or Android Photo Picker (`content://` URI).
 */
data class RawCapturedImageRef(
    val sourceUri: String,
    val sourceFormat: ImageFormat,
    val displayName: String,
)

/** Clockwise rotation and crop bounds selected in the resulting image. */
data class PreUploadEditAdjustment(
    val manualRotationDegrees: Int = 0,
    val cropRect: NormalizedCropRectDto = NormalizedCropRectDto(),
)

/**
 * Diagnostics recorded after client-side pre-upload preparation.
 *
 * `recommendedPreprocessOptions` keeps backend auto-orientation and auto-cropping
 * enabled for an unadjusted capture and disables them after a manual adjustment.
 */
data class PreUploadPreparationReport(
    val payload: PreparedUploadPayload,
    val exifRotationAppliedDegrees: Int,
    val transcodedFromHeic: Boolean,
    val downscaledFromLongEdgePx: Int?,
    val durationMs: Long,
    val recommendedPreprocessOptions: PreprocessOptionsDto = PreprocessOptionsDto(),
)

/**
 * Client-side pre-upload image preparation contract (Stage 0 before backend Stage 1).
 *
 * Responsibilities:
 *  1. Read EXIF orientation tag and normalize pixel buffer upright (even in fixed portrait);
 *  2. Apply the manual rotation, then crop in the rotated image;
 *  3. Transcode mobile `HEIC` captures into normalized `JPEG` (or `PNG`);
 *  4. Downscale long edge to `constraints.recommendedMaxLongEdgePx` (default 2400px)
 *     and compress within `constraints.maxUploadBytes` to reduce weak-network upload latency.
 *
 * NOTE: Client preparation complements — and does NOT replace — backend Stage 1
 * `ImagePreprocessor` (content-based 90°/180°/270° rotation + perspective crop/dewarp).

 */
interface PreUploadImagePreparer {
    suspend fun prepareForUpload(
        input: RawCapturedImageRef,
        constraints: ClientUploadConstraintsDto = ClientUploadConstraintsDto(),
        adjustment: PreUploadEditAdjustment = PreUploadEditAdjustment(),
    ): PreUploadPreparationReport
}
