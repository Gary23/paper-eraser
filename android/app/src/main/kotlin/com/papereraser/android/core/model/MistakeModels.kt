package com.papereraser.android.core.model

enum class PdfLayoutMode(val wireValue: String) {
    SINGLE_COLUMN("single_column"),
    TWO_COLUMN("two_column"),
}

data class MistakeItemDto(
    val id: String,
    val title: String,
    val category: String,
    val tags: List<String>,
    val practiceCount: Int,
    val correctCount: Int,
    val imageUrl: String,
    val imageFormat: ImageFormat,
    val width: Int,
    val height: Int,
    val fileSizeBytes: Long,
    val createdAtEpochS: Long,
    val updatedAtEpochS: Long,
    val deletedAtEpochS: Long?,
)

data class MistakeListResponseDto(
    val items: List<MistakeItemDto>,
    val total: Int,
    val trashed: Boolean,
)

data class MistakeMetaDto(
    val categories: List<String>,
    val tags: List<String>,
    val presetCategories: List<String>,
    val presetTags: List<String>,
    val maxPdfItems: Int,
)

data class UpdateMistakeRequestDto(
    val title: String? = null,
    val category: String? = null,
    val tags: List<String>? = null,
    val practiceCount: Int? = null,
    val correctCount: Int? = null,
)

data class ExportMistakePdfRequestDto(
    val mistakeIds: List<String>,
    val layout: PdfLayoutMode,
    val sheetTitle: String? = null,
)

data class MistakeDeleteResponseDto(
    val id: String,
    val status: String,
)
