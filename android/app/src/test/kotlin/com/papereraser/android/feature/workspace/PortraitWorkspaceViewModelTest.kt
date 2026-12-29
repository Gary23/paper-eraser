package com.papereraser.android.feature.workspace

import com.papereraser.android.core.config.*
import com.papereraser.android.core.imaging.*
import com.papereraser.android.core.model.*
import com.papereraser.android.core.network.*
import com.papereraser.android.feature.editor.*
import com.papereraser.android.feature.workspace.PortraitWorkspaceIntent.*
import com.papereraser.android.feature.workspace.PortraitWorkspacePhase.*
import java.util.UUID
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.test.*
import org.junit.Assert.*
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class PortraitWorkspaceViewModelTest {
    private val image = RawCapturedImageRef("content://local/paper", ImageFormat.HEIC, "page.heic")

    private class Fixture(
        scope: TestScope,
        initialSession: PersistedAuthSession? = testSession(),
        initialSettings: GatewaySettings = GatewaySettings(),
    ) : EraseGatewayApi, PreUploadImagePreparer, FallbackLayerComposer,
        PaperExportPort, GatewaySettingsStore {
        val calls = mutableListOf<String>()
        val authCalls = mutableListOf<String>()
        val discarded = mutableListOf<RawCapturedImageRef>()
        var healthChecks = 0
        var bitmapReleases = 0
        val requests = mutableListOf<SubmitEraseRequest>()
        var adjustment: PreUploadEditAdjustment? = null
        var uploaded: CompletableDeferred<Unit>? = null
        var fail = false
        var pending = 0
        var stalled = false
        var missing = false
        var postFailure: GatewayResult.Failure? = null
        var taskFailure: GatewayResult.Failure? = null
        var downloadFailure: GatewayResult.Failure? = null
        var downloadGate: CompletableDeferred<Unit>? = null
        var postCancelled = false
        var recoveryCancelled = false
        var nextGateway: EraseGatewayApi = this
        var exported: List<BrushStroke>? = null
        var saved = initialSettings
        var reloaded = false
        var persisted = initialSession
        var activeBearer: String? = null
        var meFailure: GatewayResult.Failure? = null
        var logoutFailure: GatewayResult.Failure? = null
        var loginFailure: GatewayResult.Failure? = null
        var loginGate: CompletableDeferred<Unit>? = null
        val issued = testSession()
        var submittedLogin: LoginRequestDto? = null
        var submittedInvite: InviteLoginRequestDto? = null
        val sessionStore = object : AuthSessionStore {
            override fun load() = persisted
            override fun save(session: PersistedAuthSession) { persisted = session }
            override fun clear() { persisted = null }
        }
        val vm = PortraitWorkspaceViewModel(this, this, this, DefaultManualFallbackCanvasEngine(), sessionStore, this, this,
            gatewayFactory = { reloaded = true; nextGateway }, dispatcher = StandardTestDispatcher(scope.testScheduler),
            recoveryDelaysMs = listOf(0L, 10L, 20L, 30L, 40L),
            discardCapture = { discarded += it }, nowEpochSeconds = { NOW })
        val state get() = vm.currentState
        override fun load() = saved
        override fun save(settings: GatewaySettings) { saved = settings }
        override fun withSessionBearer(bearerToken: String?): EraseGatewayApi {
            activeBearer = bearerToken
            return this
        }
        override suspend fun loginWithPassword(request: LoginRequestDto): GatewayResult<AuthSessionDto> {
            authCalls += "login"
            submittedLogin = request
            return loginResult()
        }
        override suspend fun loginWithInviteCode(request: InviteLoginRequestDto): GatewayResult<AuthSessionDto> {
            authCalls += "invite"
            submittedInvite = request
            return loginResult()
        }
        private suspend fun loginResult(): GatewayResult<AuthSessionDto> {
            loginGate?.await()
            return loginFailure ?: GatewayResult.Success(AuthSessionDto(issued.bearerToken, "bearer", issued.expiresAtEpochS, issued.user))
        }
        override suspend fun fetchCurrentUser(): GatewayResult<AuthUserDto> {
            authCalls += "me"
            return meFailure ?: GatewayResult.Success(persisted?.user ?: issued.user)
        }
        override suspend fun logout(): GatewayResult<Unit> {
            authCalls += "logout"
            return logoutFailure ?: GatewayResult.Success(Unit)
        }
        override suspend fun checkHealth(): GatewayResult<HealthStatusDto> {
            healthChecks++
            return GatewayResult.Success(HealthStatusDto("ok", listOf(EraseMode.RAW_ERASE), "fake", "/",
                ClientUploadConstraintsDto(recommendedMaxLongEdgePx = 1024)))
        }
        override suspend fun prepareForUpload(
            input: RawCapturedImageRef, constraints: ClientUploadConstraintsDto, adjustment: PreUploadEditAdjustment,
        ): PreUploadPreparationReport {
            calls += "prepare"
            this.adjustment = adjustment
            val plan = computePreUploadTransformPlan(800, 1200, 0, adjustment, constraints)
            return PreUploadPreparationReport(PreparedUploadPayload(byteArrayOf(1), ImageFormat.JPEG, "p.jpg",
                plan.outputWidth, plan.outputHeight), 0, true, null, 1, plan.recommendedPreprocessOptions)
        }
        private fun response(id: String, status: TaskStatus = TaskStatus.COMPLETED) = GatewayResult.Success(
            EraseResponseDto(id, EraseMode.RAW_ERASE, status, "raw", "pre", "out",
                ManualFallbackDto("out", "clean", "pre", "source", CoordinateSpaceDto(800, 1200)),
                "fake", "trace", EraseTimingsDto(1, 2, 3)))
        override suspend fun submitErase(request: SubmitEraseRequest): GatewayResult<EraseResponseDto> {
            calls += "submit"
            requests += request
            assertEquals(UPLOADING, state.phase)
            try {
                uploaded?.await()
            } catch (e: CancellationException) {
                postCancelled = true
                throw e
            }
            postFailure?.let { return it }
            if (fail) return GatewayResult.Failure(ApiErrorDto("NETWORK_ERROR", "offline", true))
            return response(checkNotNull(request.clientTaskId))
        }
        override suspend fun getTaskResult(taskId: String): GatewayResult<EraseResponseDto> {
            calls += "recover"
            assertEquals(requests.last().clientTaskId, taskId)
            taskFailure?.let { return it }
            if (stalled) {
                try {
                    awaitCancellation()
                } finally {
                    recoveryCancelled = true
                }
            }
            if (missing) return GatewayResult.Failure(ApiErrorDto("TASK_NOT_FOUND", "missing", false), 404)
            return when (pending--) {
                2 -> GatewayResult.Failure(ApiErrorDto("TASK_NOT_FOUND", "waiting", false), 404)
                1 -> response(taskId, TaskStatus.ERASING)
                else -> response(taskId)
            }
        }
        override suspend fun downloadArtifact(artifactUrl: String): GatewayResult<ByteArray> {
            calls += artifactUrl
            assertNotNull(state.lastResponse)
            downloadGate?.await()
            downloadFailure?.let { return it }
            return GatewayResult.Success(artifactUrl.toByteArray())
        }
        override suspend fun bindSurface(
            surface: SkiaCanvasSurfaceDescriptor, document: FallbackCanvasDocument,
            erasedImageBytes: ByteArray, restoreSourceImageBytes: ByteArray,
        ) {
            assertEquals("clean", erasedImageBytes.decodeToString())
            assertEquals("source", restoreSourceImageBytes.decodeToString())
            calls += "bind"
        }
        override fun renderFrame(strokes: List<BrushStroke>, viewport: ViewportTransform,
            comparisonMode: ComparisonMode, showingOriginal: Boolean) = Unit
        override fun releaseBitmaps() { bitmapReleases++ }
        override suspend fun exportFlattenedComposite(
            strokes: List<BrushStroke>, options: ExportCompositeOptions,
        ): ExportedPaperAsset {
            exported = strokes
            return ExportedPaperAsset(byteArrayOf(1), "image/jpeg", 800, 1200, "p.jpg")
        }
        override suspend fun export(asset: ExportedPaperAsset, target: ExportTarget): ExportOutcome {
            assertEquals(ExportTarget.MEDIA_STORE_GALLERY, target)
            return ExportOutcome.SavedToGallery("content://local/out")
        }
    }

    @Test fun coldStartWithoutSessionOrWithExpiredSessionRequiresLogin() = runTest {
        val missing = Fixture(this, initialSession = null)
        val expired = Fixture(this, initialSession = testSession().copy(expiresAtEpochS = NOW))
        missing.vm.dispatch(SubmitCapturedImage(image))
        missing.vm.dispatch(ReturnToCapture)
        advanceUntilIdle()
        assertEquals(LOGIN, missing.state.phase)
        assertEquals(listOf(image), missing.discarded)
        assertTrue(missing.calls.isEmpty())
        assertEquals(0, missing.healthChecks)
        assertEquals(LOGIN, expired.state.phase)
        assertEquals(EXPIRED_MESSAGE, expired.state.authErrorMessage)
        assertNull(expired.persisted)
    }

    @Test fun expiredSessionClearsSavedOperatorCredentialBeforeColdStart() = runTest {
        val expired = Fixture(
            this,
            initialSession = testSession().copy(expiresAtEpochS = NOW),
            initialSettings = GatewaySettings(headerValue = UUID.randomUUID().toString()),
        )
        advanceUntilIdle()
        assertExpired(expired)
        assertNull(expired.saved.headerValue)
        assertTrue(expired.authCalls.isEmpty())
        val restart = Fixture(this, initialSession = expired.persisted, initialSettings = expired.saved)
        assertEquals(LOGIN, restart.state.phase)
    }

    @Test fun coldStartKeepsValidSessionWhenUserVerificationIsTemporarilyUnavailable() = runTest {
        val session = testSession()
        for (failure in listOf(
            GatewayResult.Failure(ApiErrorDto("NETWORK_ERROR", "offline", true)),
            GatewayResult.Failure(ApiErrorDto("SERVICE_UNAVAILABLE", "unavailable", true), 503),
        )) {
            val f = Fixture(this, initialSession = session)
            f.meFailure = failure
            advanceUntilIdle()
            assertEquals(listOf("me"), f.authCalls)
            assertEquals(CAPTURE_GUIDE, f.state.phase)
            assertEquals(session, f.persisted)
            assertEquals(session.bearerToken, f.activeBearer)
            assertEquals(session.user, f.state.currentUser)
        }
    }

    @Test fun unauthorizedSessionClearsSavedOperatorCredentialBeforeRestart() = runTest {
        val f = Fixture(this, initialSettings = GatewaySettings(headerValue = UUID.randomUUID().toString()))
        f.meFailure = unauthorized()
        advanceUntilIdle()
        assertExpired(f)
        assertNull(f.saved.headerValue)
        val restart = Fixture(this, initialSession = f.persisted, initialSettings = f.saved)
        assertEquals(LOGIN, restart.state.phase)
    }

    @Test fun coldStartRestoresSessionAndVerifiesUser() = runTest {
        val session = testSession()
        val f = Fixture(this, initialSession = session)
        assertEquals(CAPTURE_GUIDE, f.state.phase)
        assertEquals(session.user, f.state.currentUser)
        assertEquals(session.bearerToken, f.activeBearer)
        advanceUntilIdle()
        assertEquals(listOf("me"), f.authCalls)
        assertEquals(1, f.healthChecks)
    }

    @Test fun passwordAndInviteLoginsPersistSessionAndEnterWorkspace() = runTest {
        val input = UUID.randomUUID().toString()
        val password = Fixture(this, initialSession = null)
        val invite = Fixture(this, initialSession = null)
        password.vm.dispatch(LoginWithPassword(" admin ", input))
        invite.vm.dispatch(LoginWithInviteCode(" $input ", "Tablet"))
        assertTrue(password.state.isSubmittingAuth)
        assertTrue(invite.state.isSubmittingAuth)
        password.vm.dispatch(LoginWithPassword("ignored", input))
        advanceUntilIdle()
        assertEquals(LoginRequestDto("admin", input), password.submittedLogin)
        assertEquals(InviteLoginRequestDto(input, "Tablet"), invite.submittedInvite)
        assertEquals(listOf("login"), password.authCalls)
        for (f in listOf(password, invite)) {
            assertEquals(CAPTURE_GUIDE, f.state.phase)
            assertEquals(f.issued, f.persisted)
            assertEquals(f.issued.bearerToken, f.activeBearer)
            assertEquals(f.issued.user, f.state.currentUser)
            assertEquals(1, f.healthChecks)
            assertFalse(f.state.isSubmittingAuth)
        }
    }

    @Test fun loginFailuresKeepUserOnLoginAndShowLocalizedMessages() = runTest {
        val f = Fixture(this, initialSession = null)
        val input = UUID.randomUUID().toString()
        f.loginFailure = unauthorized()
        f.vm.dispatch(LoginWithPassword("admin", input))
        advanceUntilIdle()
        assertEquals("用户名或密码错误", f.state.authErrorMessage)
        f.vm.dispatch(ClearAuthError)
        assertNull(f.state.authErrorMessage)
        f.vm.dispatch(LoginWithInviteCode(input))
        advanceUntilIdle()
        assertEquals("邀请码无效或已失效", f.state.authErrorMessage)
        f.loginFailure = GatewayResult.Failure(ApiErrorDto("RATE_LIMITED", "slow down", true), 429)
        f.vm.dispatch(LoginWithInviteCode(input))
        advanceUntilIdle()
        assertEquals("登录尝试过于频繁，请稍后重试", f.state.authErrorMessage)
        assertEquals(LOGIN, f.state.phase)
        assertFalse(f.state.isSubmittingAuth)
        assertNull(f.persisted)
    }

    @Test fun unauthorizedMeCancelsInProgressUploadAndClearsSession() = runTest {
        val f = Fixture(this)
        f.meFailure = unauthorized()
        f.vm.dispatch(SubmitCapturedImage(image))
        advanceUntilIdle()
        assertExpired(f)
        assertEquals(listOf(image), f.discarded)
        assertTrue(f.calls.isEmpty())
    }

    @Test fun unauthorizedEraseAndArtifactResponsesClearSessionAndPaper() = runTest {
        val erase = Fixture(this)
        val download = Fixture(this)
        erase.postFailure = GatewayResult.Failure(ApiErrorDto("HTTP_401", "proxy", false), 401)
        download.downloadFailure = unauthorized()
        erase.vm.dispatch(SubmitCapturedImage(image))
        download.vm.dispatch(SubmitCapturedImage(image))
        advanceUntilIdle()
        for (f in listOf(erase, download)) {
            assertExpired(f)
            assertEquals(listOf(image), f.discarded)
            assertEquals(2, f.bitmapReleases)
            assertFalse("bind" in f.calls)
        }
        assertEquals(listOf("prepare", "submit", "clean"), download.calls)
    }

    @Test fun unauthorizedTaskCancelsActiveUploadAndStopsPolling() = runTest {
        val f = Fixture(this)
        f.uploaded = CompletableDeferred()
        f.taskFailure = GatewayResult.Failure(ApiErrorDto("UNAUTHORIZED", "expired", true))
        f.vm.dispatch(SubmitCapturedImage(image))
        runCurrent()
        f.vm.dispatch(OnAppBackgrounded)
        f.vm.dispatch(OnAppResumed)
        advanceUntilIdle()
        assertExpired(f)
        assertTrue(f.postCancelled)
        assertEquals(1, f.calls.count { it == "recover" })
    }

    @Test fun logoutClearsSessionImmediatelyEvenWhenGatewayLogoutFails() = runTest {
        val f = Fixture(this)
        f.logoutFailure = GatewayResult.Failure(ApiErrorDto("NETWORK_ERROR", "offline", true))
        f.vm.dispatch(SubmitCapturedImage(image))
        advanceUntilIdle()
        assertEquals(FALLBACK_EDITING, f.state.phase)
        f.vm.dispatch(Logout)
        assertEquals(LOGIN, f.state.phase)
        assertNull(f.persisted)
        assertNull(f.activeBearer)
        assertNull(f.state.canvasDocument)
        assertNull(f.state.currentUser)
        assertEquals(listOf(image), f.discarded)
        advanceUntilIdle()
        assertEquals(listOf("me", "logout"), f.authCalls)
    }

    @Test fun developerCredentialAllowsStartupAndIsClearedOnLogout() = runTest {
        val settings = GatewaySettings(headerValue = UUID.randomUUID().toString())
        val f = Fixture(this, initialSession = null, initialSettings = settings)
        assertEquals(CAPTURE_GUIDE, f.state.phase)
        advanceUntilIdle()
        assertEquals(listOf("me"), f.authCalls)
        assertEquals(f.issued.user, f.state.currentUser)
        assertNull(f.activeBearer)
        f.vm.dispatch(Logout)
        advanceUntilIdle()
        assertEquals(LOGIN, f.state.phase)
        assertNull(f.saved.headerValue)
    }

    @Test fun switchingServerCancelsLoginAndKeepsLateResultOutOfSessionStore() = runTest {
        val f = Fixture(this, initialSession = null)
        f.loginGate = CompletableDeferred()
        f.vm.dispatch(LoginWithInviteCode(UUID.randomUUID().toString()))
        runCurrent()
        f.vm.saveSettings(GatewaySettings("HTTPS://example.org:443/new/"))
        f.loginGate!!.complete(Unit)
        advanceUntilIdle()
        assertEquals(LOGIN, f.state.phase)
        assertEquals("https://example.org/new", f.state.gatewayBaseUrl)
        assertFalse(f.state.isSubmittingAuth)
        assertNull(f.state.authErrorMessage)
        assertNull(f.persisted)
        assertNull(f.activeBearer)
    }

    @Test fun directSubmitSkipsReviewAndBindsBothLayersInOrder() = runTest {
        val f = Fixture(this)
        f.vm.dispatch(SubmitCapturedImage(image))
        assertEquals(PRE_COMPRESSING, f.state.phase)
        advanceUntilIdle()
        assertEquals(listOf("prepare", "submit", "clean", "source", "bind"), f.calls)
        assertEquals(PreprocessOptionsDto(), f.requests.single().preprocessOptions)
        assertTrue(f.requests.single().clientTaskId!!.matches(Regex("pe-[a-f0-9-]{36}")))
        assertEquals(FALLBACK_EDITING, f.state.phase)
        assertEquals(image, f.state.lastCapturedImageRef)
        assertNull(f.state.pendingCropReview)
        assertNull(f.state.recovery.pendingTaskId)
    }

    @Test fun reviewDefersUploadAndAppliesPostRotationCropOnce() = runTest {
        val f = Fixture(this)
        f.vm.dispatch(BeginCropReview(image))
        assertEquals(CROP_ROTATE_REVIEW, f.state.phase)
        f.vm.dispatch(RotateCropClockwise90)
        f.vm.dispatch(ResetCropAndRotation)
        assertEquals(PendingCropReviewState(image), f.state.pendingCropReview)
        f.vm.dispatch(RotateCropClockwise90)
        val rect = NormalizedCropRectDto(.25f, .1f, .75f, .9f)
        f.vm.dispatch(UpdateCropRect(rect))
        assertTrue(f.calls.isEmpty())
        f.vm.dispatch(ConfirmCropAndErase)
        advanceUntilIdle()
        assertEquals(PreUploadEditAdjustment(90, rect), f.adjustment)
        assertEquals(PreprocessOptionsDto(false, false), f.requests.single().preprocessOptions)
        assertEquals(600, f.requests.single().payload.widthPx)
        assertEquals(FALLBACK_EDITING, f.state.phase)
    }

    @Test fun resumeRetriesMissingThenPendingTaskWithoutResubmitting() = runTest {
        val f = Fixture(this)
        f.uploaded = CompletableDeferred()
        f.pending = 2
        f.vm.dispatch(SubmitCapturedImage(image))
        runCurrent()
        assertEquals(ERASING, f.state.phase)
        f.vm.dispatch(OnAppBackgrounded)
        assertTrue(f.state.recovery.needsRecoveryPollOnResume)
        f.vm.dispatch(OnAppResumed)
        assertEquals(RECOVERING_TASK, f.state.phase)
        advanceUntilIdle()
        assertEquals(3, f.calls.count { it == "recover" })
        assertEquals(1, f.requests.size)
        assertEquals(FALLBACK_EDITING, f.state.phase)
        assertEquals(BackgroundRecoveryState(), f.state.recovery)
    }

    @Test fun successfulUploadWinsAgainstPendingRecovery() = runTest {
        val f = Fixture(this)
        f.uploaded = CompletableDeferred()
        f.pending = 2
        f.vm.dispatch(SubmitCapturedImage(image))
        runCurrent()
        f.vm.dispatch(OnAppBackgrounded)
        f.vm.dispatch(OnAppResumed)
        runCurrent()
        f.uploaded!!.complete(Unit)
        advanceUntilIdle()
        assertEquals(1, f.calls.count { it == "recover" })
        assertEquals(1, f.calls.count { it == "bind" })
        assertEquals(FALLBACK_EDITING, f.state.phase)
    }

    @Test fun backgroundDisconnectAndStalledRecoveryEventuallyOfferRetry() = runTest {
        val f = Fixture(this)
        f.uploaded = CompletableDeferred()
        f.fail = true
        f.stalled = true
        f.vm.dispatch(SubmitCapturedImage(image))
        runCurrent()
        f.vm.dispatch(OnAppBackgrounded)
        f.uploaded!!.complete(Unit)
        runCurrent()
        f.vm.dispatch(OnAppResumed)
        advanceUntilIdle()
        assertEquals(ERROR, f.state.phase)
        assertEquals("TIMEOUT", f.state.error?.code)
        assertEquals(f.requests.single().clientTaskId, f.state.recovery.pendingTaskId)
        f.vm.dispatch(OnAppBackgrounded)
        f.vm.dispatch(OnAppResumed)
        advanceUntilIdle()
        assertEquals(5, f.calls.count { it == "recover" })
    }

    @Test fun leavingDuringRecoveryCancelsBothRequests() = runTest {
        val f = Fixture(this)
        f.uploaded = CompletableDeferred()
        f.pending = 2
        f.vm.dispatch(SubmitCapturedImage(image))
        runCurrent()
        f.vm.dispatch(OnAppBackgrounded)
        f.vm.dispatch(OnAppResumed)
        runCurrent()
        f.vm.dispatch(ReturnToCapture)
        f.uploaded!!.complete(Unit)
        advanceUntilIdle()
        assertEquals(CAPTURE_GUIDE, f.state.phase)
        assertEquals(BackgroundRecoveryState(), f.state.recovery)
        assertFalse("bind" in f.calls)
    }

    @Test fun editCompareAndExportOnlyCommittedStrokes() = runTest {
        val f = Fixture(this)
        val send = f.vm::dispatch
        send(SubmitCapturedImage(image))
        advanceUntilIdle()
        send(SelectBrushTool(BrushToolKind.RESTORE_ORIGINAL))
        send(UpdateBrushSizePx(34f))
        send(BeginStroke(ScreenPoint(10f, 10f)))
        send(AppendStroke(ScreenPoint(15f, 15f)))
        send(EndStroke)
        send(UndoStroke)
        assertTrue(f.state.strokeHistory.canRedo)
        send(RedoStroke)
        val stroke = f.state.strokeHistory.appliedStrokes.single()
        assertEquals(BrushToolKind.RESTORE_ORIGINAL, stroke.tool)
        assertEquals(34f, stroke.config.sizePx)
        send(SelectBottomTab(PortraitBottomBarTab.COMPARE))
        send(SetComparingOriginal(true))
        assertTrue(f.state.chrome.isComparingOriginal)
        assertEquals(GestureArbitrationMode.HOLD_COMPARE, f.state.gestureMode)
        send(SetComparingOriginal(false))
        assertEquals(GestureArbitrationMode.IDLE, f.state.gestureMode)
        val event = async(start = CoroutineStart.UNDISPATCHED) { f.vm.effects.first() }
        send(ExportCleanPaper(ExportTarget.MEDIA_STORE_GALLERY))
        assertEquals(EXPORTING, f.state.phase)
        advanceUntilIdle()
        assertEquals(listOf(stroke), f.exported)
        assertEquals(PortraitWorkspaceEffect.ExportCompleted(ExportOutcome.SavedToGallery("content://local/out")), event.await())
        assertEquals(FALLBACK_EDITING, f.state.phase)
        send(ResetAllManualStrokes)
        assertFalse(f.state.strokeHistory.canUndo)
        send(ReturnToCapture)
        assertNull(f.state.canvasDocument)
    }

    @Test fun directMistakeDraftUsesRotatedCropAndSkipsErase() = runTest {
        val f = Fixture(this)
        advanceUntilIdle()
        f.vm.dispatch(BeginCropReview(image))
        f.vm.dispatch(RotateCropClockwise90)
        val rect = NormalizedCropRectDto(.1f, .2f, .6f, .7f)
        f.vm.dispatch(UpdateCropRect(rect))
        val ready = async(start = CoroutineStart.UNDISPATCHED) { f.vm.effects.first() }
        f.vm.dispatch(PrepareDirectMistakeDraft)
        f.vm.dispatch(PrepareDirectMistakeDraft)
        assertTrue(f.state.isPreparingMistakeDraft)
        advanceUntilIdle()
        val draft = (ready.await() as PortraitWorkspaceEffect.MistakeDraftReady).draft
        assertEquals(PreUploadEditAdjustment(90, rect), f.adjustment)
        assertEquals(listOf("prepare"), f.calls)
        assertTrue(f.requests.isEmpty())
        assertArrayEquals(byteArrayOf(1), draft.imageBytes)
        assertEquals(ImageFormat.JPEG, draft.imageFormat)
        assertEquals(600, draft.widthPx)
        assertEquals(400, draft.heightPx)
        assertEquals(CROP_ROTATE_REVIEW, f.state.phase)
        assertFalse(f.state.isPreparingMistakeDraft)
    }

    @Test fun editedMistakeDraftFlattensCommittedStrokes() = runTest {
        val f = Fixture(this)
        f.vm.dispatch(SubmitCapturedImage(image))
        advanceUntilIdle()
        f.vm.dispatch(SelectBrushTool(BrushToolKind.RESTORE_ORIGINAL))
        f.vm.dispatch(BeginStroke(ScreenPoint(10f, 10f)))
        f.vm.dispatch(EndStroke)
        val stroke = f.state.strokeHistory.appliedStrokes.single()
        f.vm.dispatch(BeginStroke(ScreenPoint(30f, 30f)))
        val ready = async(start = CoroutineStart.UNDISPATCHED) { f.vm.effects.first() }
        f.vm.dispatch(PrepareEditedMistakeDraft)
        advanceUntilIdle()
        val draft = (ready.await() as PortraitWorkspaceEffect.MistakeDraftReady).draft
        assertEquals(800, draft.widthPx)
        assertEquals(1200, draft.heightPx)
        assertEquals("p.jpg", draft.filename)
        assertEquals(listOf(stroke), f.exported)
        assertEquals(FALLBACK_EDITING, f.state.phase)
        assertEquals(1, f.requests.size)
    }

    @Test fun externalUnauthorizedCancelsDraftAndClearsSession() = runTest {
        val f = Fixture(this)
        advanceUntilIdle()
        val next = object : EraseGatewayApi by f {
            override fun withSessionBearer(bearerToken: String?): EraseGatewayApi {
                f.withSessionBearer(bearerToken)
                return if (bearerToken == null) f else this
            }
        }
        f.nextGateway = next
        f.vm.saveSettings(GatewaySettings())
        advanceUntilIdle()
        assertSame(next, f.vm.activeGateway.value)
        f.vm.dispatch(BeginCropReview(image))
        f.vm.dispatch(PrepareDirectMistakeDraft)
        f.vm.handleExternalUnauthorized()
        advanceUntilIdle()
        assertExpired(f)
        assertSame(f, f.vm.activeGateway.value)
        assertFalse(f.state.isPreparingMistakeDraft)
        assertTrue(f.calls.isEmpty())
    }

    @Test fun retryUsesFreshIdAndRetainsManualAdjustment() = runTest {
        val f = Fixture(this)
        f.fail = true
        f.missing = true
        f.vm.dispatch(BeginCropReview(image))
        f.vm.dispatch(RotateCropClockwise90)
        f.vm.dispatch(ConfirmCropAndErase)
        advanceUntilIdle()
        assertEquals(ERROR, f.state.phase)
        f.fail = false
        f.vm.dispatch(RetryLastFailedTask)
        advanceUntilIdle()
        assertEquals(FALLBACK_EDITING, f.state.phase)
        assertEquals(10, f.calls.count { it == "recover" })
        assertNotEquals(f.requests.first().clientTaskId, f.requests.last().clientTaskId)
        assertEquals(90, f.adjustment?.manualRotationDegrees)
    }

    @Test fun retryRecoversExistingTaskAfterTransportErrorWithoutSubmittingAgain() = runTest {
        val f = Fixture(this)
        f.fail = true
        f.stalled = true
        f.vm.dispatch(SubmitCapturedImage(image))
        advanceUntilIdle()
        assertEquals(ERROR, f.state.phase)
        val id = f.requests.single().clientTaskId
        assertEquals(id, f.state.recovery.pendingTaskId)
        f.stalled = false
        f.vm.dispatch(RetryLastFailedTask)
        advanceUntilIdle()
        assertEquals(FALLBACK_EDITING, f.state.phase)
        assertEquals(id, f.state.lastResponse?.taskId)
        assertEquals(1, f.requests.size)
    }

    @Test fun downloadFailureRetriesOnlyArtifactsAfterCompletedPost() = runTest {
        val f = Fixture(this)
        val error = ApiErrorDto("NETWORK_ERROR", "download disconnected", true)
        f.downloadFailure = GatewayResult.Failure(error)
        f.vm.dispatch(SubmitCapturedImage(image))
        advanceUntilIdle()
        assertEquals(ERROR, f.state.phase)
        assertEquals(error, f.state.error)
        val completed = checkNotNull(f.state.lastResponse)
        assertNull(f.state.recovery.pendingTaskId)
        f.downloadFailure = null
        f.vm.dispatch(RetryLastFailedTask)
        advanceUntilIdle()
        assertEquals(FALLBACK_EDITING, f.state.phase)
        assertSame(completed, f.state.lastResponse)
        assertEquals(listOf("prepare", "submit", "clean", "clean", "source", "bind"), f.calls)
        assertEquals(1, f.requests.size)
    }

    @Test fun deterministicPostErrorCancelsRecoveryEvenAfterGetFoundAResult() = runTest {
        val f = Fixture(this)
        f.uploaded = CompletableDeferred()
        f.downloadGate = CompletableDeferred()
        val error = ApiErrorDto("IMAGE_TOO_LARGE", "gateway limit", false, "limit-trace")
        f.postFailure = GatewayResult.Failure(error, 413)
        f.vm.dispatch(SubmitCapturedImage(image))
        runCurrent()
        f.vm.dispatch(OnAppBackgrounded)
        f.vm.dispatch(OnAppResumed)
        runCurrent()
        assertEquals(listOf("prepare", "submit", "recover", "clean"), f.calls)
        f.uploaded!!.complete(Unit)
        runCurrent()
        f.downloadGate!!.complete(Unit)
        advanceUntilIdle()
        assertEquals(ERROR, f.state.phase)
        assertSame(error, f.state.error)
        assertFalse("source" in f.calls)
        assertFalse("bind" in f.calls)
    }

    @Test fun savingSettingsCancelsOldPostAndPollAndUsesOnlyTheNewGateway() = runTest {
        val f = Fixture(this)
        f.uploaded = CompletableDeferred()
        f.stalled = true
        val newCalls = mutableListOf<String>()
        f.nextGateway = object : EraseGatewayApi by f {
            override fun withSessionBearer(bearerToken: String?): EraseGatewayApi {
                f.withSessionBearer(bearerToken)
                return this
            }
            override suspend fun checkHealth(): GatewayResult<HealthStatusDto> {
                newCalls += "new health"
                return GatewayResult.Success(HealthStatusDto("new", listOf(EraseMode.RAW_ERASE), "fake", "/",
                    ClientUploadConstraintsDto(recommendedMaxLongEdgePx = 900)))
            }
            override suspend fun downloadArtifact(artifactUrl: String): GatewayResult<ByteArray> {
                fail("Stale artifact reached the replacement gateway")
                error("Unreachable")
            }
        }
        f.vm.dispatch(SubmitCapturedImage(image))
        runCurrent()
        f.vm.dispatch(OnAppBackgrounded)
        f.vm.dispatch(OnAppResumed)
        runCurrent()
        f.vm.saveSettings(GatewaySettings("https://example.org/new", UUID.randomUUID().toString()))
        f.uploaded!!.complete(Unit)
        advanceUntilIdle()
        assertTrue(f.postCancelled)
        assertTrue(f.recoveryCancelled)
        assertEquals(listOf("prepare", "submit", "recover"), f.calls)
        assertEquals(listOf("new health"), newCalls)
        assertEquals(CAPTURE_GUIDE, f.state.phase)
        assertNull(f.persisted)
        assertNull(f.activeBearer)
        assertNull(f.state.recovery.pendingTaskId)
        assertNull(f.state.lastResponse)
        assertEquals(900, f.state.uploadConstraints.recommendedMaxLongEdgePx)
    }

    @Test fun savingSettingsClearsCompletedResponseAndCancelsItsDownload() = runTest {
        val f = Fixture(this)
        f.downloadGate = CompletableDeferred()
        f.vm.dispatch(SubmitCapturedImage(image))
        runCurrent()
        assertNotNull(f.state.lastResponse)
        assertEquals(listOf("prepare", "submit", "clean"), f.calls)
        f.vm.saveSettings(GatewaySettings("https://example.org/new"))
        f.downloadGate!!.complete(Unit)
        advanceUntilIdle()
        assertEquals(LOGIN, f.state.phase)
        assertNull(f.state.lastResponse)
        assertNull(f.state.canvasDocument)
        assertNull(f.persisted)
        assertNull(f.activeBearer)
        assertEquals(listOf("prepare", "submit", "clean"), f.calls)
    }

    @Test fun savingSettingsRebuildsGatewayAndRefreshesConstraints() = runTest {
        val f = Fixture(this)
        val settings = GatewaySettings("HTTPS://FALIMORA.CN:443/paper-eraser/")
        val existing = f.persisted
        f.vm.saveSettings(settings)
        advanceUntilIdle()
        assertSame(settings, f.saved)
        assertTrue(f.reloaded)
        assertEquals(existing, f.persisted)
        assertEquals(1024, f.state.uploadConstraints.recommendedMaxLongEdgePx)
        assertTrue(f.state.gatewayStatus.contains("ok"))
    }

    private fun assertExpired(f: Fixture) {
        assertEquals(LOGIN, f.state.phase)
        assertEquals(EXPIRED_MESSAGE, f.state.authErrorMessage)
        assertNull(f.persisted)
        assertNull(f.activeBearer)
        assertNull(f.state.currentUser)
        assertNull(f.state.lastCapturedImageRef)
        assertNull(f.state.canvasDocument)
        assertNull(f.state.lastResponse)
        assertNull(f.state.recovery.pendingTaskId)
    }

    private companion object {
        const val NOW = 1_800_000_000L
        const val EXPIRED_MESSAGE = "登录已过期或已失效，请重新登录"

        fun testSession() = PersistedAuthSession(
            UUID.randomUUID().toString(), NOW + 3_600,
            AuthUserDto("user-1", "tester", AuthRole.TESTER, true),
        )

        fun unauthorized() = GatewayResult.Failure(ApiErrorDto("UNAUTHORIZED", "expired", false), 401)
    }
}
