package com.papereraser.android.feature.workspace

import com.papereraser.android.core.config.GatewaySettings
import com.papereraser.android.core.config.PortraitOrientationPolicy
import com.papereraser.android.core.config.SafeAreaInsetsDp
import com.papereraser.android.core.imaging.FlashMode
import com.papereraser.android.core.imaging.PaperEdgeGuideFrame
import com.papereraser.android.core.imaging.RawCapturedImageRef
import com.papereraser.android.core.model.ApiErrorDto
import com.papereraser.android.core.model.AuthUserDto
import com.papereraser.android.core.model.BrushStroke
import com.papereraser.android.core.model.BrushConfig
import com.papereraser.android.core.model.ClientUploadConstraintsDto
import com.papereraser.android.core.model.ComparisonMode
import com.papereraser.android.core.model.EraseMode
import com.papereraser.android.core.model.EraseResponseDto
import com.papereraser.android.core.model.ExportTarget
import com.papereraser.android.core.model.FallbackCanvasDocument
import com.papereraser.android.core.model.GestureArbitrationMode
import com.papereraser.android.core.model.NormalizedCropRectDto
import com.papereraser.android.core.model.PortraitBottomBarTab
import com.papereraser.android.core.model.StrokeHistoryState
import com.papereraser.android.core.model.ViewportTransform

/**
 * Single-paper Phase 1 lifecycle phases on fixed-portrait Android.
 *
 * `selectedMode` stays locked to `EraseMode.RAW_ERASE` as the Phase 2 seam.
 */
enum class PortraitWorkspacePhase {
    LOGIN,
    CAPTURE_GUIDE,
    CROP_ROTATE_REVIEW,
    PRE_COMPRESSING,
    UPLOADING,
    ERASING,
    RECOVERING_TASK,
    FALLBACK_EDITING,
    EXPORTING,
    ERROR,
}

data class PendingCropReviewState(
    val imageRef: RawCapturedImageRef,
    val rotationDegrees: Int = 0,
    val cropRect: NormalizedCropRectDto = NormalizedCropRectDto(),
)

/**
 * Tracks mobile app background/foreground interruptions while an upload/erasure
 * request is in flight so the ViewModel can recover via `GET /api/v1/tasks/{taskId}`.
 */
data class BackgroundRecoveryState(
    val pendingTaskId: String? = null,
    val isAppInBackground: Boolean = false,
    val needsRecoveryPollOnResume: Boolean = false,
    val submittedAtEpochMs: Long? = null,
)

/**
 * Fixed-portrait single-hand bottom toolbar + safe area chrome state.
 */
data class PortraitChromeState(
    val orientationPolicy: PortraitOrientationPolicy = PortraitOrientationPolicy(),
    val safeAreaInsets: SafeAreaInsetsDp = SafeAreaInsetsDp(),
    val activeBottomTab: PortraitBottomBarTab = PortraitBottomBarTab.MANUAL_ERASE,
    val comparisonMode: ComparisonMode = ComparisonMode.HOLD_TO_COMPARE,
    val isComparingOriginal: Boolean = false,
    val lastExportTarget: ExportTarget? = null,
)

/**
 * Immutable UDF UI State observed by Jetpack Compose screens.
 */
data class PortraitWorkspaceUiState(
    val phase: PortraitWorkspacePhase = PortraitWorkspacePhase.LOGIN,
    val currentUser: AuthUserDto? = null,
    val isSubmittingAuth: Boolean = false,
    val authErrorMessage: String? = null,
    val gatewayBaseUrl: String = GatewaySettings.DEFAULT_GATEWAY_BASE_URL,
    /** Phase 1 locks this to `RAW_ERASE`; extension seam for Phase 2 dual-mode. */
    val selectedMode: EraseMode = EraseMode.RAW_ERASE,
    val uploadConstraints: ClientUploadConstraintsDto = ClientUploadConstraintsDto(),
    val flashMode: FlashMode = FlashMode.AUTO,
    val captureGuide: PaperEdgeGuideFrame = PaperEdgeGuideFrame(),
    val lastCapturedImageRef: RawCapturedImageRef? = null,
    val gatewayStatus: String = "正在检查网关…",
    val activeStroke: BrushStroke? = null,
    val lastResponse: EraseResponseDto? = null,
    val canvasDocument: FallbackCanvasDocument? = null,
    val brushConfig: BrushConfig = BrushConfig(),
    val viewport: ViewportTransform = ViewportTransform(),
    val gestureMode: GestureArbitrationMode = GestureArbitrationMode.IDLE,
    val strokeHistory: StrokeHistoryState = StrokeHistoryState(),
    val chrome: PortraitChromeState = PortraitChromeState(),
    val recovery: BackgroundRecoveryState = BackgroundRecoveryState(),
    val error: ApiErrorDto? = null,
    val isPreparingMistakeDraft: Boolean = false,
    val pendingCropReview: PendingCropReviewState? = null,
)
