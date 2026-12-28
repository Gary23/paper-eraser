package com.papereraser.android.core.model

/**
 * Fixed-portrait Manual Brush Fallback editor models (aligned with
 * `frontend/src/contracts/canvas-fallback.ts`).
 */

enum class EraseFillStrategy {
    PAPER_WHITE,
    SAMPLED_PAPER_BG,
}

/**
 * Narrow fixed-portrait comparison strategies.
 * Side-by-side split view is intentionally avoided on portrait phone screens.
 */
enum class ComparisonMode {
    HOLD_TO_COMPARE,
    TOGGLE,
}

/**
 * Touch gesture arbitration separating single-finger brush painting from
 * two-finger pinch-zoom / pan navigation.
 */
enum class GestureArbitrationMode {
    IDLE,
    SINGLE_FINGER_BRUSH,
    TWO_FINGER_PAN_ZOOM,
    HOLD_COMPARE,
}

/** Single-hand bottom thumb-zone tabs in fixed-portrait layout. */
enum class PortraitBottomBarTab {
    MANUAL_ERASE,
    RESTORE_ORIGINAL,
    COMPARE,
    EXPORT,
}

/** Android native export targets mapped by `PaperExportPort`. */
enum class ExportTarget {
    MEDIA_STORE_GALLERY,
    SYSTEM_SHARE_SHEET,
    ANDROID_PRINT_MANAGER,
}

data class ScreenPoint(
    val x: Float,
    val y: Float,
)

/** Point in backend `CanonicalCoordinateSpace` pixels `[0..width, 0..height]`. */
data class StrokePoint(
    val x: Float,
    val y: Float,
    val pressure: Float? = null,
)

/**
 * 2D affine transform mapping CanonicalCoordinateSpace <-> portrait viewport pixels:
 *   `screen.x = canonical.x * scale + offsetX`
 *   `screen.y = canonical.y * scale + offsetY`
 */
data class ViewportTransform(
    val scale: Float = 1.0f,
    val offsetX: Float = 0f,
    val offsetY: Float = 0f,
    val minScale: Float = 1.0f,
    val maxScale: Float = 6.0f,
) {
    fun screenToCanonical(point: ScreenPoint): StrokePoint {
        val safeScale = if (scale > 0f) scale else 1.0f
        return StrokePoint(
            x = (point.x - offsetX) / safeScale,
            y = (point.y - offsetY) / safeScale,
        )
    }

    fun canonicalToScreen(point: StrokePoint): ScreenPoint = ScreenPoint(
        x = point.x * scale + offsetX,
        y = point.y * scale + offsetY,
    )
}

data class BrushConfig(
    val tool: BrushToolKind = BrushToolKind.MANUAL_ERASE,
    val sizePx: Float = 28f,
    val hardness: Float = 0.85f,
    val opacity: Float = 1.0f,
    val eraseFillStrategy: EraseFillStrategy = EraseFillStrategy.SAMPLED_PAPER_BG,
    val fillColorHex: String = "#FFFFFF",
)

data class BrushStroke(
    val id: String,
    val tool: BrushToolKind,
    val config: BrushConfig,
    val points: List<StrokePoint>,
    val createdAtMs: Long,
    /** Indices of additional segments within one undoable brush gesture. */
    val segmentStarts: List<Int> = emptyList(),
)

enum class CanvasLayerId {
    RESTORE_SOURCE,
    ERASED_BASE,
    MANUAL_PATCH,
}

data class CanvasLayerDescriptor(
    val id: CanvasLayerId,
    val visible: Boolean,
    val opacity: Float = 1.0f,
    val locked: Boolean = true,
)

/**
 * Three-layer Android Canvas / Skia document model:
 *  - Layer 0 (`RESTORE_SOURCE`): aligned preprocessed canonical image (pixel sampling source)
 *  - Layer 1 (`ERASED_BASE`):    TextIn erased image (default visible base)
 *  - Layer 2 (`MANUAL_PATCH`):   ordered user manual erase / local restore strokes
 */
data class FallbackCanvasDocument(
    val taskId: String,
    val coordinateSpace: CoordinateSpaceDto,
    val erasedBaseImageUrl: String,
    val restoreSourceImageUrl: String,
    val layers: List<CanvasLayerDescriptor> = listOf(
        CanvasLayerDescriptor(CanvasLayerId.RESTORE_SOURCE, visible = false, locked = true),
        CanvasLayerDescriptor(CanvasLayerId.ERASED_BASE, visible = true, locked = true),
        CanvasLayerDescriptor(CanvasLayerId.MANUAL_PATCH, visible = true, locked = false),
    ),
    val strokes: List<BrushStroke> = emptyList(),
)

data class StrokeHistoryState(
    val appliedStrokes: List<BrushStroke> = emptyList(),
    val undoneStrokes: List<BrushStroke> = emptyList(),
) {
    val canUndo: Boolean get() = appliedStrokes.isNotEmpty()
    val canRedo: Boolean get() = undoneStrokes.isNotEmpty()
}

data class ExportCompositeOptions(
    val format: ImageFormat = ImageFormat.JPEG,
    val quality: Int = 92,
) {
    init {
        require(format == ImageFormat.JPEG || format == ImageFormat.PNG) {
            "Export composite format must be JPEG or PNG."
        }
    }
}

data class ExportedPaperAsset(
    val bytes: ByteArray,
    val mimeType: String,
    val width: Int,
    val height: Int,
    val suggestedFilename: String,
) {
    override fun equals(other: Any?): Boolean {
        if (this === other) return true
        if (other !is ExportedPaperAsset) return false
        return bytes.contentEquals(other.bytes) &&
            mimeType == other.mimeType &&
            width == other.width &&
            height == other.height &&
            suggestedFilename == other.suggestedFilename
    }

    override fun hashCode(): Int {
        var result = bytes.contentHashCode()
        result = 31 * result + mimeType.hashCode()
        result = 31 * result + width
        result = 31 * result + height
        result = 31 * result + suggestedFilename.hashCode()
        return result
    }
}
