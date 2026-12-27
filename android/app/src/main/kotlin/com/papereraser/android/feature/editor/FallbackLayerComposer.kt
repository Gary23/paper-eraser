package com.papereraser.android.feature.editor

import com.papereraser.android.core.model.BrushStroke
import com.papereraser.android.core.model.ComparisonMode
import com.papereraser.android.core.model.ExportCompositeOptions
import com.papereraser.android.core.model.ExportedPaperAsset
import com.papereraser.android.core.model.FallbackCanvasDocument
import com.papereraser.android.core.model.ViewportTransform

/**
 * Platform-agnostic descriptor for an Android Canvas / Skia rendering surface.
 *
 * Keeps the Phase 1 contract free of Android SDK `android.graphics.Canvas` / `Bitmap`
 * hard dependencies so core editor contracts remain pure Kotlin and unit-testable.
 */
data class SkiaCanvasSurfaceDescriptor(
    val surfaceId: String,
    val viewportWidthPx: Int,
    val viewportHeightPx: Int,
    val density: Float,
)

/**
 * Three-layer Android Canvas / Skia compositor contract for Manual Brush Fallback.
 *
 * Rendering semantics:
 *  1. Layer 0 (`restore_source`): aligned `preprocessed` bitmap loaded as pixel sampling source;
 *  2. Layer 1 (`erased_base`):    TextIn erased bitmap drawn under `ViewportTransform`;
 *  3. Layer 2 (`manual_patch`):   chronological stroke replay in `CanonicalCoordinateSpace`:
 *      - `MANUAL_ERASE`:     paint sampled paper background or paper white over missed handwriting;
 *      - `RESTORE_ORIGINAL`: mask along stroke path (`BitmapShader` / `PorterDuff` clip)
 *                            and copy 1:1 aligned pixels from Layer 0 (`restore_source`).
 *  4. Fixed-portrait comparison: supports `HOLD_TO_COMPARE` or `TOGGLE` full-frame swap
 *     to Layer 0 instead of cramped side-by-side split view.
 *
 * TODO(phase1-impl): Implement using Android `Canvas` / Skia `BitmapShader` +
 * hardware-accelerated Compose `Canvas` layer and offscreen full-resolution export.
 */
interface FallbackLayerComposer {
    suspend fun bindSurface(
        surface: SkiaCanvasSurfaceDescriptor,
        document: FallbackCanvasDocument,
        erasedImageBytes: ByteArray,
        restoreSourceImageBytes: ByteArray,
    )

    fun renderFrame(
        strokes: List<BrushStroke>,
        viewport: ViewportTransform,
        comparisonMode: ComparisonMode = ComparisonMode.HOLD_TO_COMPARE,
        showingOriginal: Boolean = false,
    )

    suspend fun exportFlattenedComposite(
        strokes: List<BrushStroke>,
        options: ExportCompositeOptions = ExportCompositeOptions(),
    ): ExportedPaperAsset

    fun releaseBitmaps()
}
