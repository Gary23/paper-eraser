package com.papereraser.android.feature.editor

import com.papereraser.android.core.model.*
import com.papereraser.android.core.model.GestureArbitrationMode.*
import java.util.UUID

class DefaultManualFallbackCanvasEngine : ManualFallbackCanvasEngine {
    private lateinit var space: CoordinateSpaceDto
    private var width = 0f
    private var height = 0f
    private var viewport = ViewportTransform()
    private var config = BrushConfig()
    private var history = StrokeHistoryState()
    private var active: BrushStroke? = null
    private var previousPointer: StrokePoint? = null
    private var gesture = IDLE

    override fun loadDocument(document: FallbackCanvasDocument, viewportWidthPx: Float, viewportHeightPx: Float) {
        space = document.coordinateSpace
        require(space.width > 0 && space.height > 0)
        history = StrokeHistoryState(document.strokes.toList())
        config = BrushConfig()
        resetViewportToFitPortrait(viewportWidthPx, viewportHeightPx)
    }

    override fun resetViewportToFitPortrait(viewportWidthPx: Float, viewportHeightPx: Float): ViewportTransform {
        require(viewportWidthPx > 0 && viewportHeightPx > 0)
        setGestureMode(IDLE)
        width = viewportWidthPx
        height = viewportHeightPx
        val fit = minOf(width / space.width, height / space.height)
        viewport = ViewportTransform(fit, (width - space.width * fit) / 2, (height - space.height * fit) / 2, fit, fit * 6)
        return viewport
    }

    override fun applyPinchZoomAndPan(
        zoomFactorDelta: Float, panDeltaX: Float, panDeltaY: Float, centroidScreenPoint: ScreenPoint,
    ): ViewportTransform {
        setGestureMode(TWO_FINGER_PAN_ZOOM)
        val anchor = screenToCanonical(centroidScreenPoint)
        val scale = (viewport.scale * zoomFactorDelta).coerceIn(viewport.minScale, viewport.maxScale)
        fun constrain(offset: Float, gap: Float) = if (gap >= 0) gap / 2 else offset.coerceIn(gap, 0f)
        viewport = viewport.copy(
            scale = scale,
            offsetX = constrain(centroidScreenPoint.x + panDeltaX - anchor.x * scale, width - space.width * scale),
            offsetY = constrain(centroidScreenPoint.y + panDeltaY - anchor.y * scale, height - space.height * scale),
        )
        return viewport
    }

    override fun getViewportTransform() = viewport
    override fun screenToCanonical(point: ScreenPoint) = viewport.screenToCanonical(point)
    override fun canonicalToScreen(point: StrokePoint) = viewport.canonicalToScreen(point)
    override fun getBrushConfig() = config
    override fun setActiveTool(tool: BrushToolKind) = updateBrushConfig { it.copy(tool = tool) }
    override fun updateBrushConfig(transform: (BrushConfig) -> BrushConfig) {
        config = transform(config).also { require(it.sizePx.isFinite() && it.sizePx > 0f) }
    }

    override fun getGestureMode() = gesture
    override fun setGestureMode(mode: GestureArbitrationMode) {
        if (mode != SINGLE_FINGER_BRUSH) cancelActiveStroke()
        gesture = mode
    }

    override fun beginStrokeAtScreenPoint(point: ScreenPoint, pressure: Float?): BrushStroke? {
        if (gesture == TWO_FINGER_PAN_ZOOM || gesture == HOLD_COMPARE || !::space.isInitialized) return null
        val start = screenToCanonical(point).copy(pressure = pressure)
        if (!insidePaper(start)) return null
        gesture = SINGLE_FINGER_BRUSH
        previousPointer = start
        active = BrushStroke(UUID.randomUUID().toString(), config.tool, config, listOf(start), System.currentTimeMillis())
        return active
    }

    override fun appendScreenPoint(point: ScreenPoint, pressure: Float?) {
        val stroke = active ?: return
        val previous = checkNotNull(previousPointer)
        val next = screenToCanonical(point).copy(pressure = pressure)
        if (!next.x.isFinite() || !next.y.isFinite()) return
        previousPointer = next
        val (entry, exit) = clipSegment(previous, next) ?: return
        val startsSegment = !insidePaper(previous)
        val points = if (startsSegment) stroke.points + entry else stroke.points
        active = stroke.copy(
            points = if (points.last() == exit) points else points + exit,
            segmentStarts = if (startsSegment) stroke.segmentStarts + stroke.points.size else stroke.segmentStarts,
        )
    }

    private fun insidePaper(point: StrokePoint) =
        point.x in 0f..space.width.toFloat() && point.y in 0f..space.height.toFloat()

    // Liang–Barsky clips the interval along the pointer segment against all four edges.
    private fun clipSegment(from: StrokePoint, to: StrokePoint): Pair<StrokePoint, StrokePoint>? {
        val dx = to.x.toDouble() - from.x
        val dy = to.y.toDouble() - from.y
        var entry = 0.0
        var exit = 1.0
        fun clip(delta: Double, distance: Double): Boolean {
            if (delta == 0.0) return distance >= 0.0
            val t = distance / delta
            if (delta < 0.0) entry = maxOf(entry, t) else exit = minOf(exit, t)
            return entry <= exit
        }
        if (!clip(-dx, from.x.toDouble()) || !clip(dx, space.width.toDouble() - from.x) ||
            !clip(-dy, from.y.toDouble()) || !clip(dy, space.height.toDouble() - from.y)
        ) return null

        fun pointAt(t: Double): StrokePoint {
            if (t == 0.0) return from
            if (t == 1.0) return to
            val pressure = from.pressure?.let { start ->
                to.pressure?.let { end -> (start + (end - start) * t).toFloat() }
            }
            return StrokePoint((from.x + dx * t).toFloat(), (from.y + dy * t).toFloat(), pressure)
        }
        return pointAt(entry) to pointAt(exit)
    }

    override fun getActiveStroke() = active
    override fun endStroke(): BrushStroke? {
        val stroke = active ?: return null
        history = StrokeHistoryState(history.appliedStrokes + stroke)
        cancelActiveStroke()
        return stroke
    }

    override fun cancelActiveStroke() {
        active = null
        previousPointer = null
        if (gesture == SINGLE_FINGER_BRUSH) gesture = IDLE
    }

    override fun getHistoryState() = history
    override fun undo(): StrokeHistoryState {
        cancelActiveStroke()
        val last = history.appliedStrokes.lastOrNull() ?: return history
        history = StrokeHistoryState(history.appliedStrokes.dropLast(1), history.undoneStrokes + last)
        return history
    }

    override fun redo(): StrokeHistoryState {
        cancelActiveStroke()
        val last = history.undoneStrokes.lastOrNull() ?: return history
        history = StrokeHistoryState(history.appliedStrokes + last, history.undoneStrokes.dropLast(1))
        return history
    }

    override fun resetAllStrokes(): StrokeHistoryState {
        cancelActiveStroke()
        history = StrokeHistoryState()
        return history
    }
}
