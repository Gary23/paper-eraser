package com.papereraser.android.feature.mistakes

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.papereraser.android.core.imaging.ExportOutcome
import com.papereraser.android.core.imaging.ExportedPdfAsset
import com.papereraser.android.core.imaging.PaperExportPort
import com.papereraser.android.core.imaging.PdfExportOutcome
import com.papereraser.android.core.imaging.PdfExportPort
import com.papereraser.android.core.model.ExportMistakePdfRequestDto
import com.papereraser.android.core.model.ExportTarget
import com.papereraser.android.core.model.ExportedPaperAsset
import com.papereraser.android.core.model.MistakeItemDto
import com.papereraser.android.core.model.PdfLayoutMode
import com.papereraser.android.core.model.UpdateMistakeRequestDto
import com.papereraser.android.core.network.CreateMistakeRequest
import com.papereraser.android.core.network.EraseGatewayApi
import com.papereraser.android.core.network.GatewayResult
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Deferred
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.async
import kotlinx.coroutines.cancel
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

class MistakeBookViewModel : ViewModel() {
    private val mutableState = MutableStateFlow(MistakeBookUiState())
    val state = mutableState.asStateFlow()
    private val mutableEffects = MutableSharedFlow<MistakeBookEffect>(extraBufferCapacity = 16)
    val effects = mutableEffects.asSharedFlow()

    var paperExportPort: PaperExportPort? = null
    var pdfExportPort: PdfExportPort? = null
    var onUnauthorized: (() -> Unit)? = null

    // All state and cache access is confined to the main dispatcher.
    private var gateway: EraseGatewayApi? = null
    private var userId: String? = null
    private var sessionScope: CoroutineScope? = null
    private var activeLoad: Job? = null
    private var trashLoad: Job? = null
    private var metaLoad: Job? = null
    private var listMutationEpoch = 0L
    private var activeRefreshSeq = 0L
    private var trashRefreshSeq = 0L
    private var refreshClock = 0L
    private var activeCompletedAt = 0L
    private var trashCompletedAt = 0L
    private var mutation = Mutex()
    private val imageCache = LinkedHashMap<String, ByteArray>(16, 0.75f, true)
    private val imageRequests = mutableMapOf<String, Deferred<ByteArray?>>()
    private var imageCacheBytes = 0L

    fun bindGateway(gateway: EraseGatewayApi, userId: String?) {
        if (userId != null && this.userId == userId && this.gateway === gateway) return
        if (userId == null && this.userId == null) return
        clearSession()
        if (userId == null) return
        this.gateway = gateway
        this.userId = userId
        val context = viewModelScope.coroutineContext
        sessionScope = CoroutineScope(context + SupervisorJob(context[Job]))
    }

    fun isBoundTo(gateway: EraseGatewayApi, userId: String): Boolean =
        this.gateway === gateway && this.userId == userId

    private fun clearSession() {
        sessionScope?.cancel()
        sessionScope = null
        gateway = null
        userId = null
        activeLoad = null
        trashLoad = null
        metaLoad = null
        listMutationEpoch++
        activeRefreshSeq++
        trashRefreshSeq++
        refreshClock++
        activeCompletedAt = 0L
        trashCompletedAt = 0L
        mutation = Mutex()
        imageRequests.clear()
        imageCache.clear()
        imageCacheBytes = 0
        mutableState.update { MistakeBookUiState(imageCacheVersion = it.imageCacheVersion + 1) }
    }

    fun dispatch(intent: MistakeBookIntent) {
        when (intent) {
            MistakeBookIntent.Refresh -> {
                loadMeta()
                if (state.value.subScreen == MistakeSubScreen.TRASH) refreshTrash() else refreshActive()
            }
            MistakeBookIntent.OpenTrash -> {
                mutableState.update { it.copy(subScreen = MistakeSubScreen.TRASH, selectedDetail = null) }
                refreshTrash()
            }
            MistakeBookIntent.BackToList -> mutableState.update {
                it.copy(subScreen = MistakeSubScreen.LIST, selectedDetail = null)
            }
            is MistakeBookIntent.OpenDetail -> state.value.activeItems.firstOrNull { it.id == intent.id }?.let { item ->
                mutableState.update { it.copy(subScreen = MistakeSubScreen.DETAIL, selectedDetail = item) }
            }
            is MistakeBookIntent.ToggleSelection -> toggleSelectItem(intent.id)
            is MistakeBookIntent.ExportPdf -> exportSelectedPdf(intent.layout, intent.title)
        }
    }

    private fun launchRequest(block: suspend (EraseGatewayApi) -> Unit): Job? {
        val client = gateway ?: return null
        return sessionScope?.launch { block(client) }
    }

    private fun mutate(block: suspend (EraseGatewayApi) -> Unit) {
        val lock = mutation
        launchRequest { client -> lock.withLock { block(client) } }
    }

    private suspend fun <T> GatewayResult<T>.dataOrReport(report: Boolean = true): T? {
        currentCoroutineContext().ensureActive()
        return when (this) {
            is GatewayResult.Success -> data
            is GatewayResult.Failure -> {
                if (httpStatusCode == 401 || error.code == "UNAUTHORIZED") {
                    clearSession()
                    mutableEffects.tryEmit(MistakeBookEffect.Unauthorized)
                    onUnauthorized?.invoke()
                } else if (report) {
                    showError(error.message)
                }
                null
            }
        }
    }

    private fun showError(message: String) {
        mutableState.update { it.copy(errorMessage = message) }
        mutableEffects.tryEmit(MistakeBookEffect.ShowMessage(message))
    }

    fun loadMeta() {
        metaLoad?.cancel()
        metaLoad = launchRequest { client ->
            val meta = client.fetchMistakeMeta().dataOrReport() ?: return@launchRequest
            mutableState.update { it.copy(meta = meta) }
        }
    }

    fun refreshActive() { refresh(trashed = false) }
    fun refreshTrash() { refresh(trashed = true) }

    private fun refresh(trashed: Boolean): Job? {
        if (gateway == null) return null
        (if (trashed) trashLoad else activeLoad)?.cancel()
        val requestEpoch = listMutationEpoch
        val requestSeq = if (trashed) ++trashRefreshSeq else ++activeRefreshSeq
        val startedAt = ++refreshClock
        val filter = if (trashed) state.value.trashFilter else state.value.activeFilter
        val query = filter.toQuery(trashed)
        mutableState.update {
            if (trashed) it.copy(isLoadingTrash = true) else it.copy(isLoadingActive = true)
        }
        val job = launchRequest { client ->
            try {
                val items = linkedMapOf<String, MistakeItemDto>()
                var offset = 0
                var total: Int
                do {
                    val page = client.listMistakes(query.copy(offset = offset)).dataOrReport() ?: return@launchRequest
                    total = page.total
                    page.items.filter { (it.deletedAtEpochS != null) == trashed }.forEach { items[it.id] = it }
                    offset += page.items.size
                } while (page.items.isNotEmpty() && offset < total)
                val latestSeq = if (trashed) trashRefreshSeq else activeRefreshSeq
                if (requestEpoch != listMutationEpoch || requestSeq != latestSeq) return@launchRequest
                mutableState.update { old ->
                    if (trashed) {
                        if (startedAt < activeCompletedAt) {
                            val activeIds = old.activeItems.map { it.id }.toSet()
                            val trashList = items.values.filterNot { it.id in activeIds }
                            old.copy(
                                trashItems = trashList,
                                trashTotal = (total - (items.size - trashList.size)).coerceAtLeast(0),
                            )
                        } else {
                            trashCompletedAt = startedAt
                            old.withoutUnavailableItems(items.keys)
                                .copy(trashItems = items.values.toList(), trashTotal = total)
                        }
                    } else {
                        val trashStale = startedAt > trashCompletedAt
                        val trashedIds = if (trashStale) emptySet() else old.trashItems.map { it.id }.toSet()
                        val activeList = items.values.filterNot { it.id in trashedIds }
                        val activeMap = activeList.associateBy { it.id }
                        val invalidIds = if (!filter.isActive && !old.activeFilter.isActive && items.size >= total) {
                            (old.selectedIds + listOfNotNull(old.selectedDetailId)).toSet() - activeMap.keys
                        } else emptySet()
                        val reconciled = old.withoutUnavailableItems(invalidIds + trashedIds)
                        val remainingTrash = if (trashStale) {
                            reconciled.trashItems.filterNot { it.id in activeMap }
                        } else reconciled.trashItems
                        if (trashStale) activeCompletedAt = startedAt
                        reconciled.copy(
                            activeItems = activeList,
                            activeTotal = (total - (items.size - activeList.size)).coerceAtLeast(0),
                            trashItems = remainingTrash,
                            trashTotal = (reconciled.trashTotal - (reconciled.trashItems.size - remainingTrash.size)).coerceAtLeast(0),
                            selectedItems = reconciled.selectedItems + activeMap.filterKeys { it in reconciled.selectedIds },
                        )
                    }
                }
            } finally {
                // A cancelled request may have been superseded by another filter or account.
                currentCoroutineContext().ensureActive()
                val latestSeq = if (trashed) trashRefreshSeq else activeRefreshSeq
                if (requestSeq == latestSeq) {
                    mutableState.update {
                        if (trashed) it.copy(isLoadingTrash = false) else it.copy(isLoadingActive = false)
                    }
                }
            }
        }
        if (trashed) trashLoad = job else activeLoad = job
        return job
    }

    private fun MistakeBookUiState.withoutUnavailableItems(ids: Set<String>): MistakeBookUiState {
        if (ids.isEmpty()) return this
        val remainingActive = activeItems.filterNot { it.id in ids }
        val detailRemoved = selectedDetailId in ids
        val remainingSelection = selectedIds.filterNot { it in ids }
        return copy(
            activeItems = remainingActive,
            activeTotal = activeTotal - (activeItems.size - remainingActive.size),
            selectedIds = remainingSelection,
            selectedItems = selectedItems - ids,
            selectedDetail = selectedDetail.takeUnless { detailRemoved },
            subScreen = if (detailRemoved && subScreen == MistakeSubScreen.DETAIL) MistakeSubScreen.LIST else subScreen,
            lastExportedPdf = lastExportedPdf.takeIf { remainingSelection == selectedIds },
        )
    }

    fun applyActiveFilter(filter: MistakeFilterState) = applyFilter(filter, trashed = false)
    fun resetActiveFilter() = applyActiveFilter(MistakeFilterState())
    fun applyTrashFilter(filter: MistakeFilterState) = applyFilter(filter, trashed = true)
    fun resetTrashFilter() = applyTrashFilter(MistakeFilterState())

    private fun applyFilter(filter: MistakeFilterState, trashed: Boolean) {
        if (gateway == null) return
        if (filter.selectedTags.size > MAX_MISTAKE_TAGS) return showError("最多筛选 ${MAX_MISTAKE_TAGS} 个标签")
        if (!filter.isValid) return showError("次数范围无效，最小值不能大于最大值")
        mutableState.update {
            if (trashed) it.copy(trashFilter = filter, trashItems = emptyList(), trashTotal = 0)
            else it.copy(activeFilter = filter, activeItems = emptyList(), activeTotal = 0)
        }
        refresh(trashed)
    }

    fun openSaveDraft(draft: PendingMistakeDraft) {
        if (gateway == null || state.value.isSavingDraft) return
        mutableState.update { it.copy(pendingDraft = draft, errorMessage = null) }
        loadMeta()
    }

    fun dismissSaveDraft() {
        if (!state.value.isSavingDraft) mutableState.update { it.copy(pendingDraft = null) }
    }

    private fun validate(category: String, practice: Int, correct: Int): Boolean {
        val error = when {
            category.isBlank() -> "请选择或填写分类"
            correct !in 0..practice -> "做对次数必须在 0 和做题次数之间"
            else -> return true
        }
        showError(error)
        return false
    }

    fun submitNewMistake(category: String, tags: List<String>, title: String, practiceCount: Int, correctCount: Int) {
        val draft = state.value.pendingDraft ?: return
        if (state.value.isSavingDraft || !validate(category, practiceCount, correctCount)) return
        mutableState.update { it.copy(isSavingDraft = true, errorMessage = null) }
        mutate { client ->
            try {
                val request = CreateMistakeRequest(
                    draft.toPayload(), category.trim(), tags, title.trim(), practiceCount, correctCount,
                )
                client.createMistake(request).dataOrReport() ?: return@mutate
                listMutationEpoch++
                mutableState.update { it.copy(pendingDraft = null) }
                loadMeta()
                refreshActive()
                mutableEffects.tryEmit(MistakeBookEffect.MistakeSaved)
            } finally {
                currentCoroutineContext().ensureActive()
                mutableState.update { it.copy(isSavingDraft = false) }
            }
        }
    }

    fun quickIncrementPractice(id: String, alsoCorrect: Boolean) = mutate { client ->
        val snapshot = state.value
        val item = snapshot.activeItems.firstOrNull { it.id == id }
            ?: client.getMistake(id).dataOrReport() ?: return@mutate
        if (item.deletedAtEpochS != null) return@mutate
        if (item.practiceCount == Int.MAX_VALUE) return@mutate showError("做题次数已达上限")
        val update = UpdateMistakeRequestDto(
            practiceCount = item.practiceCount + 1,
            correctCount = item.correctCount + if (alsoCorrect) 1 else 0,
        )
        client.updateMistake(id, update).dataOrReport()?.let { updated ->
            listMutationEpoch++
            applyUpdatedItem(updated)
        }
    }

    fun updateMistakeDetails(id: String, title: String, category: String, tags: List<String>, practiceCount: Int, correctCount: Int) {
        if (!validate(category, practiceCount, correctCount)) return
        mutate { client ->
            val request = UpdateMistakeRequestDto(title.trim(), category.trim(), tags, practiceCount, correctCount)
            val item = client.updateMistake(id, request).dataOrReport() ?: return@mutate
            listMutationEpoch++
            applyUpdatedItem(item)
            loadMeta()
            mutableEffects.tryEmit(MistakeBookEffect.ShowMessage("已保存错题"))
        }
    }

    private fun applyUpdatedItem(item: MistakeItemDto) {
        mutableState.update { old ->
            val matches = old.activeFilter.matches(item)
            val wasVisible = old.activeItems.any { it.id == item.id }
            val items = old.activeItems.mapNotNull {
                if (it.id != item.id) it else item.takeIf { matches }
            }
            old.copy(
                activeItems = items,
                activeTotal = old.activeTotal - if (wasVisible && !matches) 1 else 0,
                selectedDetail = if (old.selectedDetailId == item.id) item else old.selectedDetail,
                selectedItems = if (item.id in old.selectedIds) old.selectedItems + (item.id to item) else old.selectedItems,
            )
        }
        refreshActive()
    }

    fun trashMistake(id: String) = mutate { client ->
        client.trashMistake(id).dataOrReport() ?: return@mutate
        listMutationEpoch++
        mutableState.update { it.withoutUnavailableItems(setOf(id)).copy(lastExportedPdf = null) }
        refreshActive()
        refreshTrash()
        loadMeta()
    }

    fun restoreMistake(id: String) = mutate { client ->
        client.restoreMistake(id).dataOrReport() ?: return@mutate
        listMutationEpoch++
        removeFromTrash(id)
        refreshActive()
        loadMeta()
    }

    fun deletePermanently(id: String) = mutate { client ->
        client.deleteMistakePermanently(id).dataOrReport() ?: return@mutate
        listMutationEpoch++
        state.value.trashItems.firstOrNull { it.id == id }?.imageUrl?.let { url ->
            imageRequests.remove(url)?.cancel()
            imageCacheBytes -= imageCache.remove(url)?.size ?: 0
        }
        removeFromTrash(id)
        loadMeta()
    }

    private fun removeFromTrash(id: String) {
        mutableState.update { old ->
            val items = old.trashItems.filterNot { it.id == id }
            old.copy(trashItems = items, trashTotal = old.trashTotal - (old.trashItems.size - items.size))
        }
        refreshTrash()
    }

    fun toggleSelectionMode() {
        if (state.value.isExportingPdf) return
        clearSelection()
        mutableState.update { it.copy(selectionMode = !it.selectionMode) }
    }

    fun toggleSelectItem(id: String) {
        val current = state.value
        if (!current.selectionMode || current.isExportingPdf) return
        if (id in current.selectedIds) return removeSelectedItem(id)
        val item = current.activeItems.firstOrNull { it.id == id } ?: return
        if (current.selectedIds.size >= current.meta.maxPdfItems) {
            return showError(if (current.meta.maxPdfItems == 0) "请先刷新错题本" else "最多选择 ${current.meta.maxPdfItems} 道错题")
        }
        mutableState.update {
            it.copy(selectedIds = it.selectedIds + id, selectedItems = it.selectedItems + (id to item), lastExportedPdf = null)
        }
    }

    fun moveSelectedItem(id: String, delta: Int) {
        val current = state.value
        val ids = current.selectedIds.toMutableList()
        val from = ids.indexOf(id)
        val to = from.toLong() + delta
        if (current.isExportingPdf || from < 0 || to !in 0L until ids.size.toLong() || from.toLong() == to) return
        ids.add(to.toInt(), ids.removeAt(from))
        mutableState.update { it.copy(selectedIds = ids, lastExportedPdf = null) }
    }

    fun removeSelectedItem(id: String) {
        if (state.value.isExportingPdf) return
        mutableState.update { it.copy(selectedIds = it.selectedIds - id, selectedItems = it.selectedItems - id, lastExportedPdf = null) }
    }

    fun clearSelection() {
        if (state.value.isExportingPdf) return
        mutableState.update { it.copy(selectedIds = emptyList(), selectedItems = emptyMap(), lastExportedPdf = null) }
    }

    fun exportSelectedPdf(layout: PdfLayoutMode, sheetTitle: String?) {
        val current = state.value
        if (gateway == null || current.isExportingPdf) return
        val ids = current.selectedIds
        if (ids.isEmpty() || ids.size > current.meta.maxPdfItems) return showError("请选择有效数量的错题")
        val port = pdfExportPort ?: return showError("暂时无法保存 PDF")
        val request = ExportMistakePdfRequestDto(ids, layout, sheetTitle?.trim()?.takeIf { it.isNotEmpty() })
        mutableState.update { it.copy(isExportingPdf = true, lastExportedPdf = null) }
        mutate { client ->
            try {
                val result = client.exportMistakesPdf(request)
                currentCoroutineContext().ensureActive()
                if (result is GatewayResult.Failure &&
                    (result.httpStatusCode in setOf(404, 409) ||
                        result.error.code in setOf("MISTAKE_NOT_FOUND", "MISTAKE_CONFLICT"))
                ) {
                    showError("所选错题可能已移入回收站或删除，正在核对。请确认剩余选题后重试。")
                    reconcileExportSelection(client)
                    return@mutate
                }
                val pdf = result.dataOrReport() ?: return@mutate
                val asset = ExportedPdfAsset(pdf.bytes, pdf.filename, pdf.pageCount, pdf.itemCount)
                val outcome = port.savePdfToDownloads(asset)
                currentCoroutineContext().ensureActive()
                when (outcome) {
                    is PdfExportOutcome.SavedToDownloads -> {
                        mutableState.update { it.copy(lastExportedPdf = LastExportedPdfState(asset, outcome.uri, outcome.displayName)) }
                        mutableEffects.tryEmit(MistakeBookEffect.PdfExported(outcome.displayName))
                    }
                    is PdfExportOutcome.Failed -> showError(outcome.reason)
                    else -> showError("PDF 保存失败")
                }
            } finally {
                currentCoroutineContext().ensureActive()
                mutableState.update { it.copy(isExportingPdf = false) }
            }
        }
    }

    private suspend fun reconcileExportSelection(client: EraseGatewayApi) {
        refresh(trashed = false)?.join()
        refresh(trashed = true)?.join()
        val snapshot = state.value
        val candidates = (snapshot.selectedIds + listOfNotNull(snapshot.selectedDetailId)).toSet()
        val visible = snapshot.activeItems.mapTo(hashSetOf()) { it.id }
        // Either filter can hide a changed item. Check IDs that the refreshed lists could not verify.
        for (id in candidates - visible) {
            val result = client.getMistake(id)
            val item = result.dataOrReport(report = false)
            if (item?.deletedAtEpochS != null || result is GatewayResult.Failure &&
                (result.httpStatusCode == 404 || result.error.code == "MISTAKE_NOT_FOUND")
            ) {
                mutableState.update { it.withoutUnavailableItems(setOf(id)) }
            } else if (item != null) {
                mutableState.update { old ->
                    if (id in old.selectedIds) old.copy(selectedItems = old.selectedItems + (id to item)) else old
                }
            }
        }
    }

    fun shareLastExportedPdf() = useLastPdf { sharePdf(it) }
    fun openLastExportedPdf() = useLastPdf { openPdf(it) }

    private fun useLastPdf(action: suspend PdfExportPort.(ExportedPdfAsset) -> PdfExportOutcome) {
        val asset = state.value.lastExportedPdf?.asset ?: return
        val port = pdfExportPort ?: return
        launchRequest {
            val outcome = port.action(asset)
            currentCoroutineContext().ensureActive()
            if (outcome is PdfExportOutcome.Failed) showError(outcome.reason)
        }
    }

    fun downloadMistakeImage(item: MistakeItemDto) {
        val port = paperExportPort ?: return showError("暂时无法保存图片")
        launchRequest {
            val bytes = loadImage(item.imageUrl, reportErrors = true) ?: return@launchRequest
            val format = item.imageFormat
            val extension = if (format.wireValue == "jpeg") "jpg" else format.wireValue
            val asset = ExportedPaperAsset(bytes, format.mimeType, item.width, item.height, "mistake-${item.id}.$extension")
            val outcome = port.export(asset, ExportTarget.MEDIA_STORE_GALLERY)
            currentCoroutineContext().ensureActive()
            when (outcome) {
                is ExportOutcome.SavedToGallery -> mutableEffects.tryEmit(MistakeBookEffect.ImageSavedToGallery)
                is ExportOutcome.Failed -> showError(outcome.reason)
                else -> showError("图片保存失败")
            }
        }
    }

    suspend fun loadImage(url: String, reportErrors: Boolean = false): ByteArray? {
        val client = gateway ?: return null
        val scope = sessionScope ?: return null
        imageCache[url]?.let { return it }
        val existing = imageRequests[url]
        val request = existing ?: scope.async(start = CoroutineStart.LAZY) {
            try {
                client.downloadMistakeImage(url).dataOrReport(report = reportErrors)?.also { cacheImage(url, it) }
            } finally {
                if (imageRequests[url] === currentCoroutineContext()[Job]) imageRequests.remove(url)
            }
        }.also { imageRequests[url] = it }
        val bytes = request.await()
        if (bytes == null && existing != null && reportErrors) showError("图片下载失败")
        return bytes
    }

    private fun cacheImage(url: String, bytes: ByteArray) {
        if (bytes.size > MAX_CACHE_BYTES) return
        imageCacheBytes += bytes.size - (imageCache.put(url, bytes)?.size ?: 0)
        val iterator = imageCache.values.iterator()
        while (imageCache.size > 40 || imageCacheBytes > MAX_CACHE_BYTES) {
            imageCacheBytes -= iterator.next().size
            iterator.remove()
        }
    }

    private companion object {
        const val MAX_CACHE_BYTES = 24L * 1024 * 1024
    }
}
