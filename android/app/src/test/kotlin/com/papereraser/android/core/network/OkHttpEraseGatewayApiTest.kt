package com.papereraser.android.core.network

import com.papereraser.android.core.config.GatewaySettings
import com.papereraser.android.core.model.ApiErrorDto
import com.papereraser.android.core.model.ImageFormat
import com.papereraser.android.core.model.NormalizedCropRectDto
import com.papereraser.android.core.model.PreprocessOptionsDto
import java.util.UUID
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.test.runTest
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MultipartReader
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import okio.Buffer
import org.junit.After
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

class OkHttpEraseGatewayApiTest {
    private val gateway = MockWebServer()
    private val otherOrigin = MockWebServer()
    private val credential = UUID.randomUUID().toString()
    private lateinit var api: OkHttpEraseGatewayApi

    @Before
    fun setup() {
        gateway.start()
        otherOrigin.start()
        api = OkHttpEraseGatewayApi(GatewaySettings(gateway.url("/paper-eraser").toString(), credential))
    }

    @After
    fun teardown() {
        api.client.connectionPool.evictAll()
        gateway.shutdown()
        otherOrigin.shutdown()
    }

    @Test
    fun healthIsAnonymousAndUsesConfiguredSubpath() = runTest {
        val health = healthFixture()
        gateway.enqueue(MockResponse().setBody(GatewayJsonCodec.encode(health)))
        assertEquals(GatewayResult.Success(health), api.checkHealth())
        val request = gateway.nextRequest()
        assertEquals("GET", request.method)
        assertEquals("/paper-eraser/api/v1/health", request.path)
        assertNull(request.getHeader(HEADER))
    }

    @Test
    fun submitsMultipartAndFetchesTaskResult() = runTest {
        val expected = eraseFixture()
        val crop = NormalizedCropRectDto(0.125f, 0.25f, 0.75f, 0.875f)
        val options = PreprocessOptionsDto(false, false, true, 1200, 90, crop)
        val payload = PreparedUploadPayload("photo-bytes".toByteArray(), ImageFormat.JPEG, "exam.jpg", 600, 900)
        repeat(2) { gateway.enqueue(MockResponse().setBody(GatewayJsonCodec.encode(expected))) }
        assertEquals(GatewayResult.Success(expected), api.submitErase(SubmitEraseRequest(payload, "task-1", preprocessOptions = options)))
        val submit = gateway.nextRequest()
        assertEquals("POST", submit.method)
        assertEquals("/paper-eraser/api/v1/erase", submit.path)
        assertEquals(credential, submit.getHeader(HEADER))
        val contentType = checkNotNull(submit.getHeader("Content-Type")).toMediaType()
        assertEquals("multipart", contentType.type)
        assertEquals("form-data", contentType.subtype)
        val boundary = checkNotNull(contentType.parameter("boundary"))
        val form = mutableMapOf<String, String>()
        MultipartReader(submit.body, boundary).use { reader ->
            while (true) {
                val part = reader.nextPart() ?: break
                part.use {
                    val disposition = checkNotNull(part.headers["Content-Disposition"])
                    if (disposition == "form-data; name=\"file\"; filename=\"exam.jpg\"") {
                        assertEquals("image/jpeg", part.headers["Content-Type"])
                    }
                    form[disposition] = part.body.readUtf8()
                }
            }
        }
        val fields = mapOf(
            "mode" to "raw_erase",
            "task_id" to "task-1",
            "auto_orient" to "false",
            "auto_crop_dewarp" to "false",
            "normalize_size" to "true",
            "max_long_edge_px" to "1200",
            "manual_rotation_degrees" to "90",
            "manual_crop_rect" to GatewayJsonCodec.encode(crop),
        )
        val expectedForm = fields.mapKeys { (key, _) -> "form-data; name=\"$key\"" } +
            ("form-data; name=\"file\"; filename=\"exam.jpg\"" to "photo-bytes")
        assertEquals(expectedForm, form)
        assertEquals(GatewayResult.Success(expected), api.getTaskResult("task-1"))
        val recovery = gateway.nextRequest()
        assertEquals("GET", recovery.method)
        assertEquals("/paper-eraser/api/v1/tasks/task-1", recovery.path)
        assertEquals(credential, recovery.getHeader(HEADER))
    }

    @Test
    fun authenticatesSameOriginArtifactsAndStripsHeaderOnCrossOriginRedirects() = runTest {
        val bytes = byteArrayOf(1, 2, 3)
        gateway.enqueue(MockResponse().setBody(Buffer().write(bytes)))
        val sameOrigin = api.downloadArtifact("/api/v1/artifacts/erased") as GatewayResult.Success
        assertArrayEquals(bytes, sameOrigin.data)
        val artifact = gateway.nextRequest()
        assertEquals("GET", artifact.method)
        assertEquals("/paper-eraser/api/v1/artifacts/erased", artifact.path)
        assertEquals(credential, artifact.getHeader(HEADER))

        val externalUrl = otherOrigin.url("/image.png").toString()
        repeat(2) { otherOrigin.enqueue(MockResponse().setBody(Buffer().write(bytes))) }
        assertArrayEquals(bytes, (api.downloadArtifact(externalUrl) as GatewayResult.Success).data)
        assertNull(otherOrigin.nextRequest().getHeader(HEADER))

        gateway.enqueue(MockResponse().setResponseCode(302).setHeader("Location", externalUrl))
        assertArrayEquals(bytes, (api.downloadArtifact("/api/v1/artifacts/redirect") as GatewayResult.Success).data)
        assertEquals(credential, gateway.nextRequest().getHeader(HEADER))
        assertNull(otherOrigin.nextRequest().getHeader(HEADER))
    }

    @Test
    fun sameOriginRedirectsOutsideProtectedRoutesAreAnonymous() = runTest {
        for (path in listOf("/api/v1/health", "/paper-eraser/api/v1/health", "/api/v1/artifacts/outside",
            "/other-service/foo", "/paper-eraser/api/v1/tasks/unexpected/child")) {
            gateway.enqueue(MockResponse().setResponseCode(302).setHeader("Location", path))
            gateway.enqueue(MockResponse().setBody("image"))
            assertTrue(api.downloadArtifact("/api/v1/artifacts/redirect") is GatewayResult.Success)
            assertEquals(credential, gateway.nextRequest().getHeader(HEADER))
            val redirected = gateway.nextRequest()
            assertEquals(path, redirected.path)
            assertNull(redirected.getHeader(HEADER))
        }
    }

    @Test
    fun rejectsOversizeJsonWithAndWithoutContentLength() = runTest {
        val oversize = ByteArray(2 * 1024 * 1024 + 1)
        gateway.enqueue(MockResponse().setHeader("Content-Length", oversize.size))
        gateway.enqueue(MockResponse().setChunkedBody(Buffer().write(oversize), 16 * 1024))
        repeat(2) {
            val error = api.checkHealth() as GatewayResult.Failure
            assertEquals("PROVIDER_RESPONSE_INVALID", error.error.code)
            assertEquals(200, error.httpStatusCode)
        }
    }

    @Test
    fun rejectsOversizeErrorEnvelopeWithOriginalHttpStatus() = runTest {
        gateway.enqueue(MockResponse().setResponseCode(413)
            .setChunkedBody(Buffer().write(ByteArray(2 * 1024 * 1024 + 1)), 16 * 1024))
        val result = api.downloadArtifact("/api/v1/artifacts/oversize-error") as GatewayResult.Failure
        assertEquals("PROVIDER_RESPONSE_INVALID", result.error.code)
        assertEquals(413, result.httpStatusCode)
    }

    @Test
    fun enforcesArtifactLimitOnChunkedBodyAndAcceptsExactCap() = runTest {
        val limit = 24 * 1024 * 1024
        gateway.enqueue(MockResponse().setChunkedBody(Buffer().write(ByteArray(limit + 1)), 64 * 1024))
        gateway.enqueue(MockResponse().setBody(Buffer().write(ByteArray(limit))))
        val result = api.downloadArtifact("/api/v1/artifacts/oversize") as GatewayResult.Failure
        assertEquals("IMAGE_TOO_LARGE", result.error.code)
        val exact = api.downloadArtifact("/api/v1/artifacts/exact") as GatewayResult.Success
        assertEquals(limit, exact.data.size)
    }

    @Test
    fun rejectsBlockedArtifactUrlsBeforeSendingARequest() = runTest {
        assertEquals("INVALID_ARTIFACT_URL", (api.downloadArtifact(FORBIDDEN_ENCODED_URL) as GatewayResult.Failure).error.code)
        assertEquals(0, gateway.requestCount)
        gateway.enqueue(MockResponse().setResponseCode(302).setHeader("Location", FORBIDDEN_ENCODED_URL))
        assertTrue(api.downloadArtifact("/api/v1/artifacts/redirect") is GatewayResult.Failure)
        assertEquals(1, gateway.requestCount)
    }

    @Test
    fun mapsErrorEnvelopesAndNonJsonProxyFailures() = runTest {
        val errors = mapOf(
            401 to ApiErrorDto("UNAUTHORIZED", "Missing credential", false),
            404 to ApiErrorDto("TASK_NOT_FOUND", "Task expired", false),
            409 to ApiErrorDto("TASK_ALREADY_EXISTS", "Duplicate task", false),
            413 to ApiErrorDto("IMAGE_TOO_LARGE", "Upload is too large", false),
            502 to ApiErrorDto("PROVIDER_RESPONSE_INVALID", "Invalid provider response", false, "request-1"),
            503 to ApiErrorDto("PROVIDER_TRANSIENT_ERROR", "Provider unavailable", true, "request-2"),
        )
        errors.forEach { (status, error) ->
            gateway.enqueue(MockResponse().setResponseCode(status).setBody(GatewayJsonCodec.encode(error)))
            assertEquals(GatewayResult.Failure(error, status), api.getTaskResult("task-1"))
        }
        gateway.enqueue(MockResponse().setResponseCode(502).setBody("<html>Unavailable</html>"))
        val failure = api.getTaskResult("task-1") as GatewayResult.Failure
        assertEquals(502, failure.httpStatusCode)
        assertEquals("HTTP_502", failure.error.code)
        assertTrue(failure.error.retryable)
    }

    private fun MockWebServer.nextRequest(): RecordedRequest = checkNotNull(takeRequest(3, TimeUnit.SECONDS))

    private companion object {
        const val HEADER = "X-Paper-Eraser-Token"
    }
}
