package com.papereraser.android.feature.editor

import com.papereraser.android.core.model.*
import org.junit.Assert.*
import org.junit.Test

class DefaultManualFallbackCanvasEngineTest {
    private val engine = DefaultManualFallbackCanvasEngine().apply {
        loadDocument(FallbackCanvasDocument("page", CoordinateSpaceDto(1000, 1500), "clean", "source"), 500f, 900f)
    }

    @Test fun fitCentersAndRoundTripsCanonicalPixels() {
        assertEquals(ViewportTransform(.5f, 0f, 75f, .5f, 3f), engine.getViewportTransform())
        val p = StrokePoint(134f, 630f)
        assertEquals(p, engine.screenToCanonical(engine.canonicalToScreen(p)))
        assertNull(engine.beginStrokeAtScreenPoint(ScreenPoint(10f, 30f)))
        assertEquals(ViewportTransform(.2f, 150f, 0f, .2f, 1.2f), engine.resetViewportToFitPortrait(500f, 300f))
    }

    @Test fun pinchAnchorsToPreviousCentroidAndClampsPanAndScale() {
        val anchor = ScreenPoint(200f, 340f)
        val point = engine.screenToCanonical(anchor)
        engine.applyPinchZoomAndPan(2f, 30f, -15f, anchor)
        assertEquals(ScreenPoint(230f, 325f), engine.canonicalToScreen(point))
        val max = engine.applyPinchZoomAndPan(100f, 10000f, -10000f, anchor)
        assertEquals(ViewportTransform(3f, 0f, -3600f, .5f, 3f), max)
        val min = engine.applyPinchZoomAndPan(.001f, -40f, 30f, anchor)
        assertEquals(ViewportTransform(.5f, 0f, 75f, .5f, 3f), min)
    }

    @Test fun twoFingersDiscardUncommittedStrokeAndBlockStrayDots() {
        val p = ScreenPoint(100f, 120f)
        assertNotNull(engine.beginStrokeAtScreenPoint(p))
        engine.appendScreenPoint(ScreenPoint(120f, 130f))
        assertEquals(2, engine.getActiveStroke()?.points?.size)
        engine.applyPinchZoomAndPan(1.2f, 0f, 0f, p)
        assertEquals(GestureArbitrationMode.TWO_FINGER_PAN_ZOOM, engine.getGestureMode())
        assertNull(engine.getActiveStroke())
        assertNull(engine.beginStrokeAtScreenPoint(p))
        assertNull(engine.endStroke())
        assertFalse(engine.getHistoryState().canUndo)
    }

    @Test fun undoRedoPreserveOrderAndBranchingDiscardsRedo() {
        fun stroke(): BrushStroke {
            engine.beginStrokeAtScreenPoint(ScreenPoint(200f, 300f))
            return checkNotNull(engine.endStroke())
        }
        val a = stroke()
        engine.setActiveTool(BrushToolKind.RESTORE_ORIGINAL)
        engine.updateBrushConfig { it.copy(sizePx = 10f) }
        val b = stroke()
        assertEquals(BrushToolKind.RESTORE_ORIGINAL, b.tool)
        assertEquals(10f, b.config.sizePx)
        assertEquals(listOf(a), engine.undo().appliedStrokes)
        assertEquals(listOf(b, a), engine.undo().undoneStrokes)
        assertEquals(listOf(a), engine.redo().appliedStrokes)
        assertEquals(listOf(a, b), engine.redo().appliedStrokes)
        engine.undo()
        stroke()
        assertFalse(engine.getHistoryState().canRedo)
        assertEquals(StrokeHistoryState(), engine.resetAllStrokes())
    }

    @Test fun leavingAndReenteringPaperClipsSegmentsWithoutDraggingAlongEdge() {
        engine.beginStrokeAtScreenPoint(ScreenPoint(50f, 100f))
        engine.appendScreenPoint(ScreenPoint(100f, 50f))
        engine.appendScreenPoint(ScreenPoint(350f, 50f))
        engine.appendScreenPoint(ScreenPoint(400f, 100f))
        val stroke = checkNotNull(engine.endStroke())
        assertEquals(listOf(StrokePoint(100f, 50f), StrokePoint(150f, 0f),
            StrokePoint(750f, 0f), StrokePoint(800f, 50f)), stroke.points)
        assertEquals(listOf(2), stroke.segmentStarts)
        assertTrue(engine.undo().appliedStrokes.isEmpty())
        assertEquals(listOf(stroke), engine.redo().appliedStrokes)
    }
}
