package com.papereraser.android.feature.editor

import android.graphics.*
import com.papereraser.android.core.model.*
import com.papereraser.android.core.model.ImageFormat
import java.io.ByteArrayOutputStream
import kotlinx.coroutines.*
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

class AndroidFallbackLayerComposer : FallbackLayerComposer {
    private class Layers(val base: Bitmap, val source: Bitmap, space: CoordinateSpaceDto) {
        val bounds = RectF(0f, 0f, space.width.toFloat(), space.height.toFloat())
        val shader = BitmapShader(source, Shader.TileMode.CLAMP, Shader.TileMode.CLAMP).apply {
            setLocalMatrix(Matrix().apply { setScale(bounds.width() / source.width, bounds.height() / source.height) })
        }
        val paths = mutableMapOf<String, Patch>()
    }

    private data class Patch(val stroke: BrushStroke, val path: Path, val dots: List<StrokePoint>, val paint: Paint)
    private val bitmapWork = Mutex()
    private var layers: Layers? = null
    private var frame: (Canvas) -> Unit = {}

    override suspend fun bindSurface(
        surface: SkiaCanvasSurfaceDescriptor, document: FallbackCanvasDocument,
        erasedImageBytes: ByteArray, restoreSourceImageBytes: ByteArray,
    ) = bitmapWork.withLock {
        releaseBitmaps()
        val space = document.coordinateSpace
        var base: Bitmap? = null
        var source: Bitmap? = null
        try {
            withContext(Dispatchers.Default) {
                base = decode(erasedImageBytes, space)
                ensureActive()
                source = decode(restoreSourceImageBytes, space)
            }
            synchronized(this) {
                val clean = checkNotNull(base)
                val original = checkNotNull(source)
                require(clean.width == original.width && clean.height == original.height)
                layers = Layers(clean, original, space)
                base = null
                source = null
            }
        } finally {
            base?.recycle()
            source?.recycle()
        }
    }

    private fun decode(bytes: ByteArray, space: CoordinateSpaceDto): Bitmap {
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeByteArray(bytes, 0, bytes.size, bounds)
        val width = bounds.outWidth
        val height = bounds.outHeight
        require(width == space.width && height == space.height)
        require(width in 1..32_768 && height in 1..32_768 && width.toLong() * height <= 100_000_000)
        fun sampledSize(size: Int, sample: Int) = (size + sample - 1L) / sample
        var sample = 1
        while (sampledSize(width, sample) * sampledSize(height, sample) > MAX_PIXELS) sample *= 2
        val options = BitmapFactory.Options().apply {
            inSampleSize = sample
            inPreferredConfig = Bitmap.Config.ARGB_8888
            inPreferredColorSpace = ColorSpace.get(ColorSpace.Named.SRGB)
        }
        val bitmap = requireNotNull(BitmapFactory.decodeByteArray(bytes, 0, bytes.size, options))
        if (bitmap.allocationByteCount > MAX_PIXELS * 4) {
            bitmap.recycle()
            throw IllegalArgumentException("Decoded editor image exceeds its memory budget.")
        }
        return bitmap.apply { density = Bitmap.DENSITY_NONE }
    }

    @Synchronized override fun renderFrame(
        strokes: List<BrushStroke>, viewport: ViewportTransform, comparisonMode: ComparisonMode, showingOriginal: Boolean,
    ) {
        frame = { canvas ->
            val save = canvas.save()
            try {
                canvas.translate(viewport.offsetX, viewport.offsetY)
                canvas.scale(viewport.scale, viewport.scale)
                layers?.draw(canvas, strokes, showingOriginal)
            } finally {
                canvas.restoreToCount(save)
            }
        }
    }

    @Synchronized fun drawIntoCanvas(canvas: Canvas) = frame(canvas)

    private fun Layers.draw(canvas: Canvas, strokes: List<BrushStroke>, original: Boolean) {
        canvas.clipRect(bounds)
        canvas.drawBitmap(if (original) source else base, null, bounds, Paint(Paint.FILTER_BITMAP_FLAG))
        if (original) return
        if (paths.size > strokes.size + 16) paths.keys.retainAll(strokes.map { it.id }.toSet())
        for (stroke in strokes) {
            val first = stroke.points.firstOrNull() ?: continue
            val patch = paths[stroke.id]?.takeIf { it.stroke === stroke } ?: makePatch(stroke, first).also {
                paths[stroke.id] = it
            }
            drawPatch(canvas, patch)
        }
    }

    private fun Layers.makePatch(stroke: BrushStroke, first: StrokePoint): Patch {
        val paint = Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG).apply {
            strokeCap = Paint.Cap.ROUND
            strokeJoin = Paint.Join.ROUND
            if (stroke.tool == BrushToolKind.RESTORE_ORIGINAL) shader = this@makePatch.shader
            else color = when (stroke.config.eraseFillStrategy) {
                EraseFillStrategy.PAPER_WHITE ->
                    runCatching { Color.parseColor(stroke.config.fillColorHex) }.getOrDefault(Color.WHITE)
                EraseFillStrategy.SAMPLED_PAPER_BG ->
                    samplePaper(base, first.x * base.width / bounds.width(), first.y * base.height / bounds.height())
            }
        }
        val path = Path()
        val dots = mutableListOf<StrokePoint>()
        var start = 0
        for (end in stroke.segmentStarts + stroke.points.size) {
            val point = stroke.points[start]
            if (end == start + 1) {
                dots += point
            } else {
                path.moveTo(point.x, point.y)
                for (i in start + 1 until end) path.lineTo(stroke.points[i].x, stroke.points[i].y)
            }
            start = end
        }
        return Patch(stroke, path, dots, paint)
    }

    private fun drawPatch(canvas: Canvas, patch: Patch) {
        val (stroke, path, dots, paint) = patch
        val hardness = stroke.config.hardness.coerceIn(0f, 1f)
        val opacity = Color.alpha(paint.color) / 255f * stroke.config.opacity.coerceIn(0f, 1f)
        val steps = if (hardness == 1f) 1 else 8
        val baseAlpha = paint.alpha
        var applied = 0f
        // Draw successively narrower passes to feather the edge on both hardware and software Canvas.
        for (step in 1..steps) {
            val width = stroke.config.sizePx * (1f - (1f - hardness) * (step - 1) / steps)
            val coverage = opacity * step / steps
            paint.alpha = (255 * (coverage - applied) / (1f - applied)).toInt()
            applied = coverage
            paint.strokeWidth = width
            paint.style = Paint.Style.STROKE
            if (!path.isEmpty) canvas.drawPath(path, paint)
            paint.style = Paint.Style.FILL
            for (dot in dots) canvas.drawCircle(dot.x, dot.y, width / 2, paint)
        }
        paint.alpha = baseAlpha
    }

    private fun samplePaper(bitmap: Bitmap, startX: Float, startY: Float): Int {
        var r = 0
        var g = 0
        var b = 0
        var count = 0
        for (dy in -12..12 step 3) for (dx in -12..12 step 3) {
            val x = startX.toInt() + dx
            val y = startY.toInt() + dy
            if (x !in 0 until bitmap.width || y !in 0 until bitmap.height) continue
            val c = bitmap.getPixel(x, y)
            if (minOf(Color.red(c), Color.green(c), Color.blue(c)) < 175) continue
            r += Color.red(c)
            g += Color.green(c)
            b += Color.blue(c)
            count++
        }
        return if (count == 0) Color.WHITE else Color.rgb(r / count, g / count, b / count)
    }

    override suspend fun exportFlattenedComposite(
        strokes: List<BrushStroke>, options: ExportCompositeOptions,
    ): ExportedPaperAsset = bitmapWork.withLock {
        withContext(Dispatchers.Default) {
            var composite: Bitmap? = null
            try {
                val flattened = synchronized(this@AndroidFallbackLayerComposer) {
                    ensureActive()
                    val images = checkNotNull(layers)
                    Bitmap.createBitmap(images.base.width, images.base.height, Bitmap.Config.ARGB_8888).also { bitmap ->
                        composite = bitmap
                        val canvas = Canvas(bitmap)
                        canvas.scale(bitmap.width / images.bounds.width(), bitmap.height / images.bounds.height())
                        images.draw(canvas, strokes, false)
                    }
                }
                val png = options.format == ImageFormat.PNG
                val format = if (png) Bitmap.CompressFormat.PNG else Bitmap.CompressFormat.JPEG
                val bytes = ByteArrayOutputStream()
                check(flattened.compress(format, options.quality.coerceIn(0, 100), bytes))
                ExportedPaperAsset(bytes.toByteArray(), options.format.mimeType, flattened.width, flattened.height,
                    "paper-${System.currentTimeMillis()}.${if (png) "png" else "jpg"}")
            } finally {
                composite?.recycle()
            }
        }
    }

    @Synchronized override fun releaseBitmaps() {
        frame = {}
        layers?.run {
            source.recycle()
            base.recycle()
        }
        layers = null
    }

    private companion object {
        const val MAX_PIXELS = 9_000_000
    }
}
