package com.papereraser.android.core.imaging

import android.content.ContentResolver
import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.ImageDecoder
import android.graphics.Matrix
import android.graphics.Paint
import android.graphics.RectF
import android.net.Uri
import android.os.Build
import android.os.SystemClock
import androidx.annotation.RequiresApi
import androidx.exifinterface.media.ExifInterface
import com.papereraser.android.core.model.ClientUploadConstraintsDto
import com.papereraser.android.core.model.ImageFormat
import com.papereraser.android.core.network.PreparedUploadPayload
import java.io.ByteArrayOutputStream
import java.io.IOException
import kotlin.math.roundToInt
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.withContext

class AndroidPreUploadImagePreparer(context: Context) : PreUploadImagePreparer {
    private val resolver = context.applicationContext.contentResolver

    override suspend fun prepareForUpload(
        input: RawCapturedImageRef,
        constraints: ClientUploadConstraintsDto,
        adjustment: PreUploadEditAdjustment,
    ): PreUploadPreparationReport = withContext(Dispatchers.IO) {
        require(constraints.maxUploadBytes > 0) { "Upload byte limit must be positive." }
        require(constraints.recommendedJpegQuality in 1..100) { "Invalid JPEG quality." }
        val start = SystemClock.elapsedRealtime()
        val uri = Uri.parse(input.sourceUri)
        val exif = readOrientation(uri)
        val decoderAppliesExif = Build.VERSION.SDK_INT >= Build.VERSION_CODES.P
        val decoded = if (decoderAppliesExif) decodeModern(resolver, uri) else decodeLegacy(uri)
        val plan: PreUploadTransformPlan
        var bitmap = try {
            plan = computePreUploadTransformPlan(
                decoded.bitmap.width, decoded.bitmap.height,
                if (decoderAppliesExif) 0 else exif.degrees, adjustment, constraints,
            )
            ensureActive()
            renderCrop(
                decoded.bitmap, plan,
                (if (decoderAppliesExif) 0 else exif.degrees) + adjustment.manualRotationDegrees,
                flip = !decoderAppliesExif && exif.flipped,
            )
        } finally {
            decoded.bitmap.recycle()
        }

        try {
            val originalCropLongEdge = maxOf(plan.crop.width, plan.crop.height)
            val decodedLongEdge = maxOf(plan.rotatedWidth, plan.rotatedHeight)
            val sourceCropLongEdge = (originalCropLongEdge.toDouble() * decoded.sourceLongEdge / decodedLongEdge)
                .roundToInt()
            var quality = constraints.recommendedJpegQuality
            val qualityFloor = minOf(quality, 40)
            val buffer = ByteArrayOutputStream()
            while (true) {
                ensureActive()
                buffer.reset()
                if (!bitmap.compress(Bitmap.CompressFormat.JPEG, quality, buffer)) {
                    throw IOException("Could not encode the paper image as JPEG.")
                }
                if (buffer.size().toLong() <= constraints.maxUploadBytes) break
                if (quality > qualityFloor) {
                    quality = (quality - 10).coerceAtLeast(qualityFloor)
                } else {
                    if (bitmap.width == 1 && bitmap.height == 1) {
                        throw IOException("The paper image cannot fit the gateway upload limit.")
                    }
                    val smaller = Bitmap.createScaledBitmap(
                        bitmap, smallerDimension(bitmap.width), smallerDimension(bitmap.height), true,
                    )
                    bitmap.recycle()
                    bitmap = smaller
                }
            }

            val name = input.displayName.substringBeforeLast('.').ifBlank { "paper" }
            PreUploadPreparationReport(
                payload = PreparedUploadPayload(
                    buffer.toByteArray(), ImageFormat.JPEG, "$name.jpg", bitmap.width, bitmap.height,
                ),
                exifRotationAppliedDegrees = exif.degrees,
                transcodedFromHeic = input.sourceFormat == ImageFormat.HEIC,
                downscaledFromLongEdgePx = sourceCropLongEdge.takeIf { it > maxOf(bitmap.width, bitmap.height) },
                durationMs = SystemClock.elapsedRealtime() - start,
                recommendedPreprocessOptions = plan.recommendedPreprocessOptions,
            )
        } finally {
            bitmap.recycle()
        }
    }

    private fun openImage(uri: Uri) =
        resolver.openInputStream(uri) ?: throw IOException("Could not open the paper image.")

    private fun readOrientation(uri: Uri): ExifOrientation = openImage(uri).use { stream ->
        try {
            val exif = ExifInterface(stream)
            ExifOrientation(exif.rotationDegrees, exif.isFlipped)
        } catch (_: IOException) {
            // Formats without readable EXIF use their decoded pixel orientation.
            ExifOrientation(0, false)
        }
    }

    private fun decodeLegacy(uri: Uri): DecodedImage {
        val options = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        openImage(uri).use { BitmapFactory.decodeStream(it, null, options) }
        val longEdge = maxOf(options.outWidth, options.outHeight)
        if (longEdge <= 0) throw IOException("Could not read the paper image dimensions.")
        options.inJustDecodeBounds = false
        options.inSampleSize = sampleSize(longEdge)
        val bitmap = openImage(uri).use { BitmapFactory.decodeStream(it, null, options) }
            ?: throw IOException("Could not decode the paper image.")
        return DecodedImage(bitmap, longEdge)
    }

    @RequiresApi(Build.VERSION_CODES.P)
    private fun decodeModern(resolver: ContentResolver, uri: Uri): DecodedImage {
        val source = ImageDecoder.createSource(resolver, uri)
        var longEdge = 0
        val bitmap = ImageDecoder.decodeBitmap(source) { decoder, info, _ ->
            longEdge = maxOf(info.size.width, info.size.height)
            decoder.allocator = ImageDecoder.ALLOCATOR_SOFTWARE
            decoder.setTargetSampleSize(sampleSize(longEdge))
        }
        return DecodedImage(bitmap, longEdge)
    }

    private fun renderCrop(
        bitmap: Bitmap,
        plan: PreUploadTransformPlan,
        rotation: Int,
        flip: Boolean,
    ): Bitmap {
        val transform = Matrix()
        if (flip) transform.setScale(-1f, 1f)
        transform.postRotate((rotation % 360).toFloat())
        val bounds = RectF(0f, 0f, bitmap.width.toFloat(), bitmap.height.toFloat())
        transform.mapRect(bounds)
        transform.postTranslate(-bounds.left - plan.crop.left, -bounds.top - plan.crop.top)
        transform.postScale(
            plan.outputWidth.toFloat() / plan.crop.width,
            plan.outputHeight.toFloat() / plan.crop.height,
        )
        val cropped = Bitmap.createBitmap(plan.outputWidth, plan.outputHeight, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(cropped)
        canvas.drawColor(Color.WHITE)
        canvas.drawBitmap(bitmap, transform, Paint(Paint.FILTER_BITMAP_FLAG))
        return cropped
    }

    private fun sampleSize(longEdge: Int): Int {
        var sample = 1
        while (longEdge / sample > MAX_DECODED_LONG_EDGE) sample *= 2
        return sample
    }

    private fun smallerDimension(size: Int): Int = (size * 0.8).toInt().coerceAtLeast(1)

    private data class ExifOrientation(val degrees: Int, val flipped: Boolean)
    private data class DecodedImage(val bitmap: Bitmap, val sourceLongEdge: Int)

    private companion object {
        const val MAX_DECODED_LONG_EDGE = 4096
    }
}
