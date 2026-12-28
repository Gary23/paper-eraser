package com.papereraser.android.core.imaging

import com.papereraser.android.core.model.ClientUploadConstraintsDto
import com.papereraser.android.core.model.NormalizedCropRectDto
import com.papereraser.android.core.model.PreprocessOptionsDto
import kotlin.math.ceil
import kotlin.math.floor
import kotlin.math.roundToInt

data class PreUploadPixelCrop(val left: Int, val top: Int, val right: Int, val bottom: Int) {
    val width: Int get() = right - left
    val height: Int get() = bottom - top
}

data class PreUploadTransformPlan(
    val orientedWidth: Int,
    val orientedHeight: Int,
    val rotatedWidth: Int,
    val rotatedHeight: Int,
    val crop: PreUploadPixelCrop,
    val scaleFactor: Double,
    val outputWidth: Int,
    val outputHeight: Int,
    val recommendedPreprocessOptions: PreprocessOptionsDto,
)

fun clampNormalizedCropRect(rect: NormalizedCropRectDto): NormalizedCropRectDto {
    require(rect.left.isFinite() && rect.top.isFinite() && rect.right.isFinite() && rect.bottom.isFinite()) {
        "Crop bounds must be finite."
    }
    val clamped = NormalizedCropRectDto(
        rect.left.coerceIn(0f, 1f),
        rect.top.coerceIn(0f, 1f),
        rect.right.coerceIn(0f, 1f),
        rect.bottom.coerceIn(0f, 1f),
    )
    require(clamped.left < clamped.right && clamped.top < clamped.bottom) { "Crop must have a positive area." }
    return clamped
}

fun computePreUploadTransformPlan(
    sourceWidth: Int,
    sourceHeight: Int,
    exifOrientationDegrees: Int,
    adjustment: PreUploadEditAdjustment,
    constraints: ClientUploadConstraintsDto,
): PreUploadTransformPlan {
    require(sourceWidth > 0 && sourceHeight > 0) { "Image dimensions must be positive." }
    require(constraints.recommendedMaxLongEdgePx > 0) { "Upload long-edge limit must be positive." }
    require(exifOrientationDegrees in 0..270 && exifOrientationDegrees % 90 == 0) { "Invalid EXIF rotation." }
    val rotation = adjustment.manualRotationDegrees
    require(rotation in 0..270 && rotation % 90 == 0) { "Manual rotation must be a right angle." }

    val swapForExif = exifOrientationDegrees % 180 != 0
    val orientedWidth = if (swapForExif) sourceHeight else sourceWidth
    val orientedHeight = if (swapForExif) sourceWidth else sourceHeight
    val swapForManual = rotation % 180 != 0
    val rotatedWidth = if (swapForManual) orientedHeight else orientedWidth
    val rotatedHeight = if (swapForManual) orientedWidth else orientedHeight
    val rect = clampNormalizedCropRect(adjustment.cropRect)
    val left = floor(rect.left * rotatedWidth).toInt().coerceAtMost(rotatedWidth - 1)
    val top = floor(rect.top * rotatedHeight).toInt().coerceAtMost(rotatedHeight - 1)
    val right = ceil(rect.right * rotatedWidth).toInt().coerceIn(left + 1, rotatedWidth)
    val bottom = ceil(rect.bottom * rotatedHeight).toInt().coerceIn(top + 1, rotatedHeight)
    val crop = PreUploadPixelCrop(left, top, right, bottom)
    val longEdge = maxOf(crop.width, crop.height)
    val scale = (constraints.recommendedMaxLongEdgePx.toDouble() / longEdge).coerceAtMost(1.0)
    val autoAdjust = rotation == 0 && adjustment.cropRect == NormalizedCropRectDto()

    return PreUploadTransformPlan(
        orientedWidth = orientedWidth,
        orientedHeight = orientedHeight,
        rotatedWidth = rotatedWidth,
        rotatedHeight = rotatedHeight,
        crop = crop,
        scaleFactor = scale,
        outputWidth = (crop.width * scale).roundToInt().coerceAtLeast(1),
        outputHeight = (crop.height * scale).roundToInt().coerceAtLeast(1),
        recommendedPreprocessOptions = PreprocessOptionsDto(autoOrient = autoAdjust, autoCropDewarp = autoAdjust),
    )
}
