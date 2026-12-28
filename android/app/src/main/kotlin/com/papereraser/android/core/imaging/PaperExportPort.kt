package com.papereraser.android.core.imaging

import com.papereraser.android.core.model.ExportTarget
import com.papereraser.android.core.model.ExportedPaperAsset

/** Result returned after exporting the flattened clean exam image on Android. */
sealed interface ExportOutcome {
    data class SavedToGallery(val mediaStoreUri: String) : ExportOutcome
    data object SharedViaSystemSheet : ExportOutcome
    data class PrintJobSubmitted(val jobName: String) : ExportOutcome
    data class Failed(val reason: String) : ExportOutcome
}

/**
 * Native Android export port abstracting:
 *  - `ExportTarget.MEDIA_STORE_GALLERY` -> `MediaStore.Images` scoped storage write
 *  - `ExportTarget.SYSTEM_SHARE_SHEET`  -> `FileProvider` URI + `Intent.ACTION_SEND`
 *  - `ExportTarget.ANDROID_PRINT_MANAGER` -> `PrintManager` A4 print job
 */
interface PaperExportPort {
    suspend fun export(
        asset: ExportedPaperAsset,
        target: ExportTarget,
    ): ExportOutcome
}
