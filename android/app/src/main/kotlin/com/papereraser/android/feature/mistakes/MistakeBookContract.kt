package com.papereraser.android.feature.mistakes

import com.papereraser.android.core.imaging.ExportedPdfAsset
import com.papereraser.android.core.model.ImageFormat
import com.papereraser.android.core.model.MistakeItemDto
import com.papereraser.android.core.model.MistakeMetaDto
import com.papereraser.android.core.model.PdfLayoutMode
import com.papereraser.android.core.network.MistakeListQuery
import com.papereraser.android.core.network.PreparedUploadPayload

internal const val MAX_MISTAKE_TAGS = 10

data class MistakeFilterState(
    val category: String? = null,
    val selectedTags: Set<String> = emptySet(),
    val minPracticeCount: Int? = null,
    val maxPracticeCount: Int? = null,
    val minCorrectCount: Int? = null,
    val maxCorrectCount: Int? = null,
) {
    val isActive: Boolean get() = this != MistakeFilterState()
    val isValid: Boolean get() =
        selectedTags.size <= MAX_MISTAKE_TAGS &&
            validRange(minPracticeCount, maxPracticeCount) && validRange(minCorrectCount, maxCorrectCount)

    fun toQuery(trashed: Boolean) = MistakeListQuery(
        trashed, category, selectedTags.toList(),
        minPracticeCount, maxPracticeCount, minCorrectCount, maxCorrectCount,
    )

    internal fun matches(item: MistakeItemDto): Boolean =
        (category == null || category == item.category) && item.tags.containsAll(selectedTags) &&
            item.practiceCount in (minPracticeCount ?: 0)..(maxPracticeCount ?: Int.MAX_VALUE) &&
            item.correctCount in (minCorrectCount ?: 0)..(maxCorrectCount ?: Int.MAX_VALUE)

    private fun validRange(min: Int?, max: Int?): Boolean =
        (min ?: 0) >= 0 && (min ?: 0) <= (max ?: Int.MAX_VALUE)
}

enum class MistakeSubScreen { LIST, DETAIL, TRASH }

data class PendingMistakeDraft(
    val imageBytes: ByteArray,
    val imageFormat: ImageFormat,
    val filename: String,
    val widthPx: Int,
    val heightPx: Int,
) {
    fun toPayload() = PreparedUploadPayload(imageBytes, imageFormat, filename, widthPx, heightPx)

    override fun equals(other: Any?): Boolean =
        this === other || other is PendingMistakeDraft && toPayload() == other.toPayload()

    override fun hashCode(): Int = toPayload().hashCode()
}

data class LastExportedPdfState(
    val asset: ExportedPdfAsset,
    val savedUri: String? = null,
    val savedDisplayName: String? = null,
)

data class MistakeBookUiState(
    val activeItems: List<MistakeItemDto> = emptyList(),
    val activeFilter: MistakeFilterState = MistakeFilterState(),
    val activeTotal: Int = 0,
    val trashItems: List<MistakeItemDto> = emptyList(),
    val trashFilter: MistakeFilterState = MistakeFilterState(),
    val trashTotal: Int = 0,
    val meta: MistakeMetaDto = MistakeMetaDto(emptyList(), emptyList(), emptyList(), emptyList(), 0),
    val subScreen: MistakeSubScreen = MistakeSubScreen.LIST,
    val selectedDetail: MistakeItemDto? = null,
    val selectionMode: Boolean = false,
    val selectedIds: List<String> = emptyList(),
    val selectedItems: Map<String, MistakeItemDto> = emptyMap(),
    val pendingDraft: PendingMistakeDraft? = null,
    val isSavingDraft: Boolean = false,
    val isLoadingActive: Boolean = false,
    val isLoadingTrash: Boolean = false,
    val isExportingPdf: Boolean = false,
    val lastExportedPdf: LastExportedPdfState? = null,
    val errorMessage: String? = null,
    val imageCacheVersion: Long = 0,
) {
    val selectedDetailId: String? get() = selectedDetail?.id
}

sealed interface MistakeBookIntent {
    data object Refresh : MistakeBookIntent
    data object OpenTrash : MistakeBookIntent
    data object BackToList : MistakeBookIntent
    data class OpenDetail(val id: String) : MistakeBookIntent
    data class ToggleSelection(val id: String) : MistakeBookIntent
    data class ExportPdf(val layout: PdfLayoutMode, val title: String?) : MistakeBookIntent
}

sealed interface MistakeBookEffect {
    data class ShowMessage(val message: String) : MistakeBookEffect
    data object MistakeSaved : MistakeBookEffect
    data object ImageSavedToGallery : MistakeBookEffect
    data class PdfExported(val name: String) : MistakeBookEffect
    data object Unauthorized : MistakeBookEffect
}
