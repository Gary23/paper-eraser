package com.papereraser.android.feature.mistakes

import com.papereraser.android.core.imaging.*
import com.papereraser.android.core.model.*
import com.papereraser.android.core.network.*
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.collect
import kotlinx.coroutines.test.*
import org.junit.Assert.*
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class MistakeBookViewModelTest {
    @Test fun changingAccountCancelsRequestsAndClearsCachedImages() = scenario {
        vm.loadMeta()
        vm.refreshActive()
        runCurrent()
        val version = state.imageCacheVersion
        assertArrayEquals(byteArrayOf(7), vm.loadImage("image/a"))
        assertArrayEquals(byteArrayOf(7), vm.loadImage("image/a"))
        assertEquals(1, gateway.imageRequests)
        gateway.imageGate = CompletableDeferred()
        val pending = async { vm.loadImage("image/b") }
        runCurrent()
        val other = FakeGateway().apply { imageByte = 8 }
        vm.bindGateway(other, "other")
        runCurrent()
        assertTrue(pending.isCancelled)
        assertTrue(state.activeItems.isEmpty())
        assertTrue(state.meta.categories.isEmpty())
        assertTrue(state.imageCacheVersion > version)
        assertArrayEquals(byteArrayOf(8), vm.loadImage("image/a"))
        vm.bindGateway(other, null)
        assertNull(vm.loadImage("image/a"))
    }

    @Test fun downloadsDeduplicateAndCacheEvictsLeastRecentlyUsed() = scenario {
        gateway.imageGate = CompletableDeferred()
        val first = async { vm.loadImage("same") }
        val second = async { vm.loadImage("same") }
        runCurrent()
        assertEquals(1, gateway.imageRequests)
        gateway.imageGate?.complete(Unit)
        assertArrayEquals(first.await(), second.await())
        repeat(39) { vm.loadImage("image-$it") }
        vm.loadImage("same")
        vm.loadImage("extra")
        vm.loadImage("same")
        assertEquals(41, gateway.imageRequests)
        vm.loadImage("image-0")
        assertEquals(42, gateway.imageRequests)

        gateway.imageSize = 9 * 1024 * 1024
        repeat(3) { vm.loadImage("large-$it") }
        vm.loadImage("large-1")
        vm.loadImage("large-0")
        assertEquals(46, gateway.imageRequests)
    }

    @Test fun filtersAndTrashMutationsAreIsolated() = scenario {
        vm.loadMeta()
        vm.refreshActive()
        runCurrent()
        assertEquals(listOf("数学"), state.meta.categories)
        assertEquals(3, state.activeTotal)
        val active = MistakeFilterState("数学", setOf("应用题"), 1, 6, 0, 4)
        val trash = active.copy(minPracticeCount = 2, maxPracticeCount = 7, maxCorrectCount = 5)
        vm.applyActiveFilter(active)
        vm.applyTrashFilter(trash)
        runCurrent()
        assertEquals(listOf(active.toQuery(false), trash.toQuery(true)), gateway.queries.takeLast(2))
        vm.toggleSelectionMode()
        vm.toggleSelectItem("a")
        vm.dispatch(MistakeBookIntent.OpenDetail("a"))
        gateway.listGate = CompletableDeferred()
        vm.trashMistake("a")
        runCurrent()
        assertTrue(state.activeItems.none { it.id == "a" })
        assertTrue(state.selectedIds.isEmpty())
        assertEquals(MistakeSubScreen.LIST, state.subScreen)
        gateway.listGate?.complete(Unit)
        runCurrent()
        assertEquals(123L, state.trashItems.single().deletedAtEpochS)
        assertEquals(active, state.activeFilter)
        assertEquals(trash, state.trashFilter)
        vm.restoreMistake("a")
        runCurrent()
        assertTrue(state.trashItems.isEmpty())
        assertTrue(state.activeItems.any { it.id == "a" })
        vm.resetTrashFilter()
        vm.trashMistake("b")
        runCurrent()
        vm.deletePermanently("b")
        runCurrent()
        assertTrue(state.trashItems.isEmpty())
        assertFalse(gateway.items.containsKey("b"))
        assertEquals(active, state.activeFilter)
        vm.applyActiveFilter(active.copy(minPracticeCount = 8))
        assertEquals(active, state.activeFilter)
    }

    @Test fun staleActiveRefreshAfterTrashDoesNotResurrectTrashedItem() = scenario {
        val gate = CompletableDeferred<Unit>()
        gateway.activeListGate = gate
        vm.refreshActive()
        runCurrent()

        gateway.activeListGate = null
        vm.trashMistake("a")
        runCurrent()

        gate.complete(Unit)
        runCurrent()

        assertTrue(state.activeItems.none { it.id == "a" })
        assertEquals(listOf("a"), state.trashItems.map { it.id })
    }

    @Test fun staleActiveRefreshAfterTrashRefreshDoesNotResurrectTrashedItem() = scenario {
        val gate = CompletableDeferred<Unit>()
        gateway.activeListGate = gate
        vm.refreshActive()
        runCurrent()

        gateway.activeListGate = null
        gateway.trashMistake("a")
        vm.refreshTrash()
        runCurrent()

        gate.complete(Unit)
        runCurrent()

        assertTrue(state.activeItems.none { it.id == "a" })
        assertEquals(listOf("a"), state.trashItems.map { it.id })
    }

    @Test fun trashRefreshRemovesItemsTrashedOnAnotherDevice() = scenario {
        selectAndOpenFirstMistake()
        gateway.trashMistake("a")

        vm.refreshTrash()
        runCurrent()

        assertFirstMistakeWasRemoved()
        assertEquals(listOf("a"), state.trashItems.map { it.id })
    }

    @Test fun fullActiveRefreshRemovesMissingItemsAndUpdatesRemainingSelection() = scenario {
        selectAndOpenFirstMistake()
        gateway.trashMistake("a")
        gateway.items["b"] = gateway.items.getValue("b").copy(title = "另一台设备更新的标题")

        vm.refreshActive()
        runCurrent()

        assertFirstMistakeWasRemoved()
        assertEquals(gateway.items["b"], state.selectedItems["b"])
    }

    @Test fun filteredAndIncompleteActiveRefreshesPreserveOffscreenSelections() = scenario {
        selectAndOpenFirstMistake()
        gateway.items["b"] = gateway.items.getValue("b").copy(category = "英语")

        vm.applyActiveFilter(MistakeFilterState(category = "英语"))
        runCurrent()

        assertEquals(listOf("b"), state.activeItems.map { it.id })
        assertEquals(listOf("a", "b"), state.selectedIds)
        assertEquals(gateway.items["b"], state.selectedItems["b"])
        assertEquals("a", state.selectedDetailId)

        gateway.trashMistake("a")
        gateway.extraListTotal = 1
        vm.resetActiveFilter()
        runCurrent()

        assertEquals(listOf("a", "b"), state.selectedIds)
        assertEquals("a", state.selectedDetailId)
    }

    @Test fun pdfConflictReconcilesSelectionsAndDetailAcrossBothFilters() = scenario {
        selectAndOpenFirstMistake()
        vm.applyActiveFilter(MistakeFilterState(category = "英语"))
        vm.applyTrashFilter(MistakeFilterState(category = "语文"))
        runCurrent()
        gateway.trashMistake("a")
        gateway.pdfFailure = GatewayResult.Failure(ApiErrorDto("MISTAKE_CONFLICT", "conflict", false), 409)
        val before = gateway.queries.size

        vm.exportSelectedPdf(PdfLayoutMode.SINGLE_COLUMN, null)
        runCurrent()

        assertFirstMistakeWasRemoved()
        assertEquals(listOf(false, true), gateway.queries.drop(before).map { it.trashed })
        assertEquals("英语", state.activeFilter.category)
        assertEquals("语文", state.trashFilter.category)
        assertTrue(state.errorMessage.orEmpty().contains("请确认剩余选题"))
        assertFalse(state.isExportingPdf)
        assertTrue(exports.pdfActions.isEmpty())

        gateway.pdfFailure = null
        vm.exportSelectedPdf(PdfLayoutMode.SINGLE_COLUMN, null)
        runCurrent()
        assertEquals(listOf("b"), gateway.pdfRequest?.mistakeIds)
        assertEquals(listOf("save"), exports.pdfActions)
    }

    @Test fun pdfNotFoundReconcilesPermanentlyDeletedSelection() = scenario {
        selectAndOpenFirstMistake()
        vm.applyActiveFilter(MistakeFilterState(category = "英语"))
        runCurrent()
        gateway.items.remove("a")
        gateway.pdfFailure = GatewayResult.Failure(ApiErrorDto("MISTAKE_NOT_FOUND", "missing", false), 404)

        vm.exportSelectedPdf(PdfLayoutMode.TWO_COLUMN, null)
        runCurrent()

        assertFirstMistakeWasRemoved()
        assertFalse(state.isExportingPdf)
    }

    @Test fun activeRefreshAfterCrossDeviceRestoreShowsRestoredItemAndClearsStaleTrash() = scenario {
        gateway.trashMistake("a")
        vm.refreshTrash()
        runCurrent()
        assertEquals(listOf("a"), state.trashItems.map { it.id })

        gateway.restoreMistake("a")
        vm.refreshActive()
        runCurrent()

        assertTrue(state.activeItems.any { it.id == "a" })
        assertTrue(state.trashItems.none { it.id == "a" })
    }

    @Test fun clearingPracticeTextKeepsCorrectTextAndReportsInvalidCounts() {
        val original = MistakeCountInput("12", "8")
        val cleared = original.copy(practiceText = "")
        assertEquals("8", cleared.correctText)
        assertEquals("做对次数不能大于做题次数", cleared.error)

        val edited = cleared.copy(practiceText = "15")
        assertEquals(15, edited.practice)
        assertEquals(8, edited.correct)
        assertNull(edited.error)
        assertEquals(0, MistakeCountInput("", "").correct)
        assertNotNull(edited.copy(practiceText = "2147483648").error)
    }

    @Test fun countSteppersApplyConstraintsAndStayWithinIntRange() {
        assertEquals(MistakeCountInput("7", "7"), MistakeCountInput("8", "8").stepPractice(-1))
        assertEquals(MistakeCountInput("9", "9"), MistakeCountInput("8", "8").stepCorrect(1))
        assertEquals(MistakeCountInput("12", "7"), MistakeCountInput("12", "8").stepCorrect(-1))
        val max = MistakeCountInput(Int.MAX_VALUE.toString(), Int.MAX_VALUE.toString())
        assertEquals(max, max.stepCorrect(1))
        assertEquals(MistakeCountInput("0", "0"), MistakeCountInput("0", "0").stepPractice(-1))
    }

    @Test fun countsStayConsistentAcrossRapidIncrementsAndDetailEdits() = scenario {
        vm.refreshActive()
        runCurrent()
        vm.quickIncrementPractice("a", false)
        vm.quickIncrementPractice("a", true)
        runCurrent()
        assertEquals(listOf(3 to 1, 4 to 2), gateway.updates.map { it.practiceCount to it.correctCount })
        assertEquals(4, state.activeItems.first { it.id == "a" }.practiceCount)
        vm.updateMistakeDetails("a", "练习", "英语", listOf("复习"), 0, 1)
        vm.updateMistakeDetails("a", "练习", "英语", listOf("复习"), 5, 3)
        runCurrent()
        assertEquals(3, gateway.updates.size)
        assertEquals("英语", state.activeItems.first { it.id == "a" }.category)
        assertTrue("复习" in state.meta.tags)
    }

    @Test fun draftValidationAndSubmissionRefreshTheBook() = scenario {
        val draft = PendingMistakeDraft(byteArrayOf(1), ImageFormat.JPEG, "paper.jpg", 20, 10)
        assertEquals(draft, draft.copy(imageBytes = byteArrayOf(1)))
        vm.openSaveDraft(draft)
        vm.submitNewMistake(" ", emptyList(), "", 0, 0)
        vm.submitNewMistake("数学", emptyList(), "", 1, 2)
        runCurrent()
        assertNull(gateway.created)
        assertEquals(draft, state.pendingDraft)
        vm.submitNewMistake(" 语文 ", listOf("拼音"), " 练习 ", 3, 2)
        runCurrent()
        assertEquals("语文", gateway.created?.category)
        assertEquals("练习", gateway.created?.title)
        assertNull(state.pendingDraft)
        assertTrue(state.activeItems.any { it.id == "new" })
        assertTrue("拼音" in state.meta.tags)
        assertTrue(MistakeBookEffect.MistakeSaved in effects)
    }

    @Test fun pdfSelectionOrdersBothLayoutsAndSupportsOpeningAndSharing() = scenario {
        vm.loadMeta()
        vm.refreshActive()
        runCurrent()
        vm.toggleSelectionMode()
        listOf("a", "b", "c").forEach(vm::toggleSelectItem)
        assertEquals(listOf("a", "b"), state.selectedIds)
        vm.moveSelectedItem("b", -1)
        vm.exportSelectedPdf(PdfLayoutMode.SINGLE_COLUMN, " 期末 ")
        runCurrent()
        assertEquals(ExportMistakePdfRequestDto(listOf("b", "a"), PdfLayoutMode.SINGLE_COLUMN, "期末"), gateway.pdfRequest)
        assertEquals("content://downloads/1", state.lastExportedPdf?.savedUri)
        vm.openLastExportedPdf()
        vm.shareLastExportedPdf()
        runCurrent()
        assertEquals(listOf("save", "open", "share"), exports.pdfActions)
        vm.removeSelectedItem("b")
        vm.exportSelectedPdf(PdfLayoutMode.TWO_COLUMN, null)
        runCurrent()
        assertEquals(ExportMistakePdfRequestDto(listOf("a"), PdfLayoutMode.TWO_COLUMN), gateway.pdfRequest)
        assertEquals("sheet.pdf", state.lastExportedPdf?.savedDisplayName)
    }

    @Test fun imageExportUsesOriginalBytesAndGalleryTarget() = scenario {
        vm.downloadMistakeImage(gateway.items.getValue("a"))
        runCurrent()
        val (asset, target) = checkNotNull(exports.gallery)
        assertArrayEquals(byteArrayOf(7), asset.bytes)
        assertEquals(ExportTarget.MEDIA_STORE_GALLERY, target)
        assertTrue(MistakeBookEffect.ImageSavedToGallery in effects)
    }

    @Test fun unauthorizedImageRequestClearsAccountAndSignalsLogoutOnce() = scenario {
        vm.refreshActive()
        runCurrent()
        var logouts = 0
        vm.onUnauthorized = { logouts++ }
        gateway.unauthorized = true
        val image = async { vm.loadImage("image/a") }
        vm.refreshTrash()
        runCurrent()
        assertTrue(image.isCancelled)
        assertEquals(1, logouts)
        assertEquals(1, effects.count { it == MistakeBookEffect.Unauthorized })
        assertTrue(state.activeItems.isEmpty())
        assertFalse(state.isLoadingTrash)
    }

    private fun scenario(block: suspend Fixture.() -> Unit) = runTest {
        Dispatchers.setMain(StandardTestDispatcher(testScheduler))
        val fixture = Fixture(this)
        try {
            fixture.block()
        } finally {
            fixture.vm.bindGateway(fixture.gateway, null)
            Dispatchers.resetMain()
        }
    }

    private class Fixture(private val scope: TestScope) {
        fun runCurrent() = scope.runCurrent()
        fun <T> async(block: suspend CoroutineScope.() -> T) = scope.async(block = block)
        val gateway = FakeGateway()
        val exports = FakeExports()
        val vm = MistakeBookViewModel().apply {
            bindGateway(gateway, "first")
            paperExportPort = exports
            pdfExportPort = exports
        }
        val state get() = vm.state.value
        val effects = mutableListOf<MistakeBookEffect>()

        fun selectAndOpenFirstMistake() {
            vm.loadMeta()
            vm.refreshActive()
            runCurrent()
            vm.toggleSelectionMode()
            vm.toggleSelectItem("a")
            vm.toggleSelectItem("b")
            vm.dispatch(MistakeBookIntent.OpenDetail("a"))
        }

        fun assertFirstMistakeWasRemoved() {
            assertEquals(listOf("b"), state.selectedIds)
            assertEquals(setOf("b"), state.selectedItems.keys)
            assertNull(state.selectedDetail)
            assertEquals(MistakeSubScreen.LIST, state.subScreen)
            assertTrue(state.activeItems.none { it.id == "a" })
        }

        init {
            scope.backgroundScope.launch(UnconfinedTestDispatcher(scope.testScheduler)) { vm.effects.collect { effects += it } }
        }
    }

    private class FakeGateway : EraseGatewayApi {
        val items = listOf("a", "b", "c").associateWith { id ->
            MistakeItemDto(id, "", "数学", listOf("应用题"), 2, 1, "image/$id", ImageFormat.JPEG, 20, 10, 1, 0, 0, null)
        }.toMutableMap()
        val queries = mutableListOf<MistakeListQuery>()
        val updates = mutableListOf<UpdateMistakeRequestDto>()
        var created: CreateMistakeRequest? = null
        var pdfRequest: ExportMistakePdfRequestDto? = null
        var pdfFailure: GatewayResult.Failure? = null
        var extraListTotal = 0
        var imageRequests = 0
        var imageByte: Byte = 7
        var imageSize = 1
        var imageGate: CompletableDeferred<Unit>? = null
        var listGate: CompletableDeferred<Unit>? = null
        var activeListGate: CompletableDeferred<Unit>? = null
        var unauthorized = false

        override suspend fun listMistakes(query: MistakeListQuery): GatewayResult<MistakeListResponseDto> {
            queries += query
            listGate?.await()
            val filter = MistakeFilterState(query.category, query.tags.toSet(), query.minPracticeCount,
                query.maxPracticeCount, query.minCorrectCount, query.maxCorrectCount)
            val results = items.values.filter { (it.deletedAtEpochS != null) == query.trashed && filter.matches(it) }
            if (!query.trashed) activeListGate?.await()
            return GatewayResult.Success(MistakeListResponseDto(results.drop(query.offset).take(query.limit), results.size + extraListTotal, query.trashed))
        }

        override suspend fun fetchMistakeMeta() = GatewayResult.Success(MistakeMetaDto(
            items.values.map { it.category }.distinct(), items.values.flatMap { it.tags }.distinct(), emptyList(), emptyList(), 2,
        ))

        override suspend fun createMistake(request: CreateMistakeRequest): GatewayResult<MistakeItemDto> {
            created = request
            val item = items.getValue("a").copy(id = "new", imageUrl = "image/new", title = request.title,
                category = request.category, tags = request.tags, practiceCount = request.practiceCount, correctCount = request.correctCount)
            items[item.id] = item
            return GatewayResult.Success(item)
        }

        override suspend fun getMistake(mistakeId: String): GatewayResult<MistakeItemDto> =
            items[mistakeId]?.let { GatewayResult.Success(it) }
                ?: GatewayResult.Failure(ApiErrorDto("MISTAKE_NOT_FOUND", "missing", false), 404)

        override suspend fun updateMistake(mistakeId: String, request: UpdateMistakeRequestDto): GatewayResult<MistakeItemDto> {
            updates += request
            val old = items.getValue(mistakeId)
            return store(old.copy(title = request.title ?: old.title, category = request.category ?: old.category,
                tags = request.tags ?: old.tags, practiceCount = request.practiceCount ?: old.practiceCount,
                correctCount = request.correctCount ?: old.correctCount))
        }

        override suspend fun trashMistake(mistakeId: String) = store(items.getValue(mistakeId).copy(deletedAtEpochS = 123))
        override suspend fun restoreMistake(mistakeId: String) = store(items.getValue(mistakeId).copy(deletedAtEpochS = null))
        override suspend fun deleteMistakePermanently(mistakeId: String): GatewayResult<MistakeDeleteResponseDto> {
            items.remove(mistakeId)
            return GatewayResult.Success(MistakeDeleteResponseDto(mistakeId, "deleted"))
        }

        override suspend fun exportMistakesPdf(request: ExportMistakePdfRequestDto): GatewayResult<ExportedPdfResponse> {
            pdfRequest = request
            pdfFailure?.let { return it }
            return GatewayResult.Success(ExportedPdfResponse(byteArrayOf(3), "sheet.pdf", 1, request.mistakeIds.size))
        }

        override suspend fun downloadMistakeImage(imageUrl: String): GatewayResult<ByteArray> {
            imageRequests++
            imageGate?.await()
            return if (unauthorized) GatewayResult.Failure(ApiErrorDto("UNAUTHORIZED", "expired", false), 401)
            else GatewayResult.Success(ByteArray(imageSize) { imageByte })
        }

        private fun store(item: MistakeItemDto): GatewayResult<MistakeItemDto> {
            items[item.id] = item
            return GatewayResult.Success(item)
        }

        override fun withSessionBearer(bearerToken: String?) = this
        override suspend fun loginWithPassword(request: LoginRequestDto) = error("unused")
        override suspend fun loginWithInviteCode(request: InviteLoginRequestDto) = error("unused")
        override suspend fun fetchCurrentUser() = error("unused")
        override suspend fun logout() = error("unused")
        override suspend fun checkHealth() = error("unused")
        override suspend fun submitErase(request: SubmitEraseRequest) = error("unused")
        override suspend fun getTaskResult(taskId: String) = error("unused")
        override suspend fun downloadArtifact(artifactUrl: String) = error("unused")
    }

    private class FakeExports : PaperExportPort, PdfExportPort {
        var gallery: Pair<ExportedPaperAsset, ExportTarget>? = null
        val pdfActions = mutableListOf<String>()

        override suspend fun export(asset: ExportedPaperAsset, target: ExportTarget): ExportOutcome {
            gallery = asset to target
            return ExportOutcome.SavedToGallery("content://gallery/1")
        }

        override suspend fun savePdfToDownloads(asset: ExportedPdfAsset): PdfExportOutcome {
            pdfActions += "save"
            return PdfExportOutcome.SavedToDownloads("content://downloads/1", asset.suggestedFilename)
        }

        override suspend fun sharePdf(asset: ExportedPdfAsset): PdfExportOutcome {
            pdfActions += "share"
            return PdfExportOutcome.SharedViaSystemSheet
        }

        override suspend fun openPdf(asset: ExportedPdfAsset): PdfExportOutcome {
            pdfActions += "open"
            return PdfExportOutcome.OpenedInViewer
        }
    }
}
