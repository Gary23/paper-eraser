package com.papereraser.android.core.network

import com.papereraser.android.core.model.ExportMistakePdfRequestDto
import com.papereraser.android.core.model.ImageFormat
import com.papereraser.android.core.model.MistakeDeleteResponseDto
import com.papereraser.android.core.model.MistakeItemDto
import com.papereraser.android.core.model.MistakeListResponseDto
import com.papereraser.android.core.model.MistakeMetaDto
import com.papereraser.android.core.model.PdfLayoutMode
import com.papereraser.android.core.model.UpdateMistakeRequestDto
import org.json.JSONArray
import org.json.JSONException
import org.json.JSONObject

object MistakeJsonCodec {
    fun decodeItem(json: String): MistakeItemDto = decodeItem(JSONObject(json))

    private fun decodeItem(json: JSONObject): MistakeItemDto = json.run {
        val imageFormat = requireString("image_format")
        MistakeItemDto(
            id = requireString("id"),
            title = requireString("title"),
            category = requireString("category"),
            tags = requireStrings("tags"),
            practiceCount = requireInt("practice_count"),
            correctCount = requireInt("correct_count"),
            imageUrl = requireString("image_url"),
            imageFormat = ImageFormat.entries.firstOrNull { it.wireValue == imageFormat }
                ?: throw JSONException("Unknown image format."),
            width = requireInt("width"),
            height = requireInt("height"),
            fileSizeBytes = requireLong("file_size_bytes"),
            createdAtEpochS = requireLong("created_at_epoch_s"),
            updatedAtEpochS = requireLong("updated_at_epoch_s"),
            deletedAtEpochS = if (get("deleted_at_epoch_s") === JSONObject.NULL) null
                else requireLong("deleted_at_epoch_s"),
        )
    }

    fun decodeList(json: String): MistakeListResponseDto = JSONObject(json).run {
        val items = getJSONArray("items")
        MistakeListResponseDto(
            items = List(items.length()) { decodeItem(items.getJSONObject(it)) },
            total = requireInt("total"),
            trashed = get("trashed") as? Boolean ?: throw JSONException("Expected boolean: trashed"),
        )
    }

    fun decodeMeta(json: String): MistakeMetaDto = JSONObject(json).run {
        MistakeMetaDto(
            categories = requireStrings("categories"),
            tags = requireStrings("tags"),
            presetCategories = requireStrings("preset_categories"),
            presetTags = requireStrings("preset_tags"),
            maxPdfItems = requireInt("max_pdf_items"),
        )
    }

    fun decodeDelete(json: String): MistakeDeleteResponseDto = JSONObject(json).run {
        MistakeDeleteResponseDto(requireString("id"), requireString("status"))
    }

    fun decodeUpdateRequest(json: String): UpdateMistakeRequestDto = JSONObject(json).run {
        UpdateMistakeRequestDto(
            title = if (isNull("title")) null else requireString("title"),
            category = if (isNull("category")) null else requireString("category"),
            tags = if (isNull("tags")) null else requireStrings("tags"),
            practiceCount = if (isNull("practice_count")) null else requireInt("practice_count"),
            correctCount = if (isNull("correct_count")) null else requireInt("correct_count"),
        )
    }

    fun decodeExportRequest(json: String): ExportMistakePdfRequestDto = JSONObject(json).run {
        val layout = requireString("layout")
        ExportMistakePdfRequestDto(
            mistakeIds = requireStrings("mistake_ids"),
            layout = PdfLayoutMode.entries.firstOrNull { it.wireValue == layout }
                ?: throw JSONException("Unknown PDF layout."),
            sheetTitle = if (isNull("sheet_title")) null else requireString("sheet_title"),
        )
    }

    fun encode(dto: MistakeItemDto): String = itemJson(dto).toString()

    private fun itemJson(dto: MistakeItemDto): JSONObject = JSONObject()
        .put("id", dto.id)
        .put("title", dto.title)
        .put("category", dto.category)
        .put("tags", JSONArray(dto.tags))
        .put("practice_count", dto.practiceCount)
        .put("correct_count", dto.correctCount)
        .put("image_url", dto.imageUrl)
        .put("image_format", dto.imageFormat.wireValue)
        .put("width", dto.width)
        .put("height", dto.height)
        .put("file_size_bytes", dto.fileSizeBytes)
        .put("created_at_epoch_s", dto.createdAtEpochS)
        .put("updated_at_epoch_s", dto.updatedAtEpochS)
        .put("deleted_at_epoch_s", dto.deletedAtEpochS ?: JSONObject.NULL)

    fun encode(dto: MistakeListResponseDto): String = JSONObject()
        .put("items", JSONArray(dto.items.map(::itemJson)))
        .put("total", dto.total)
        .put("trashed", dto.trashed)
        .toString()

    fun encode(dto: MistakeMetaDto): String = JSONObject()
        .put("categories", JSONArray(dto.categories))
        .put("tags", JSONArray(dto.tags))
        .put("preset_categories", JSONArray(dto.presetCategories))
        .put("preset_tags", JSONArray(dto.presetTags))
        .put("max_pdf_items", dto.maxPdfItems)
        .toString()

    // JSONObject.put removes the key for Kotlin null; empty strings, empty lists and zero are sent.
    fun encode(dto: UpdateMistakeRequestDto): String = JSONObject()
        .put("title", dto.title)
        .put("category", dto.category)
        .put("tags", dto.tags?.let(::JSONArray))
        .put("practice_count", dto.practiceCount)
        .put("correct_count", dto.correctCount)
        .toString()

    fun encode(dto: ExportMistakePdfRequestDto): String = JSONObject()
        .put("mistake_ids", JSONArray(dto.mistakeIds))
        .put("layout", dto.layout.wireValue)
        .put("sheet_title", dto.sheetTitle)
        .toString()

    fun encode(dto: MistakeDeleteResponseDto): String = JSONObject()
        .put("id", dto.id)
        .put("status", dto.status)
        .toString()

    private fun JSONObject.requireString(key: String): String =
        get(key) as? String ?: throw JSONException("Expected string: $key")

    private fun JSONObject.requireStrings(key: String): List<String> {
        val array = getJSONArray(key)
        return List(array.length()) {
            array.get(it) as? String ?: throw JSONException("Expected string in: $key")
        }
    }

    private fun JSONObject.requireLong(key: String): Long = when (val value = get(key)) {
        is Int -> value.toLong()
        is Long -> value
        else -> throw JSONException("Expected integer: $key")
    }

    private fun JSONObject.requireInt(key: String): Int {
        val value = requireLong(key)
        if (value !in Int.MIN_VALUE.toLong()..Int.MAX_VALUE.toLong()) {
            throw JSONException("Integer out of range: $key")
        }
        return value.toInt()
    }
}
