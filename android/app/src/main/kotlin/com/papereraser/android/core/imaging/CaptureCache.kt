package com.papereraser.android.core.imaging

import android.net.Uri
import java.io.File
import java.io.IOException

internal class CaptureCache(cacheDir: File) {
    private val directory = File(cacheDir, "captures")

    fun create(): File {
        if (!directory.mkdirs() && !directory.isDirectory) throw IOException("Could not create the capture cache.")
        prune()
        return File.createTempFile("paper-", ".jpg", directory)
    }

    fun discard(ref: RawCapturedImageRef) {
        val uri = Uri.parse(ref.sourceUri)
        if (uri.scheme != "file" || !uri.authority.isNullOrEmpty()) return
        val file = uri.path?.let(::File) ?: return
        runCatching {
            if (file.isCaptureFile() && file.canonicalFile.parentFile == directory.canonicalFile) file.delete()
        }
    }

    fun prune() {
        val cutoff = System.currentTimeMillis() - 30 * 60 * 1_000L
        directory.listFiles()?.forEach { file ->
            if (file.isCaptureFile() && file.lastModified() < cutoff) file.delete()
        }
    }

    private fun File.isCaptureFile() = isFile && name.startsWith("paper-") && extension == "jpg"
}
