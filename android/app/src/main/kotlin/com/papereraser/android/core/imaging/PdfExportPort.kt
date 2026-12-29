package com.papereraser.android.core.imaging

data class ExportedPdfAsset(
    val bytes: ByteArray,
    val suggestedFilename: String,
    val pageCount: Int,
    val itemCount: Int,
)

sealed interface PdfExportOutcome {
    data class SavedToDownloads(val uri: String, val displayName: String) : PdfExportOutcome
    data object SharedViaSystemSheet : PdfExportOutcome
    data object OpenedInViewer : PdfExportOutcome
    data class Failed(val reason: String) : PdfExportOutcome
}

interface PdfExportPort {
    suspend fun savePdfToDownloads(asset: ExportedPdfAsset): PdfExportOutcome
    suspend fun sharePdf(asset: ExportedPdfAsset): PdfExportOutcome
    suspend fun openPdf(asset: ExportedPdfAsset): PdfExportOutcome
}
