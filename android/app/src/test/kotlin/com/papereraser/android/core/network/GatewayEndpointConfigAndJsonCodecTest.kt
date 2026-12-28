package com.papereraser.android.core.network

import com.papereraser.android.core.config.GatewayEndpointConfig
import com.papereraser.android.core.model.ApiErrorDto
import com.papereraser.android.core.model.BrushToolKind
import com.papereraser.android.core.model.ClientUploadConstraintsDto
import com.papereraser.android.core.model.CoordinateSpaceDto
import com.papereraser.android.core.model.EraseMode
import com.papereraser.android.core.model.EraseResponseDto
import com.papereraser.android.core.model.EraseTimingsDto
import com.papereraser.android.core.model.HealthStatusDto
import com.papereraser.android.core.model.ManualFallbackDto
import com.papereraser.android.core.model.NormalizedCropRectDto
import com.papereraser.android.core.model.PreprocessOptionsDto
import com.papereraser.android.core.model.TaskStatus
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Test

class GatewayEndpointConfigAndJsonCodecTest {
    @Test
    fun normalizesApiBaseAndArtifactUrlsWithDeploymentSubpath() {
        val endpoint = GatewayEndpointConfig("  HTTPS://gateway.example:443/paper-eraser/// ")
        val base = "https://gateway.example/paper-eraser"
        assertEquals("$base/api/v1", endpoint.normalizedApiBaseUrl)
        assertEquals("$base/api/v1/artifacts/x", endpoint.resolveArtifactUrl("/api/v1/artifacts/x"))
        assertEquals("$base/api/v1/artifacts/x", endpoint.resolveArtifactUrl("/paper-eraser/api/v1/artifacts/x"))
        assertEquals("$base/api/v1/artifacts/x", endpoint.resolveArtifactUrl("api/v1/artifacts/x"))
        assertEquals("https://other.example/x", endpoint.resolveArtifactUrl("HTTPS://other.example/x"))
    }

    @Test
    fun rejectsVendorHostAfterCanonicalizationAndUnsafeUrls() {
        assertThrows(IllegalArgumentException::class.java) { GatewayEndpointConfig(FORBIDDEN_ENCODED_URL) }
        assertThrows(IllegalArgumentException::class.java) { GatewayEndpointConfig("file:///tmp/paper") }
        assertThrows(IllegalArgumentException::class.java) { GatewayEndpointConfig("https://name@gateway.example") }
        val endpoint = GatewayEndpointConfig("https://gateway.example")
        assertThrows(IllegalArgumentException::class.java) { endpoint.resolveArtifactUrl(FORBIDDEN_ENCODED_URL) }
        assertThrows(IllegalArgumentException::class.java) { endpoint.resolveArtifactUrl("file:///tmp/paper") }
    }

    @Test
    fun healthAndEraseResponseUseSnakeCaseWireFields() {
        val expectedHealth = healthFixture()
        val healthJson = JSONObject(GatewayJsonCodec.encode(expectedHealth))
        assertEquals("raw_erase", healthJson.getJSONArray("supported_modes").getString(0))
        val constraints = healthJson.getJSONObject("upload_constraints")
        assertEquals(9_000_000_000L, constraints.getLong("max_upload_bytes"))
        assertEquals("heic", constraints.getJSONArray("accepted_input_formats").getString(4))
        assertEquals(expectedHealth, GatewayJsonCodec.decodeHealthStatus(healthJson.toString()))

        val expectedErase = eraseFixture()
        val eraseJson = JSONObject(GatewayJsonCodec.encode(expectedErase))
        assertEquals("completed", eraseJson.getString("status"))
        assertEquals("restore", eraseJson.getJSONObject("fallback").getString("restore_source_artifact_id"))
        assertEquals(90, eraseJson.getJSONObject("fallback").getJSONObject("coordinate_space").getInt("rotation_applied_degrees"))
        assertEquals(54L, eraseJson.getJSONObject("timings").getLong("provider_ms"))
        assertEquals(expectedErase, GatewayJsonCodec.decodeEraseResponse(eraseJson.toString()))
    }

    @Test
    fun errorAndPreprocessRoundTripIncludingOptionalFields() {
        val error = ApiErrorDto("PROVIDER_TRANSIENT_ERROR", "Temporarily unavailable", true, "request-1")
        assertEquals(error, GatewayJsonCodec.decodeApiError(GatewayJsonCodec.encode(error)))
        assertEquals(error.copy(providerRequestId = null), GatewayJsonCodec.decodeApiError(
            """{"code":"PROVIDER_TRANSIENT_ERROR","message":"Temporarily unavailable","retryable":true}""",
        ))
        val crop = NormalizedCropRectDto(0.1f, 0.2f, 0.8f, 0.9f)
        assertEquals(crop, GatewayJsonCodec.decodeCropRect(GatewayJsonCodec.encode(crop)))
        val adjusted = PreprocessOptionsDto(false, false, false, 1200, 270, crop)
        val json = JSONObject(GatewayJsonCodec.encode(adjusted))
        assertFalse(json.getBoolean("auto_crop_dewarp"))
        assertEquals(270, json.getInt("manual_rotation_degrees"))
        assertEquals(0.2, json.getJSONObject("manual_crop_rect").getDouble("top"), 1e-6)
        assertEquals(adjusted, GatewayJsonCodec.decodePreprocessOptions(json.toString()))
        val defaults = PreprocessOptionsDto()
        assertEquals(defaults, GatewayJsonCodec.decodePreprocessOptions(GatewayJsonCodec.encode(defaults)))
    }
}

internal const val FORBIDDEN_ENCODED_URL = "https://api.%74extin.com./image"

internal fun healthFixture() = HealthStatusDto(
    "ok", listOf(EraseMode.RAW_ERASE), "mock", "/api/v1/artifacts",
    ClientUploadConstraintsDto(maxUploadBytes = 9_000_000_000L, recommendClientExifOrient = false),
)

internal fun eraseFixture() = EraseResponseDto(
    taskId = "task-1",
    mode = EraseMode.RAW_ERASE,
    status = TaskStatus.COMPLETED,
    originalArtifactId = "original",
    preprocessedArtifactId = "restore",
    erasedArtifactId = "erased",
    fallback = ManualFallbackDto(
        erasedArtifactId = "erased",
        erasedImageUrl = "/api/v1/artifacts/erased",
        restoreSourceArtifactId = "restore",
        restoreSourceImageUrl = "/api/v1/artifacts/restore",
        coordinateSpace = CoordinateSpaceDto(1200, 1600, 90, true, true, 0.8f),
        supportedTools = listOf(BrushToolKind.MANUAL_ERASE, BrushToolKind.RESTORE_ORIGINAL),
        recommendedBackgroundHex = "#FCFCF8",
    ),
    providerName = "mock",
    providerRequestId = "example-request-id",
    timings = EraseTimingsDto(12L, 54L, 66L),
)
