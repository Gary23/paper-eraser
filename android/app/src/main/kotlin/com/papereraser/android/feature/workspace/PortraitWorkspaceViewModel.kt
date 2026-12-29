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
import com.papereraser.android.feature.mistakes.PendingMistakeDraft
import com.papereraser.android.feature.workspace.PortraitWorkspaceIntent.*
import com.papereraser.android.feature.workspace.PortraitWorkspacePhase.*
import java.util.UUID
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.*

class PortraitWorkspaceViewModel(
    gateway: EraseGatewayApi,
    private val preparer: PreUploadImagePreparer,
    val composer: FallbackLayerComposer,
    private val engine: ManualFallbackCanvasEngine,
    private val authStore: AuthSessionStore,
    var exportPort: PaperExportPort? = null,
    private val store: GatewaySettingsStore? = null,
    private val gatewayFactory: (GatewaySettings) -> EraseGatewayApi = { OkHttpEraseGatewayApi(it) },
    private val dispatcher: CoroutineDispatcher = Dispatchers.Main.immediate,
    private val recoveryDelaysMs: List<Long> = listOf(0L, 500L, 1_000L, 2_000L) + List(12) { 5_000L },
    private val recoveryTimeoutMs: Long = 60_000L,
    private val discardCapture: (RawCapturedImageRef) -> Unit = {},
    private val nowEpochSeconds: () -> Long = { System.currentTimeMillis() / 1_000 },
) : ViewModel(), PortraitWorkspaceStateHolder {
    companion object {
        fun factory(create: () -> PortraitWorkspaceViewModel) = viewModelFactory { initializer { create() } }

        private const val SESSION_EXPIRED = "登录已过期或已失效，请重新登录"
    }

    private val mutableGateway = MutableStateFlow(gateway)
    val activeGateway = mutableGateway.asStateFlow()
    private var gateway: EraseGatewayApi
        get() = mutableGateway.value
        set(value) { mutableGateway.value = value }

    private var settings = store?.load() ?: GatewaySettings()
    private val mutable = MutableStateFlow(PortraitWorkspaceUiState(gatewayBaseUrl = settings.gatewayBaseUrl))
    val state = mutable.asStateFlow()
    override val currentState get() = state.value
    private val events = MutableSharedFlow<PortraitWorkspaceEffect>(extraBufferCapacity = 4)
    val effects = events.asSharedFlow()
    private var activeTaskJob: Job? = null
    private var exportJob: Job? = null
    private var mistakeDraftJob: Job? = null
    private var postingTaskId: String? = null
    private var polling: Job? = null
    private var health: Job? = null
    private var authJob: Job? = null
    private var lastAdjustment = PreUploadEditAdjustment()
    private var session: PersistedAuthSession? = null

    init {
        val savedSession = authStore.load()
        session = savedSession?.takeUnless { it.isExpired(nowEpochSeconds()) }
        if (savedSession != null && session == null) {
            clearCredentials()
            mutable.value = currentState.copy(authErrorMessage = SESSION_EXPIRED)
        } else {
            this.gateway = gateway.withSessionBearer(session?.bearerToken)
            if (session != null || settings.headerValue != null) enterWorkspace(verifyUser = true)
        }
    }

    fun saveSettings(settings: GatewaySettings) {
        val endpointChanged = settings.endpoint.normalizedApiBaseUrl != this.settings.endpoint.normalizedApiBaseUrl
        authJob?.cancel()
        health?.cancel()
        if (endpointChanged) {
            authStore.clear()
            session = null
        }
        this.settings = settings
        store?.save(settings)
        gateway = gatewayFactory(settings).withSessionBearer(session?.bearerToken)
        val canEnter = session != null || settings.headerValue != null
        clearPaper(phase = if (canEnter) CAPTURE_GUIDE else LOGIN, user = session?.user)
        mutable.value = currentState.copy(uploadConstraints = ClientUploadConstraintsDto())
        if (canEnter) enterWorkspace(verifyUser = true)
    }

    private fun enterWorkspace(verifyUser: Boolean) {
        mutable.value = currentState.copy(
            phase = CAPTURE_GUIDE, currentUser = session?.user, isSubmittingAuth = false, authErrorMessage = null,
        )
        checkHealth()
        if (verifyUser) {
            val gatewaySnapshot = gateway
            authJob = viewModelScope.launch(dispatcher) {
                val result = gatewaySnapshot.fetchCurrentUser()
                ensureActive()
                when (result) {
                    is GatewayResult.Success -> {
                        session = session?.copy(user = result.data)?.also(authStore::save)
                        mutable.value = currentState.copy(currentUser = result.data)
                    }
                    is GatewayResult.Failure -> handleUnauthorized(result)
                }
            }
        }
    }

    private fun login(
        invalidCredentialsMessage: String,
        request: suspend EraseGatewayApi.() -> GatewayResult<AuthSessionDto>,
    ) {
        if (currentState.phase != LOGIN || currentState.isSubmittingAuth) return
        val gatewaySnapshot = gateway
        mutable.value = currentState.copy(isSubmittingAuth = true, authErrorMessage = null)
        authJob = viewModelScope.launch(dispatcher) {
            val result = gatewaySnapshot.request()
            ensureActive()
            when (result) {
                is GatewayResult.Success -> {
                    val dto = result.data
                    val newSession = PersistedAuthSession(dto.accessToken, dto.expiresAtEpochS, dto.user)
                    if (newSession.isExpired(nowEpochSeconds())) {
                        mutable.value = currentState.copy(isSubmittingAuth = false, authErrorMessage = SESSION_EXPIRED)
                    } else {
                        authStore.save(newSession)
                        session = newSession
                        gateway = gatewaySnapshot.withSessionBearer(newSession.bearerToken)
                        enterWorkspace(verifyUser = false)
                    }
                }
                is GatewayResult.Failure -> {
                    val message = when {
                        result.isUnauthorized() -> invalidCredentialsMessage
                        result.httpStatusCode == 429 || result.error.code == "RATE_LIMITED" -> "登录尝试过于频繁，请稍后重试"
                        else -> "暂时无法登录，请检查网络或服务器设置后重试"
                    }
                    mutable.value = currentState.copy(isSubmittingAuth = false, authErrorMessage = message)
                }
            }
        }
    }

    private fun logout() {
        if (currentState.phase == LOGIN) return
        val gatewaySnapshot = gateway
        returnToLogin()
        viewModelScope.launch(dispatcher) {
            withTimeoutOrNull(4_000L) { gatewaySnapshot.logout() }
        }
    }

    private fun clearCredentials() {
        if (settings.headerValue != null) {
            settings = settings.withoutOperatorCredential()
            store?.save(settings)
            gateway = gatewayFactory(settings)
        }
        gateway = gateway.withSessionBearer(null)
        authStore.clear()
        session = null
    }

    private fun returnToLogin(message: String? = null) {
        authJob?.cancel()
        health?.cancel()
        clearCredentials()
        clearPaper(phase = LOGIN, user = null, authError = message)
    }

    fun handleExternalUnauthorized() {
        if (currentState.phase != LOGIN) returnToLogin(SESSION_EXPIRED)
    }

    private fun GatewayResult.Failure.isUnauthorized() = httpStatusCode == 401 || error.code == "UNAUTHORIZED"

    private fun handleUnauthorized(failure: GatewayResult.Failure): Boolean {
        if (!failure.isUnauthorized()) return false
        handleExternalUnauthorized()
        return true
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
                is GatewayResult.Failure -> {
                    if (handleUnauthorized(result)) return@launch
                    currentState.copy(gatewayStatus = "网关不可用，请检查设置")
                }
            }
        }
    }

    override fun dispatch(intent: PortraitWorkspaceIntent) {
        val s = currentState
        if (s.phase == LOGIN) {
            when (intent) {
                is LoginWithPassword -> login("用户名或密码错误") {
                    loginWithPassword(LoginRequestDto(intent.username.trim(), intent.password))
                }
                is LoginWithInviteCode -> login("邀请码无效或已失效") {
                    loginWithInviteCode(InviteLoginRequestDto(intent.inviteCode.trim(), intent.deviceLabel))
                }
                ClearAuthError -> mutable.value = s.copy(authErrorMessage = null)
                is UpdateSafeAreaInsets -> mutable.value = s.copy(chrome = s.chrome.copy(safeAreaInsets = intent.insets))
                is BeginCropReview -> discardCapture(intent.imageRef)
                is SubmitCapturedImage -> discardCapture(intent.imageRef)
                else -> Unit
            }
            return
        }
        val review = s.pendingCropReview
        when (intent) {
            Logout -> logout()
            is UpdateSafeAreaInsets -> mutable.value = s.copy(chrome = s.chrome.copy(safeAreaInsets = intent.insets))
            is UpdateCaptureGuide -> mutable.value = s.copy(captureGuide = intent.frame)
            is ToggleFlashMode -> mutable.value = s.copy(flashMode = intent.flashMode)
            is BeginCropReview -> {
                clearPaper(keep = intent.imageRef)
                mutable.value = currentState.copy(phase = CROP_ROTATE_REVIEW,
                    pendingCropReview = PendingCropReviewState(intent.imageRef), lastCapturedImageRef = intent.imageRef)
            }
            RotateCropClockwise90 -> if (review != null && !s.isPreparingMistakeDraft) {
                val r = review.cropRect
                mutable.value = s.copy(pendingCropReview = review.copy(
                    rotationDegrees = (review.rotationDegrees + 90) % 360,
                    cropRect = NormalizedCropRectDto(1f - r.bottom, r.left, 1f - r.top, r.right),
                ))
            }
            is UpdateCropRect -> if (review != null && !s.isPreparingMistakeDraft) {
                mutable.value = s.copy(pendingCropReview = review.copy(cropRect = clampNormalizedCropRect(intent.cropRect)))
            }
            ResetCropAndRotation -> if (review != null && !s.isPreparingMistakeDraft) {
                mutable.value = s.copy(pendingCropReview = PendingCropReviewState(review.imageRef))
            }
            ConfirmCropAndErase -> if (review != null && !s.isPreparingMistakeDraft) {
                submit(review.imageRef, PreUploadEditAdjustment(review.rotationDegrees, review.cropRect))
            }
            PrepareDirectMistakeDraft -> if (review != null && s.currentUser != null) {
                prepareMistakeDraft {
                    val payload = preparer.prepareForUpload(
                        review.imageRef, s.uploadConstraints, PreUploadEditAdjustment(review.rotationDegrees, review.cropRect),
                    ).payload
                    PendingMistakeDraft(payload.bytes, payload.format, payload.filename, payload.widthPx, payload.heightPx)
                }
            }
            PrepareEditedMistakeDraft -> if (s.phase == FALLBACK_EDITING && s.currentUser != null) {
                prepareMistakeDraft {
                    val options = ExportCompositeOptions()
                    val asset = composer.exportFlattenedComposite(s.strokeHistory.appliedStrokes, options)
                    PendingMistakeDraft(asset.bytes, options.format, asset.suggestedFilename, asset.width, asset.height)
                }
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

    private fun clearPaper(
        keep: RawCapturedImageRef? = null,
        phase: PortraitWorkspacePhase = CAPTURE_GUIDE,
        user: AuthUserDto? = currentState.currentUser,
        authError: String? = null,
    ) {
        activeTaskJob?.cancel()
        mistakeDraftJob?.cancel()
        exportJob?.cancel()
        polling?.cancel()
        postingTaskId = null
        currentState.lastCapturedImageRef?.takeUnless { it.sourceUri == keep?.sourceUri }?.let(discardCapture)
        composer.releaseBitmaps()
        engine.setGestureMode(GestureArbitrationMode.IDLE)
        engine.resetAllStrokes()
        lastAdjustment = PreUploadEditAdjustment()
        val s = currentState
        mutable.value = PortraitWorkspaceUiState(
            phase = phase, currentUser = user, authErrorMessage = authError, gatewayBaseUrl = settings.gatewayBaseUrl,
            uploadConstraints = s.uploadConstraints, gatewayStatus = s.gatewayStatus, flashMode = s.flashMode,
            chrome = PortraitChromeState(safeAreaInsets = s.chrome.safeAreaInsets),
            recovery = BackgroundRecoveryState(isAppInBackground = s.recovery.isAppInBackground),
        )
    }

    private class GatewayFailure(val result: GatewayResult.Failure) : Exception()
    private fun <T> GatewayResult<T>.value(): T = when (this) {
        is GatewayResult.Success -> data
        is GatewayResult.Failure -> throw GatewayFailure(this)
    }

    private fun showError(error: ApiErrorDto) {
        mutable.value = currentState.copy(phase = ERROR, error = error)
    }

    private fun clearedRecovery() = BackgroundRecoveryState(isAppInBackground = currentState.recovery.isAppInBackground)

    private fun runOperation(block: suspend CoroutineScope.() -> Unit): Job = viewModelScope.launch(dispatcher) {
        try {
            block()
        } catch (e: GatewayFailure) {
            ensureActive()
            if (!handleUnauthorized(e.result)) showError(e.result.error)
        } catch (e: Exception) {
            ensureActive()
            showError(ApiErrorDto("IMAGE_ERROR", "无法处理图片，请重新选图或重试。", true))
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
                    if (handleUnauthorized(result)) return@runOperation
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
                    if (handleUnauthorized(result)) return@runOperation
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
                        if (result.isUnauthorized()) return@withTimeoutOrNull result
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
            is ExportCleanPaper -> {
                if (!currentState.isPreparingMistakeDraft) export(intent.target)
                return
            }
            else -> return
        }
        mutable.value = currentState.copy(
            chrome = chrome, brushConfig = engine.getBrushConfig(), gestureMode = engine.getGestureMode(),
            viewport = engine.getViewportTransform(), strokeHistory = engine.getHistoryState(), activeStroke = engine.getActiveStroke(),
        )
    }

    private fun prepareMistakeDraft(prepare: suspend () -> PendingMistakeDraft) {
        if (currentState.isPreparingMistakeDraft) return
        mutable.value = currentState.copy(isPreparingMistakeDraft = true)
        mistakeDraftJob = viewModelScope.launch(dispatcher) {
            val effect = try {
                PortraitWorkspaceEffect.MistakeDraftReady(prepare())
            } catch (e: Exception) {
                ensureActive()
                PortraitWorkspaceEffect.ShowTransientBanner("无法准备错题图片，请重试")
            }
            ensureActive()
            mutable.value = currentState.copy(isPreparingMistakeDraft = false)
            events.emit(effect)
        }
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
