package com.papereraser.android.feature.workspace

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import androidx.lifecycle.viewModelScope
import com.papereraser.android.core.config.*
import com.papereraser.android.core.imaging.*
import com.papereraser.android.core.model.*
import com.papereraser.android.core.network.*
import com.papereraser.android.feature.editor.*
import com.papereraser.android.feature.workspace.PortraitWorkspaceIntent.*
import com.papereraser.android.feature.workspace.PortraitWorkspacePhase.*
import java.util.UUID
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.*

class PortraitWorkspaceViewModel(
    private var gateway: EraseGatewayApi,
    private val preparer: PreUploadImagePreparer,
    val composer: FallbackLayerComposer,
    private val engine: ManualFallbackCanvasEngine,
    var exportPort: PaperExportPort? = null,
    private val store: GatewaySettingsStore? = null,
    private val gatewayFactory: (GatewaySettings) -> EraseGatewayApi = { OkHttpEraseGatewayApi(it) },
    private val dispatcher: CoroutineDispatcher = Dispatchers.Main.immediate,
    private val recoveryDelaysMs: List<Long> = listOf(0L, 500L, 1_000L, 2_000L) + List(12) { 5_000L },
    private val recoveryTimeoutMs: Long = 60_000L,
    private val discardCapture: (RawCapturedImageRef) -> Unit = {},
) : ViewModel(), PortraitWorkspaceStateHolder {
    companion object {
        fun factory(create: () -> PortraitWorkspaceViewModel) = viewModelFactory { initializer { create() } }
    }

    private val mutable = MutableStateFlow(PortraitWorkspaceUiState())
    val state = mutable.asStateFlow()
    override val currentState get() = state.value
    private val events = MutableSharedFlow<PortraitWorkspaceEffect>(extraBufferCapacity = 4)
    val effects = events.asSharedFlow()
    private var activeTaskJob: Job? = null
    private var exportJob: Job? = null
    private var postingTaskId: String? = null
    private var polling: Job? = null
    private var health: Job? = null
    private var lastAdjustment = PreUploadEditAdjustment()

    fun saveSettings(settings: GatewaySettings) {
        val client = gatewayFactory(settings)
        store?.save(settings)
        clearPaper()
        gateway = client
        mutable.value = currentState.copy(uploadConstraints = ClientUploadConstraintsDto())
        checkHealth()
    }

    private fun checkHealth() {
        health?.cancel()
        val gatewaySnapshot = gateway
        mutable.value = currentState.copy(gatewayStatus = "正在检查网关…")
        health = viewModelScope.launch(dispatcher) {
            val result = gatewaySnapshot.checkHealth()
            ensureActive()
            mutable.value = when (result) {
                is GatewayResult.Success -> currentState.copy(
                    uploadConstraints = result.data.uploadConstraints,
                    gatewayStatus = "网关 · ${result.data.status}",
                )
                is GatewayResult.Failure -> currentState.copy(gatewayStatus = "网关不可用，请检查设置")
            }
        }
    }

    override fun dispatch(intent: PortraitWorkspaceIntent) {
        val s = currentState
        val review = s.pendingCropReview
        when (intent) {
            InitializeGatewayHealth -> checkHealth()
            is UpdateSafeAreaInsets -> mutable.value = s.copy(chrome = s.chrome.copy(safeAreaInsets = intent.insets))
            is UpdateCaptureGuide -> mutable.value = s.copy(captureGuide = intent.frame)
            is ToggleFlashMode -> mutable.value = s.copy(flashMode = intent.flashMode)
            is BeginCropReview -> {
                clearPaper(keep = intent.imageRef)
                mutable.value = currentState.copy(phase = CROP_ROTATE_REVIEW,
                    pendingCropReview = PendingCropReviewState(intent.imageRef), lastCapturedImageRef = intent.imageRef)
            }
            RotateCropClockwise90 -> if (review != null) {
                val r = review.cropRect
                mutable.value = s.copy(pendingCropReview = review.copy(
                    rotationDegrees = (review.rotationDegrees + 90) % 360,
                    cropRect = NormalizedCropRectDto(1f - r.bottom, r.left, 1f - r.top, r.right),
                ))
            }
            is UpdateCropRect -> if (review != null) {
                mutable.value = s.copy(pendingCropReview = review.copy(cropRect = clampNormalizedCropRect(intent.cropRect)))
            }
            ResetCropAndRotation -> if (review != null) {
                mutable.value = s.copy(pendingCropReview = PendingCropReviewState(review.imageRef))
            }
            ConfirmCropAndErase -> if (review != null) {
                submit(review.imageRef, PreUploadEditAdjustment(review.rotationDegrees, review.cropRect))
            }
            is SubmitCapturedImage -> submit(intent.imageRef, PreUploadEditAdjustment())
            RetryLastFailedTask -> if (s.phase == ERROR) retry()
            ReturnToCapture -> clearPaper()
            OnAppBackgrounded -> {
                mutable.value = s.copy(recovery = s.recovery.copy(
                    isAppInBackground = true,
                    needsRecoveryPollOnResume = s.recovery.pendingTaskId != null &&
                        (s.phase == UPLOADING || s.phase == ERASING || s.phase == RECOVERING_TASK),
                ))
            }
            OnAppResumed -> {
                val id = s.recovery.pendingTaskId
                mutable.value = s.copy(recovery = s.recovery.copy(isAppInBackground = false, needsRecoveryPollOnResume = false))
                if (s.recovery.needsRecoveryPollOnResume && id != null && polling?.isActive != true) {
                    pollTaskRecovery(gateway, id)
                }
            }
            else -> if (s.phase == FALLBACK_EDITING) edit(intent)
        }
    }

    private fun clearPaper(keep: RawCapturedImageRef? = null) {
        activeTaskJob?.cancel()
        exportJob?.cancel()
        polling?.cancel()
        postingTaskId = null
        currentState.lastCapturedImageRef?.takeUnless { it.sourceUri == keep?.sourceUri }?.let(discardCapture)
        composer.releaseBitmaps()
        engine.setGestureMode(GestureArbitrationMode.IDLE)
        engine.resetAllStrokes()
        val s = currentState
        mutable.value = PortraitWorkspaceUiState(
            uploadConstraints = s.uploadConstraints, gatewayStatus = s.gatewayStatus, flashMode = s.flashMode,
            chrome = PortraitChromeState(safeAreaInsets = s.chrome.safeAreaInsets),
            recovery = BackgroundRecoveryState(isAppInBackground = s.recovery.isAppInBackground),
        )
    }

    private class GatewayFailure(val detail: ApiErrorDto) : Exception()
    private fun <T> GatewayResult<T>.value(): T = when (this) {
        is GatewayResult.Success -> data
        is GatewayResult.Failure -> throw GatewayFailure(error)
    }

    private fun showError(error: ApiErrorDto) {
        mutable.value = currentState.copy(phase = ERROR, error = error)
    }

    private fun clearedRecovery() = BackgroundRecoveryState(isAppInBackground = currentState.recovery.isAppInBackground)

    private fun runOperation(block: suspend CoroutineScope.() -> Unit): Job = viewModelScope.launch(dispatcher) {
        try {
            block()
        } catch (e: Exception) {
            ensureActive()
            val error = (e as? GatewayFailure)?.detail ?: ApiErrorDto("IMAGE_ERROR", "无法处理图片，请重新选图或重试。", true)
            showError(error)
        }
    }

    private fun retry() {
        val s = currentState
        val gatewaySnapshot = gateway
        val response = s.lastResponse
        val pendingId = s.recovery.pendingTaskId
        when {
            response != null -> {
                mutable.value = s.copy(phase = RECOVERING_TASK, error = null)
                polling = runOperation { loadResult(gatewaySnapshot, response) }
            }
            pendingId != null -> pollTaskRecovery(gatewaySnapshot, pendingId, resubmitIfMissing = true)
            else -> s.lastCapturedImageRef?.let { submit(it, lastAdjustment) }
        }
    }

    private fun submit(image: RawCapturedImageRef, adjustment: PreUploadEditAdjustment) {
        val gatewaySnapshot = gateway
        clearPaper(keep = image)
        lastAdjustment = adjustment
        mutable.value = currentState.copy(phase = PRE_COMPRESSING, lastCapturedImageRef = image)
        activeTaskJob = runOperation {
            val report = preparer.prepareForUpload(image, currentState.uploadConstraints, adjustment)
            ensureActive()
            val id = "pe-" + UUID.randomUUID()
            val background = currentState.recovery.isAppInBackground
            mutable.value = currentState.copy(phase = UPLOADING,
                recovery = BackgroundRecoveryState(id, background, background, System.currentTimeMillis()))
            postingTaskId = id
            val result = gatewaySnapshot.submitErase(SubmitEraseRequest.fromPreparationReport(report, id)) {
                launch(dispatcher) {
                    if (currentState.phase == UPLOADING && currentState.recovery.pendingTaskId == id) {
                        mutable.value = currentState.copy(phase = ERASING)
                    }
                }
            }
            ensureActive()
            postingTaskId = null
            when (result) {
                is GatewayResult.Success -> when (result.data.status) {
                    TaskStatus.COMPLETED -> if (currentState.lastResponse == null) {
                        polling?.cancel()
                        recordCompleted(result.data)
                        loadResult(gatewaySnapshot, result.data)
                    }
                    TaskStatus.FAILED -> finishPostError(taskFailed())
                    else -> continueRecovery(gatewaySnapshot, id)
                }
                is GatewayResult.Failure -> {
                    if (result.httpStatusCode != null) {
                        finishPostError(result.error)
                    } else if (currentState.lastResponse == null) {
                        continueRecovery(gatewaySnapshot, id)
                    }
                }
            }
        }
    }

    private fun finishPostError(error: ApiErrorDto) {
        polling?.cancel()
        exportJob?.cancel()
        mutable.value = currentState.copy(recovery = clearedRecovery())
        showError(error)
    }

    private fun continueRecovery(gatewaySnapshot: EraseGatewayApi, id: String) {
        val s = currentState
        if (s.lastResponse != null || polling?.isActive == true) return
        if (s.recovery.isAppInBackground) {
            mutable.value = s.copy(phase = ERASING, recovery = s.recovery.copy(needsRecoveryPollOnResume = true))
        } else {
            pollTaskRecovery(gatewaySnapshot, id)
        }
    }

    private fun pollTaskRecovery(gatewaySnapshot: EraseGatewayApi, id: String, resubmitIfMissing: Boolean = false) {
        polling?.cancel()
        mutable.value = currentState.copy(phase = RECOVERING_TASK, error = null)
        polling = runOperation {
            val result = pollTaskResult(gatewaySnapshot, id)
            ensureActive()
            when (result) {
                is GatewayResult.Success -> {
                    recordCompleted(result.data)
                    loadResult(gatewaySnapshot, result.data)
                }
                is GatewayResult.Failure -> {
                    // The task may only become visible once the POST finishes.
                    if (postingTaskId == id) {
                        mutable.value = currentState.copy(phase = ERASING)
                    } else if (resubmitIfMissing && result.isTaskMissing()) {
                        currentState.lastCapturedImageRef?.let { submit(it, lastAdjustment) }
                    } else {
                        if (result.error.code == "FAILED") {
                            mutable.value = currentState.copy(recovery = clearedRecovery())
                        }
                        showError(result.error)
                    }
                }
            }
        }
    }

    private suspend fun pollTaskResult(gatewaySnapshot: EraseGatewayApi, id: String): GatewayResult<EraseResponseDto> {
        val pending = GatewayResult.Failure(ApiErrorDto("PENDING", "任务尚未完成，请稍后重试。", true))
        val timeout = GatewayResult.Failure(ApiErrorDto("TIMEOUT", "查询任务超时，请重试。", true))
        var latest = pending
        return withTimeoutOrNull(recoveryTimeoutMs) {
            for (wait in recoveryDelaysMs) {
                delay(wait)
                latest = timeout
                val result = withTimeoutOrNull(4_000L) { gatewaySnapshot.getTaskResult(id) } ?: timeout
                ensureActive()
                when (result) {
                    is GatewayResult.Success -> when (result.data.status) {
                        TaskStatus.COMPLETED -> return@withTimeoutOrNull result
                        TaskStatus.FAILED -> return@withTimeoutOrNull GatewayResult.Failure(taskFailed())
                        else -> latest = pending
                    }
                    is GatewayResult.Failure -> {
                        latest = result
                        if (!result.error.retryable && !result.isTaskMissing()) break
                    }
                }
            }
            latest
        } ?: latest
    }

    private fun GatewayResult.Failure.isTaskMissing() = httpStatusCode == 404 && error.code == "TASK_NOT_FOUND"

    private fun taskFailed() = ApiErrorDto("FAILED", "擦除失败，请重试。", true)

    private fun recordCompleted(response: EraseResponseDto) {
        mutable.value = currentState.copy(lastResponse = response, recovery = clearedRecovery())
    }

    private suspend fun loadResult(gatewaySnapshot: EraseGatewayApi, response: EraseResponseDto) {
        val f = response.fallback
        val space = f.coordinateSpace
        val doc = FallbackCanvasDocument(response.taskId, space, f.erasedImageUrl, f.restoreSourceImageUrl)
        val surface = SkiaCanvasSurfaceDescriptor(response.taskId, space.width, space.height, 1f)
        val base = gatewaySnapshot.downloadArtifact(f.erasedImageUrl).value()
        currentCoroutineContext().ensureActive()
        val source = gatewaySnapshot.downloadArtifact(f.restoreSourceImageUrl).value()
        currentCoroutineContext().ensureActive()
        composer.bindSurface(surface, doc, base, source)
        currentCoroutineContext().ensureActive()
        engine.loadDocument(doc, space.width.toFloat(), space.height.toFloat())
        mutable.value = currentState.copy(
            phase = FALLBACK_EDITING, canvasDocument = doc,
            viewport = engine.getViewportTransform(), error = null,
        )
    }

    private fun edit(intent: PortraitWorkspaceIntent) {
        var chrome = currentState.chrome
        fun compare(active: Boolean) {
            chrome = chrome.copy(isComparingOriginal = active)
            engine.setGestureMode(if (active) GestureArbitrationMode.HOLD_COMPARE else GestureArbitrationMode.IDLE)
        }
        when (intent) {
            is SelectBottomTab -> {
                compare(false)
                chrome = chrome.copy(activeBottomTab = intent.tab)
                when (intent.tab) {
                    PortraitBottomBarTab.MANUAL_ERASE -> engine.setActiveTool(BrushToolKind.MANUAL_ERASE)
                    PortraitBottomBarTab.RESTORE_ORIGINAL -> engine.setActiveTool(BrushToolKind.RESTORE_ORIGINAL)
                    else -> Unit
                }
            }
            is SelectBrushTool -> {
                compare(false)
                engine.setActiveTool(intent.tool)
                chrome = chrome.copy(activeBottomTab = PortraitBottomBarTab.valueOf(intent.tool.name))
            }
            is UpdateBrushSizePx -> engine.updateBrushConfig { it.copy(sizePx = intent.sizePx.coerceIn(1f, 240f)) }
            is SetComparisonMode -> {
                compare(false)
                chrome = chrome.copy(comparisonMode = intent.mode)
            }
            is SetComparingOriginal -> compare(intent.active)
            is FitCanvas -> engine.resetViewportToFitPortrait(intent.width, intent.height)
            is BeginStroke -> if (!chrome.isComparingOriginal) engine.beginStrokeAtScreenPoint(intent.point)
            is AppendStroke -> engine.appendScreenPoint(intent.point)
            is TransformCanvas -> engine.applyPinchZoomAndPan(intent.zoom, intent.dx, intent.dy, intent.anchor)
            EndStroke -> engine.endStroke()
            CancelGesture -> engine.setGestureMode(
                if (chrome.isComparingOriginal) GestureArbitrationMode.HOLD_COMPARE else GestureArbitrationMode.IDLE,
            )
            UndoStroke -> engine.undo()
            RedoStroke -> engine.redo()
            ResetAllManualStrokes -> engine.resetAllStrokes()
            is ExportCleanPaper -> return export(intent.target)
            else -> return
        }
        mutable.value = currentState.copy(
            chrome = chrome, brushConfig = engine.getBrushConfig(), gestureMode = engine.getGestureMode(),
            viewport = engine.getViewportTransform(), strokeHistory = engine.getHistoryState(), activeStroke = engine.getActiveStroke(),
        )
    }

    private fun export(target: ExportTarget) {
        val s = currentState
        mutable.value = s.copy(phase = EXPORTING, chrome = s.chrome.copy(lastExportTarget = target))
        exportJob = viewModelScope.launch(dispatcher) {
            val outcome = try {
                val asset = composer.exportFlattenedComposite(s.strokeHistory.appliedStrokes)
                checkNotNull(exportPort).export(asset, target)
            } catch (e: Exception) {
                ensureActive()
                ExportOutcome.Failed("导出失败，请重试。")
            }
            ensureActive()
            mutable.value = currentState.copy(phase = FALLBACK_EDITING)
            events.emit(PortraitWorkspaceEffect.ExportCompleted(outcome))
        }
    }

    override fun onCleared() {
        currentState.lastCapturedImageRef?.let(discardCapture)
        composer.releaseBitmaps()
        exportPort = null
    }
}
