package com.papereraser.android.feature.editor

import com.papereraser.android.core.model.BrushConfig
import com.papereraser.android.core.model.BrushStroke
import com.papereraser.android.core.model.BrushToolKind
import com.papereraser.android.core.model.FallbackCanvasDocument
import com.papereraser.android.core.model.GestureArbitrationMode
import com.papereraser.android.core.model.ScreenPoint
import com.papereraser.android.core.model.StrokeHistoryState
import com.papereraser.android.core.model.StrokePoint
import com.papereraser.android.core.model.ViewportTransform

/**
 * Touch-first Manual Brush Fallback controller contract for fixed-portrait Android editing.
 *
 * Addresses field-tested TextIn pain point #2 (neat pencil digits / faint box ghosts):
 *  - Maps portrait screen touch coordinates <-> backend `CanonicalCoordinateSpace` pixels;
 *  - Arbitrates single-finger brush strokes vs two-finger pinch-zoom / pan gestures so
 *    zooming into tiny pencil digits never leaves accidental stray dots;
 *  - Maintains ordered undo / redo stroke history for `manual_erase` & `restore_original`.
 *
 * TODO(phase1-impl): Provide concrete implementation wired to Jetpack Compose
 * `pointerInput` multi-touch detector and `FallbackLayerComposer`.
 */
interface ManualFallbackCanvasEngine {
    fun loadDocument(document: FallbackCanvasDocument, viewportWidthPx: Float, viewportHeightPx: Float)

    fun setActiveTool(tool: BrushToolKind)
    fun updateBrushConfig(transform: (BrushConfig) -> BrushConfig)
    fun getBrushConfig(): BrushConfig

    fun getViewportTransform(): ViewportTransform
    fun applyPinchZoomAndPan(
        zoomFactorDelta: Float,
        panDeltaX: Float,
        panDeltaY: Float,
        centroidScreenPoint: ScreenPoint,
    ): ViewportTransform

    fun resetViewportToFitPortrait(viewportWidthPx: Float, viewportHeightPx: Float): ViewportTransform

    fun getGestureMode(): GestureArbitrationMode
    fun setGestureMode(mode: GestureArbitrationMode)

    fun screenToCanonical(point: ScreenPoint): StrokePoint
    fun canonicalToScreen(point: StrokePoint): ScreenPoint

    fun beginStrokeAtScreenPoint(point: ScreenPoint, pressure: Float? = null): BrushStroke?
    fun appendScreenPoint(point: ScreenPoint, pressure: Float? = null)
    fun endStroke(): BrushStroke?
    fun cancelActiveStroke()

    fun undo(): StrokeHistoryState
    fun redo(): StrokeHistoryState
    fun resetAllStrokes(): StrokeHistoryState
    fun getHistoryState(): StrokeHistoryState
}
