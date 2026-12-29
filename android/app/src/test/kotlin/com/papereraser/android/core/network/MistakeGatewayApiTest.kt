package com.papereraser.android.core.network

import com.papereraser.android.core.config.GatewayEndpointConfig
import com.papereraser.android.core.model.ApiErrorDto
import com.papereraser.android.core.model.ExportMistakePdfRequestDto
import com.papereraser.android.core.model.ImageFormat
import com.papereraser.android.core.model.MistakeDeleteResponseDto
import com.papereraser.android.core.model.MistakeItemDto
import com.papereraser.android.core.model.MistakeListResponseDto
import com.papereraser.android.core.model.MistakeMetaDto
import com.papereraser.android.core.model.PdfLayoutMode
import com.papereraser.android.core.model.UpdateMistakeRequestDto
import java.util.concurrent.TimeUnit.SECONDS
import kotlinx.coroutines.test.runTest
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import okio.Buffer
import org.json.JSONArray
import org.json.JSONException
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

class MistakeGatewayApiTest {
    private lateinit var server: MockWebServer
    private lateinit var gateway: EraseGatewayApi
    private lateinit var endpoint: GatewayEndpointConfig
    private val id = "mistake_01"
    private val path = "/paper-eraser/api/v1/mistakes"
    private val photo = byteArrayOf(1, 2, 3)
    private val fixture = MistakeItemDto(
        id, "", "数学", listOf("分数"), 2, 1, "/api/v1/mistakes/$id/image",
        ImageFormat.JPEG, 300, 400, 128L, 3_000_000_000L, 3_000_000_001L, null,
    )
    private val itemJson = """
        {
          "id":"mistake_01","title":"","category":"数学","tags":["分数"],
          "practice_count":2,"correct_count":1,"image_url":"/api/v1/mistakes/mistake_01/image",
          "image_format":"jpeg","width":300,"height":400,"file_size_bytes":128,
          "created_at_epoch_s":3000000000,"updated_at_epoch_s":3000000001,"deleted_at_epoch_s":null
        }
    """.trimIndent()
    private val pdfRequest = ExportMistakePdfRequestDto(listOf(id, "other"), PdfLayoutMode.TWO_COLUMN, "练习卷")

    @Before
    fun setUp() {
        server = MockWebServer()
        server.start()
        endpoint = GatewayEndpointConfig(server.url("/paper-eraser").toString())
        gateway = OkHttpEraseGatewayApi(endpoint, "operator-fixture", "session-fixture")
    }

    @After
    fun tearDown() = server.shutdown()

    @Test
    fun readsMetadataAndListsUsingRepeatedTagsAndAllFilters() = runTest {
        enqueue("""{"categories":["数学"],"tags":["分数"],"preset_categories":[],"preset_tags":[],"max_pdf_items":50}""")
        assertEquals(MistakeMetaDto(listOf("数学"), listOf("分数"), emptyList(), emptyList(), 50),
            success(gateway.fetchMistakeMeta()))
        expectRequest("GET", "$path/meta")

        val deletedAt = 3_000_000_002L
        enqueue("""{"items":[${itemJson.replace("null", deletedAt.toString())}],"total":17,"trashed":true}""")
        val result = gateway.listMistakes(MistakeListQuery(true, "数 学", listOf("a+b", "分数"), 1, 6, 0, 3, 5, 10))
        assertEquals(MistakeListResponseDto(listOf(fixture.copy(deletedAtEpochS = deletedAt)), 17, true), success(result))
        val url = checkNotNull(expectRequest("GET", path).requestUrl)
        assertEquals(listOf("a+b", "分数"), url.queryParameterValues("tag"))
        val expected = mapOf(
            "trashed" to "true", "category" to "数 学", "min_practice_count" to "1", "max_practice_count" to "6",
            "min_correct_count" to "0", "max_correct_count" to "3", "limit" to "5", "offset" to "10",
        )
        assertEquals(expected.keys + "tag", url.queryParameterNames)
        expected.forEach { (key, value) -> assertEquals(value, url.queryParameter(key)) }
    }

    @Test
    fun createsMultipartAndFetchesItemAndImage() = runTest {
        enqueue(itemJson, 201)
        val payload = PreparedUploadPayload(photo, ImageFormat.JPEG, "exercise.jpg", 300, 400)
        assertEquals(fixture, success(gateway.createMistake(
            CreateMistakeRequest(payload, "数学", listOf("分数", "a+b"), "练习", 2, 1),
        )))
        val create = expectRequest("POST", path)
        assertTrue(checkNotNull(create.getHeader("Content-Type")).startsWith("multipart/form-data; boundary="))
        val body = create.body.readUtf8()
        assertTrue(body.contains("""name="file"; filename="exercise.jpg""""))
        assertTrue(body.contains("Content-Type: image/jpeg"))
        assertTrue(body.contains(photo.decodeToString()))
        val fields = mapOf("category" to "数学", "tags" to """["分数","a+b"]""",
            "title" to "练习", "practice_count" to "2", "correct_count" to "1")
        fields.forEach { (name, value) ->
            assertTrue(Regex("""name="$name"\r\n(?:[^\r\n]+\r\n)*\r\n${Regex.escape(value)}\r\n""").containsMatchIn(body))
        }

        enqueue(itemJson)
        assertEquals(fixture, success(gateway.getMistake(id)))
        expectRequest("GET", "$path/$id")

        server.enqueue(MockResponse().setBody(Buffer().write(photo)))
        assertArrayEquals(photo, success(gateway.downloadMistakeImage(fixture.imageUrl)))
        expectRequest("GET", "$path/$id/image")
    }

    @Test
    fun patchesOnlySpecifiedFieldsAndSupportsTrashRestoreAndDelete() = runTest {
        enqueue(itemJson)
        assertEquals(fixture, success(gateway.updateMistake(id, UpdateMistakeRequestDto(title = "", tags = emptyList(), correctCount = 0))))
        val patch = JSONObject(expectRequest("PATCH", "$path/$id").body.readUtf8())
        assertEquals(setOf("title", "tags", "correct_count"), patch.keys().asSequence().toSet())
        assertEquals("", patch.getString("title"))
        assertEquals(0, patch.getJSONArray("tags").length())
        assertEquals(0, patch.getInt("correct_count"))

        enqueue(itemJson.replace("null", "3000000002"))
        assertEquals(3_000_000_002L, success(gateway.trashMistake(id)).deletedAtEpochS)
        expectRequest("POST", "$path/$id/trash")

        enqueue(itemJson)
        assertNull(success(gateway.restoreMistake(id)).deletedAtEpochS)
        expectRequest("POST", "$path/$id/restore")

        enqueue("""{"id":"$id","status":"deleted"}""")
        assertEquals(MistakeDeleteResponseDto(id, "deleted"), success(gateway.deleteMistakePermanently(id)))
        expectRequest("DELETE", "$path/$id")
    }

    @Test
    fun exportsPdfWithOrderedIdsAndResponseMetadata() = runTest {
        val pdf = "%PDF-1.4".encodeToByteArray()
        server.enqueue(pdfResponse().setBody(Buffer().write(pdf)))
        val result = success(gateway.exportMistakesPdf(pdfRequest))
        assertArrayEquals(pdf, result.bytes)
        assertEquals("mistakes-two_column-20261229.pdf", result.filename)
        assertEquals(3, result.pageCount)
        assertEquals(2, result.itemCount)
        val json = JSONObject(expectRequest("POST", "$path/export-pdf").body.readUtf8())
        assertEquals("two_column", json.getString("layout"))
        assertEquals("练习卷", json.getString("sheet_title"))
        assertEquals(JSONArray(listOf(id, "other")).toString(), json.getJSONArray("mistake_ids").toString())
    }

    @Test
    fun maps401And409AndSupportsOperatorCredential() = runTest {
        val operator = OkHttpEraseGatewayApi(endpoint, "operator-fixture")
        val unauthorized = ApiErrorDto("UNAUTHORIZED", "expired", false)
        enqueue(GatewayJsonCodec.encode(unauthorized), 401)
        assertEquals(GatewayResult.Failure(unauthorized, 401), operator.fetchMistakeMeta())
        expectRequest("GET", "$path/meta", bearer = false)

        val conflict = ApiErrorDto("MISTAKE_CONFLICT", "already trashed", false)
        enqueue(GatewayJsonCodec.encode(conflict), 409)
        assertEquals(GatewayResult.Failure(conflict, 409), gateway.trashMistake(id))
        expectRequest("POST", "$path/$id/trash")
    }

    @Test
    fun enforcesPdfLimitWithDeclaredAndChunkedLengths() = runTest {
        val overLimit = 48 * 1024 * 1024 + 1
        server.enqueue(pdfResponse().setHeader("Content-Length", overLimit))
        assertEquals("PDF_TOO_LARGE", failure(gateway.exportMistakesPdf(pdfRequest)).error.code)
        expectRequest("POST", "$path/export-pdf")

        val body = Buffer().write(ByteArray(overLimit))
        server.enqueue(pdfResponse().setChunkedBody(body, 8192))
        assertEquals("PDF_TOO_LARGE", failure(gateway.exportMistakesPdf(pdfRequest)).error.code)
        expectRequest("POST", "$path/export-pdf")
    }

    @Test
    fun rejectsInvalidPdfCounts() = runTest {
        server.enqueue(pdfResponse().setHeader("X-Paper-Eraser-Page-Count", "0").setBody("%PDF"))
        assertEquals("INVALID_RESPONSE", failure(gateway.exportMistakesPdf(pdfRequest)).error.code)
        expectRequest("POST", "$path/export-pdf")
    }

    @Test
    fun imageRequestsRejectOtherOriginsAndPathsAndOnlyFollowGatewayImageRedirects() = runTest {
        MockWebServer().use { other ->
            other.start()
            assertEquals("INVALID_ARTIFACT_URL", failure(
                gateway.downloadMistakeImage(other.url("$path/$id/image").toString()),
            ).error.code)
            assertEquals("INVALID_ARTIFACT_URL", failure(gateway.downloadMistakeImage("/api/v1/health")).error.code)
            assertEquals(0, server.requestCount)

            server.enqueue(MockResponse().setResponseCode(302).setHeader("Location", other.url("$path/$id/image")))
            assertEquals(302, failure(gateway.downloadMistakeImage(fixture.imageUrl)).httpStatusCode)
            expectRequest("GET", "$path/$id/image")
            assertEquals(0, other.requestCount)
        }

        server.enqueue(MockResponse().setResponseCode(302).setHeader("Location", "$path/next/image"))
        server.enqueue(MockResponse().setBody(Buffer().write(photo)))
        assertArrayEquals(photo, success(gateway.downloadMistakeImage(server.url("$path/$id/image").toString())))
        expectRequest("GET", "$path/$id/image")
        expectRequest("GET", "$path/next/image")
    }

    @Test
    fun codecRoundTripsAllDtosAndRejectsWrongTypesAndUnknownEnums() {
        assertEquals(fixture, MistakeJsonCodec.decodeItem(MistakeJsonCodec.encode(fixture)))
        val list = MistakeListResponseDto(listOf(fixture), 1, false)
        assertEquals(list, MistakeJsonCodec.decodeList(MistakeJsonCodec.encode(list)))
        val meta = MistakeMetaDto(listOf("数学"), emptyList(), listOf("数学"), emptyList(), 50)
        assertEquals(meta, MistakeJsonCodec.decodeMeta(MistakeJsonCodec.encode(meta)))
        val deleted = MistakeDeleteResponseDto(id, "deleted")
        assertEquals(deleted, MistakeJsonCodec.decodeDelete(MistakeJsonCodec.encode(deleted)))
        val update = UpdateMistakeRequestDto(practiceCount = 0)
        assertEquals(update, MistakeJsonCodec.decodeUpdateRequest("""{"title":null,"practice_count":0}"""))
        assertEquals(update, MistakeJsonCodec.decodeUpdateRequest(MistakeJsonCodec.encode(update)))
        assertEquals(pdfRequest, MistakeJsonCodec.decodeExportRequest(MistakeJsonCodec.encode(pdfRequest)))

        assertThrows(JSONException::class.java) { MistakeJsonCodec.decodeItem(itemJson.replace("jpeg", "tiff")) }
        assertThrows(JSONException::class.java) { MistakeJsonCodec.decodeItem(itemJson.replace("[\"分数\"]", "[123]")) }
        assertThrows(JSONException::class.java) { MistakeJsonCodec.decodeUpdateRequest("""{"correct_count":"1"}""") }
        assertThrows(JSONException::class.java) { MistakeJsonCodec.decodeUpdateRequest("""{"correct_count":1.5}""") }
        assertThrows(JSONException::class.java) {
            MistakeJsonCodec.decodeExportRequest("""{"layout":"three_column","mistake_ids":["$id"]}""")
        }
    }

    private fun pdfResponse() = MockResponse()
        .setHeader("Content-Type", "application/pdf")
        .setHeader("Content-Disposition", """attachment; filename="mistakes-two_column-20261229.pdf"""")
        .setHeader("X-Paper-Eraser-Page-Count", "3")
        .setHeader("X-Paper-Eraser-Item-Count", "2")

    private fun enqueue(json: String, status: Int = 200) {
        server.enqueue(MockResponse().setResponseCode(status).setHeader("Content-Type", "application/json").setBody(json))
    }

    private fun expectRequest(method: String, path: String, bearer: Boolean = true): RecordedRequest {
        val request = checkNotNull(server.takeRequest(3, SECONDS))
        assertEquals(method, request.method)
        assertEquals(path, request.requestUrl?.encodedPath)
        assertEquals(if (bearer) "Bearer session-fixture" else null, request.getHeader("Authorization"))
        assertEquals(if (bearer) null else "operator-fixture", request.getHeader("X-Paper-Eraser-Token"))
        return request
    }

    private fun <T> success(result: GatewayResult<T>): T = (result as GatewayResult.Success).data

    private fun failure(result: GatewayResult<*>): GatewayResult.Failure = result as GatewayResult.Failure
}
