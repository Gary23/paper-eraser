package com.papereraser.android.feature.workspace

import com.papereraser.android.core.config.*
import com.papereraser.android.core.imaging.*
import com.papereraser.android.core.model.*
import com.papereraser.android.core.network.*
import com.papereraser.android.feature.editor.*
import com.papereraser.android.feature.workspace.PortraitWorkspaceIntent.*
import com.papereraser.android.feature.workspace.PortraitWorkspacePhase.*
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.test.*
import org.junit.Assert.*
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class PortraitWorkspaceViewModelTest {
    private val image = RawCapturedImageRef("content://local/paper", ImageFormat.HEIC, "page.heic")

    private class Fixture(scope: TestScope) : EraseGatewayApi, PreUploadImagePreparer, FallbackLayerComposer,
        PaperExportPort, GatewaySettingsStore {
        val calls = mutableListOf<String>()
        val requests = mutableListOf<SubmitEraseRequest>()
        var adjustment: PreUploadEditAdjustment? = null
        var uploaded: CompletableDeferred<Unit>? = null
        var fail = false
        var pending = 0
        var stalled = false
        var missing = false
        var postFailure: GatewayResult.Failure? = null
        var downloadFailure: GatewayResult.Failure? = null
        var downloadGate: CompletableDeferred<Unit>? = null
        var postCancelled = false
        var recoveryCancelled = false
        var nextGateway: EraseGatewayApi = this
        var exported: List<BrushStroke>? = null
        var saved = GatewaySettings()
        var reloaded = false
        val vm = PortraitWorkspaceViewModel(this, this, this, DefaultManualFallbackCanvasEngine(), this, this,
            gatewayFactory = { reloaded = true; nextGateway }, dispatcher = StandardTestDispatcher(scope.testScheduler),
            recoveryDelaysMs = listOf(0L, 10L, 20L, 30L, 40L))
        val state get() = vm.currentState
        override fun load() = saved
        override fun save(settings: GatewaySettings) { saved = settings }
        override suspend fun checkHealth(): GatewayResult<HealthStatusDto> {
            calls += "health"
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
        override fun releaseBitmaps() = Unit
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
        f.vm.saveSettings(GatewaySettings("https://example.org/new"))
        f.uploaded!!.complete(Unit)
        advanceUntilIdle()
        assertTrue(f.postCancelled)
        assertTrue(f.recoveryCancelled)
        assertEquals(listOf("prepare", "submit", "recover"), f.calls)
        assertEquals(listOf("new health"), newCalls)
        assertEquals(CAPTURE_GUIDE, f.state.phase)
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
        assertEquals(CAPTURE_GUIDE, f.state.phase)
        assertNull(f.state.lastResponse)
        assertNull(f.state.canvasDocument)
        assertEquals(listOf("prepare", "submit", "clean", "health"), f.calls)
    }

    @Test fun savingSettingsRebuildsGatewayAndRefreshesConstraints() = runTest {
        val f = Fixture(this)
        val settings = GatewaySettings("https://example.org/paper")
        f.vm.saveSettings(settings)
        advanceUntilIdle()
        assertSame(settings, f.saved)
        assertTrue(f.reloaded)
        assertEquals(1024, f.state.uploadConstraints.recommendedMaxLongEdgePx)
        assertTrue(f.state.gatewayStatus.contains("ok"))
    }
}
