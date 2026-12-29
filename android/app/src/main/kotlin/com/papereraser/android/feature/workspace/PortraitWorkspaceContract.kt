package com.papereraser.android.feature.workspace

import com.papereraser.android.core.config.SafeAreaInsetsDp
import com.papereraser.android.core.imaging.ExportOutcome
import com.papereraser.android.core.imaging.FlashMode
import com.papereraser.android.core.imaging.PaperEdgeGuideFrame
import com.papereraser.android.core.imaging.RawCapturedImageRef
import com.papereraser.android.core.model.ScreenPoint
import com.papereraser.android.core.model.BrushToolKind
import com.papereraser.android.core.model.ComparisonMode
import com.papereraser.android.core.model.ExportTarget
import com.papereraser.android.core.model.NormalizedCropRectDto
import com.papereraser.android.core.model.PortraitBottomBarTab
import com.papereraser.android.feature.mistakes.PendingMistakeDraft

/**
 * Unidirectional Data Flow (UDF) user & lifecycle intents for the fixed-portrait workspace.
 */
sealed interface PortraitWorkspaceIntent {
    class LoginWithPassword(val username: String, val password: String) : PortraitWorkspaceIntent
    class LoginWithInviteCode(val inviteCode: String, val deviceLabel: String? = null) : PortraitWorkspaceIntent
    data object Logout : PortraitWorkspaceIntent
    data object ClearAuthError : PortraitWorkspaceIntent
    data class UpdateSafeAreaInsets(val insets: SafeAreaInsetsDp) : PortraitWorkspaceIntent
    data class UpdateCaptureGuide(val frame: PaperEdgeGuideFrame) : PortraitWorkspaceIntent
    data class ToggleFlashMode(val flashMode: FlashMode) : PortraitWorkspaceIntent

    data class BeginCropReview(val imageRef: RawCapturedImageRef) : PortraitWorkspaceIntent
    data object RotateCropClockwise90 : PortraitWorkspaceIntent
    data class UpdateCropRect(val cropRect: NormalizedCropRectDto) : PortraitWorkspaceIntent
    data object ResetCropAndRotation : PortraitWorkspaceIntent
    data object ConfirmCropAndErase : PortraitWorkspaceIntent
    data object PrepareDirectMistakeDraft : PortraitWorkspaceIntent
    data object PrepareEditedMistakeDraft : PortraitWorkspaceIntent

    data class SubmitCapturedImage(val imageRef: RawCapturedImageRef) : PortraitWorkspaceIntent
    data object RetryLastFailedTask : PortraitWorkspaceIntent

    /** Lifecycle hooks for Android ProcessLifecycleOwner / Activity onPause & onResume. */
    data object OnAppBackgrounded : PortraitWorkspaceIntent
    data object OnAppResumed : PortraitWorkspaceIntent

    /** Manual Brush Fallback editing actions (fixed portrait bottom thumb-zone bar). */
    data class SelectBottomTab(val tab: PortraitBottomBarTab) : PortraitWorkspaceIntent
    data class SelectBrushTool(val tool: BrushToolKind) : PortraitWorkspaceIntent
    data class UpdateBrushSizePx(val sizePx: Float) : PortraitWorkspaceIntent
    data class SetComparisonMode(val mode: ComparisonMode) : PortraitWorkspaceIntent
    data class SetComparingOriginal(val active: Boolean) : PortraitWorkspaceIntent
    data class FitCanvas(val width: Float, val height: Float) : PortraitWorkspaceIntent
    data class BeginStroke(val point: ScreenPoint) : PortraitWorkspaceIntent
    data class AppendStroke(val point: ScreenPoint) : PortraitWorkspaceIntent
    data class TransformCanvas(val zoom: Float, val dx: Float, val dy: Float, val anchor: ScreenPoint) : PortraitWorkspaceIntent
    data object EndStroke : PortraitWorkspaceIntent
    data object CancelGesture : PortraitWorkspaceIntent
    data object UndoStroke : PortraitWorkspaceIntent
    data object RedoStroke : PortraitWorkspaceIntent
    data object ResetAllManualStrokes : PortraitWorkspaceIntent

    data class ExportCleanPaper(val target: ExportTarget) : PortraitWorkspaceIntent
    data object ReturnToCapture : PortraitWorkspaceIntent
}

/** One-shot UI side effects emitted by the UDF ViewModel. */
sealed interface PortraitWorkspaceEffect {
    data class ShowTransientBanner(val message: String) : PortraitWorkspaceEffect
    data class MistakeDraftReady(val draft: PendingMistakeDraft) : PortraitWorkspaceEffect
    data class ExportCompleted(val outcome: ExportOutcome) : PortraitWorkspaceEffect
    data object RequestCameraPermission : PortraitWorkspaceEffect
}

/**
 * MVVM / UDF state-holder contract for Phase 1 Android client.
 */
interface PortraitWorkspaceStateHolder {
    val currentState: PortraitWorkspaceUiState
    fun dispatch(intent: PortraitWorkspaceIntent)
}
