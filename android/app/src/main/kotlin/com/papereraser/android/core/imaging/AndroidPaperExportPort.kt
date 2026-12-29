package com.papereraser.android.core.imaging

import android.Manifest
import android.app.Activity
import android.content.ActivityNotFoundException
import android.content.ClipData
import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.BitmapFactory
import android.graphics.Paint
import android.graphics.RectF
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.CancellationSignal
import android.os.Environment
import android.os.OperationCanceledException
import android.os.ParcelFileDescriptor
import android.print.PageRange
import android.print.PrintAttributes
import android.print.PrintDocumentAdapter
import android.print.PrintDocumentInfo
import android.print.PrintManager
import android.print.pdf.PrintedPdfDocument
import android.provider.MediaStore
import androidx.core.content.FileProvider
import com.papereraser.android.R
import com.papereraser.android.core.model.ExportTarget
import com.papereraser.android.core.model.ExportedPaperAsset
import java.io.File
import java.io.IOException
import java.io.OutputStream
import java.nio.file.Files
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

class AndroidPaperExportPort(private val activity: Activity) : PaperExportPort, PdfExportPort {
    override suspend fun export(asset: ExportedPaperAsset, target: ExportTarget): ExportOutcome = try {
        when (target) {
            ExportTarget.MEDIA_STORE_GALLERY -> withContext(Dispatchers.IO) { saveToGallery(asset) }
            ExportTarget.SYSTEM_SHARE_SHEET -> share(asset)
            ExportTarget.ANDROID_PRINT_MANAGER -> withContext(Dispatchers.Main) { print(asset) }
        }
    } catch (_: IOException) {
        ExportOutcome.Failed("无法写入试卷。")
    } catch (_: SecurityException) {
        ExportOutcome.Failed("没有所需的存储权限。")
    } catch (_: ActivityNotFoundException) {
        ExportOutcome.Failed("系统分享面板不可用。")
    } catch (_: IllegalStateException) {
        ExportOutcome.Failed("系统导出服务不可用。")
    }

    private fun saveToGallery(asset: ExportedPaperAsset): ExportOutcome {
        val scopedStorage = Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q
        if (!scopedStorage &&
            activity.checkSelfPermission(Manifest.permission.WRITE_EXTERNAL_STORAGE) != PackageManager.PERMISSION_GRANTED
        ) {
            return ExportOutcome.Failed("请授予存储权限后保存到相册。")
        }

        val resolver = activity.contentResolver
        val values = ContentValues().apply {
            put(MediaStore.Images.Media.DISPLAY_NAME, filename(asset))
            put(MediaStore.Images.Media.MIME_TYPE, asset.mimeType)
            if (scopedStorage) {
                put(MediaStore.Images.Media.RELATIVE_PATH, "${Environment.DIRECTORY_PICTURES}/PaperEraser")
                put(MediaStore.Images.Media.IS_PENDING, 1)
            }
        }
        val uri = resolver.insert(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, values)
            ?: throw IOException("Could not create the gallery entry.")
        var saved = false
        try {
            val stream = resolver.openOutputStream(uri) ?: throw IOException("Could not open the gallery entry.")
            stream.use { it.write(asset.bytes) }
            if (scopedStorage) {
                val published = ContentValues().apply { put(MediaStore.Images.Media.IS_PENDING, 0) }
                if (resolver.update(uri, published, null, null) != 1) throw IOException("Could not publish the image.")
            }
            saved = true
            return ExportOutcome.SavedToGallery(uri.toString())
        } finally {
            if (!saved) resolver.delete(uri, null, null)
        }
    }

    private suspend fun share(asset: ExportedPaperAsset): ExportOutcome {
        val uri = withContext(Dispatchers.IO) { cachedExportUri(asset.bytes, filename(asset), "share-") }
        return withContext(Dispatchers.Main) {
            val send = Intent(Intent.ACTION_SEND).apply {
                type = asset.mimeType
                putExtra(Intent.EXTRA_STREAM, uri)
                clipData = ClipData.newRawUri(null, uri)
                addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            }
            activity.startActivity(Intent.createChooser(send, activity.getString(R.string.share_paper)))
            ExportOutcome.SharedViaSystemSheet
        }
    }

    override suspend fun savePdfToDownloads(asset: ExportedPdfAsset): PdfExportOutcome = pdfExport {
        withContext(Dispatchers.IO) {
            val name = pdfFilename(asset.suggestedFilename)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                saveScopedPdf(asset.bytes, name)
            } else {
                saveLegacyPdf(asset.bytes, name)
            }
        }
    }

    @android.annotation.TargetApi(Build.VERSION_CODES.Q)
    private fun saveScopedPdf(bytes: ByteArray, name: String): PdfExportOutcome {
        val resolver = activity.contentResolver
        val values = ContentValues().apply {
            put(MediaStore.Downloads.DISPLAY_NAME, name)
            put(MediaStore.Downloads.MIME_TYPE, PDF_MIME_TYPE)
            put(MediaStore.Downloads.RELATIVE_PATH, "${Environment.DIRECTORY_DOWNLOADS}/PaperEraser")
            put(MediaStore.Downloads.IS_PENDING, 1)
        }
        val uri = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values)
            ?: throw IOException("Could not create a Downloads entry.")
        var published = false
        try {
            val stream = resolver.openOutputStream(uri) ?: throw IOException("Could not open the Downloads entry.")
            stream.use { it.write(bytes) }
            val displayName = resolver.query(uri, arrayOf(MediaStore.Downloads.DISPLAY_NAME), null, null, null)
                ?.use { if (it.moveToFirst()) it.getString(0) else null } ?: name
            val completed = ContentValues().apply { put(MediaStore.Downloads.IS_PENDING, 0) }
            if (resolver.update(uri, completed, null, null) != 1) throw IOException("Could not publish the PDF.")
            published = true
            return PdfExportOutcome.SavedToDownloads(uri.toString(), displayName)
        } finally {
            if (!published) resolver.delete(uri, null, null)
        }
    }

    @Suppress("DEPRECATION")
    private fun saveLegacyPdf(bytes: ByteArray, name: String): PdfExportOutcome {
        if (activity.checkSelfPermission(Manifest.permission.WRITE_EXTERNAL_STORAGE) != PackageManager.PERMISSION_GRANTED) {
            return PdfExportOutcome.Failed("请授予存储权限后保存 PDF。")
        }
        val downloads = Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS)
        val directory = File(downloads, "PaperEraser")
        if (!directory.mkdirs() && !directory.isDirectory) throw IOException("Could not create the Downloads directory.")

        var file = File(directory, name)
        var suffix = 1
        while (!file.createNewFile()) {
            file = File(directory, "${name.removeSuffix(".pdf")} (${suffix++}).pdf")
        }
        var saved = false
        try {
            file.writeBytes(bytes)
            saved = true
            return PdfExportOutcome.SavedToDownloads(Uri.fromFile(file).toString(), file.name)
        } finally {
            if (!saved) file.delete()
        }
    }

    override suspend fun sharePdf(asset: ExportedPdfAsset): PdfExportOutcome = pdfExport {
        val uri = withContext(Dispatchers.IO) {
            cachedExportUri(asset.bytes, pdfFilename(asset.suggestedFilename), "pdf-")
        }
        withContext(Dispatchers.Main) {
            val send = Intent(Intent.ACTION_SEND).apply {
                type = PDF_MIME_TYPE
                putExtra(Intent.EXTRA_STREAM, uri)
                clipData = ClipData.newRawUri(null, uri)
                addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            }
            activity.startActivity(Intent.createChooser(send, "分享 PDF"))
            PdfExportOutcome.SharedViaSystemSheet
        }
    }

    override suspend fun openPdf(asset: ExportedPdfAsset): PdfExportOutcome = pdfExport {
        val uri = withContext(Dispatchers.IO) {
            cachedExportUri(asset.bytes, pdfFilename(asset.suggestedFilename), "pdf-")
        }
        withContext(Dispatchers.Main) {
            val view = Intent(Intent.ACTION_VIEW).apply {
                setDataAndType(uri, PDF_MIME_TYPE)
                addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            }
            activity.startActivity(view)
            PdfExportOutcome.OpenedInViewer
        }
    }

    private suspend fun pdfExport(action: suspend () -> PdfExportOutcome): PdfExportOutcome = try {
        action()
    } catch (_: IOException) {
        PdfExportOutcome.Failed("无法写入 PDF。")
    } catch (_: SecurityException) {
        PdfExportOutcome.Failed("没有导出 PDF 所需的权限。")
    } catch (_: ActivityNotFoundException) {
        PdfExportOutcome.Failed("系统中没有可用的 PDF 应用。")
    } catch (_: IllegalStateException) {
        PdfExportOutcome.Failed("系统导出服务不可用。")
    }

    private fun cachedExportUri(bytes: ByteArray, name: String, prefix: String): Uri {
        val root = File(activity.cacheDir, "paper_exports")
        if (!root.mkdirs() && !root.isDirectory) throw IOException("Could not create the share cache.")
        // Each export gets a separate directory so existing share URIs stay valid.
        val directory = Files.createTempDirectory(root.toPath(), prefix).toFile()
        val file = File(directory, name)
        val uri = try {
            file.writeBytes(bytes)
            FileProvider.getUriForFile(activity, "${activity.packageName}.files", file)
        } catch (e: Exception) {
            directory.deleteRecursively()
            throw e
        }
        val cutoff = System.currentTimeMillis() - 15 * 60 * 1_000L
        root.listFiles()?.forEach { entry ->
            if (entry != directory && entry.lastModified() < cutoff) entry.deleteRecursively()
        }
        return uri
    }

    private fun pdfFilename(suggested: String): String {
        val basename = suggested.substringAfterLast('/').substringAfterLast('\\')
        val stem = basename.substringBeforeLast('.')
            .filterNot { it.isISOControl() || it in ":*?<>|\"" }
            .trim(' ', '.')
            .take(60)
        return "${stem.ifBlank { "mistakes" }}.pdf"
    }

    private companion object {
        const val PDF_MIME_TYPE = "application/pdf"
    }

    private fun print(asset: ExportedPaperAsset): ExportOutcome {
        val manager = activity.getSystemService(PrintManager::class.java)
            ?: return ExportOutcome.Failed("系统打印服务不可用。")
        val name = filename(asset).substringBeforeLast('.')
        val pageSize = if (asset.width > asset.height) {
            PrintAttributes.MediaSize.ISO_A4.asLandscape()
        } else {
            PrintAttributes.MediaSize.ISO_A4
        }
        val attributes = PrintAttributes.Builder()
            .setMediaSize(pageSize)
            .setColorMode(PrintAttributes.COLOR_MODE_COLOR)
            .build()
        checkNotNull(manager.print(
            name, PaperPrintAdapter(activity.applicationContext, name, asset.bytes), attributes,
        ))
        return ExportOutcome.PrintJobSubmitted(name)
    }

    private fun filename(asset: ExportedPaperAsset): String {
        val suggested = asset.suggestedFilename.substringAfterLast('/').substringAfterLast('\\')
        val stem = suggested.substringBeforeLast('.').filterNot(Char::isISOControl).trim().take(60)
        val extension = if (asset.mimeType == "image/png") "png" else "jpg"
        return "${stem.ifBlank { "paper" }}.$extension"
    }
}

private class PaperPrintAdapter(
    private val context: Context,
    private val name: String,
    private val bytes: ByteArray,
) : PrintDocumentAdapter() {
    private lateinit var attributes: PrintAttributes

    override fun onLayout(
        oldAttributes: PrintAttributes?,
        newAttributes: PrintAttributes,
        cancellationSignal: CancellationSignal,
        callback: LayoutResultCallback,
        extras: Bundle?,
    ) {
        if (cancellationSignal.isCanceled) {
            callback.onLayoutCancelled()
            return
        }
        attributes = newAttributes
        val info = PrintDocumentInfo.Builder("$name.pdf")
            .setContentType(PrintDocumentInfo.CONTENT_TYPE_DOCUMENT)
            .setPageCount(1)
            .build()
        callback.onLayoutFinished(info, oldAttributes != newAttributes)
    }

    override fun onWrite(
        pages: Array<out PageRange>,
        destination: ParcelFileDescriptor,
        cancellationSignal: CancellationSignal,
        callback: WriteResultCallback,
    ) {
        val pageAttributes = attributes
        // Each write owns its descriptor and document independently of relayout.
        Thread {
            try {
                ParcelFileDescriptor.AutoCloseOutputStream(destination).use { output ->
                    cancellationSignal.throwIfCanceled()
                    if (pages.any { 0 in it.start..it.end }) {
                        writePage(pageAttributes, output, cancellationSignal)
                    }
                }
                cancellationSignal.throwIfCanceled()
                val written = if (pages.any { 0 in it.start..it.end }) arrayOf(PageRange(0, 0)) else emptyArray()
                callback.onWriteFinished(written)
            } catch (_: OperationCanceledException) {
                callback.onWriteCancelled()
            } catch (_: IOException) {
                callback.onWriteFailed("无法生成试卷打印文件。")
            }
        }.start()
    }

    private fun writePage(
        pageAttributes: PrintAttributes,
        output: OutputStream,
        cancellationSignal: CancellationSignal,
    ) {
        val bitmap = BitmapFactory.decodeByteArray(bytes, 0, bytes.size)
            ?: throw IOException("Could not decode the print image.")
        try {
            val document = PrintedPdfDocument(context, pageAttributes)
            try {
                val page = document.startPage(0)
                try {
                    val content = page.info.contentRect
                    val scale = minOf(content.width().toFloat() / bitmap.width, content.height().toFloat() / bitmap.height)
                    val halfWidth = bitmap.width * scale / 2
                    val halfHeight = bitmap.height * scale / 2
                    val destination = RectF(
                        content.exactCenterX() - halfWidth,
                        content.exactCenterY() - halfHeight,
                        content.exactCenterX() + halfWidth,
                        content.exactCenterY() + halfHeight,
                    )
                    page.canvas.drawBitmap(bitmap, null, destination, Paint(Paint.FILTER_BITMAP_FLAG))
                } finally {
                    document.finishPage(page)
                }
                cancellationSignal.throwIfCanceled()
                document.writeTo(output)
            } finally {
                document.close()
            }
        } finally {
            bitmap.recycle()
        }
    }
}
