package com.papereraser.android.core.imaging

import com.papereraser.android.core.model.ScreenPoint

/**
 * Live paper-edge framing guidance emitted by CameraX ImageAnalysis in fixed portrait mode.
 */
data class PaperEdgeGuideFrame(
    /** Optional detected 4 paper corners normalized to `[0f..1f]` in portrait preview space. */
    val normalizedQuad: List<ScreenPoint> = emptyList(),
    val isPaperAligned: Boolean = false,
    val hint: CaptureGuideHint = CaptureGuideHint.ALIGN_PAPER_IN_FRAME,
)

enum class CaptureGuideHint {
    ALIGN_PAPER_IN_FRAME,
    MOVE_CLOSER,
    HOLD_STEADY,
    LOW_LIGHT_USE_TORCH,
    READY_TO_CAPTURE,
}

enum class FlashMode {
    OFF,
    AUTO,
    TORCH,
}

/**
 * CameraX capture & live paper-edge guidance port (Phase 1 architecture placeholder).
 *
 * Fixed-portrait ergonomics:
 *  - Preview stream and capture shutter are anchored for single-hand portrait holding;
 *  - Real-time framing guide helps users minimize severe desk tilt before backend
 *    Stage 1 perspective dewarping.
 *
 * TODO(phase1-impl): Bind to CameraX `Preview`, `ImageCapture`, and `ImageAnalysis`
 * lifecycle-aware use cases in the Android implementation batch.
 */
interface PaperCapturePort {
    suspend fun startPreview(flashMode: FlashMode = FlashMode.AUTO)
    suspend fun setFlashMode(flashMode: FlashMode)
    suspend fun capturePaperPhoto(): RawCapturedImageRef
    fun stopPreview()
}
