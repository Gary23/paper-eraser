package com.papereraser.android.core.network

import com.papereraser.android.core.config.GatewayEndpointConfig
import com.papereraser.android.core.config.GatewaySettings
import com.papereraser.android.core.model.ApiErrorDto
import com.papereraser.android.core.model.AuthRole
import com.papereraser.android.core.model.AuthSessionDto
import com.papereraser.android.core.model.AuthUserDto
import com.papereraser.android.core.model.BrushToolKind
import com.papereraser.android.core.model.ClientUploadConstraintsDto
import com.papereraser.android.core.model.CoordinateSpaceDto
import com.papereraser.android.core.model.EraseMode
import com.papereraser.android.core.model.EraseResponseDto
import com.papereraser.android.core.model.EraseTimingsDto
import com.papereraser.android.core.model.HealthStatusDto
import com.papereraser.android.core.model.InviteLoginRequestDto
import com.papereraser.android.core.model.LoginRequestDto
import com.papereraser.android.core.model.ManualFallbackDto
import com.papereraser.android.core.model.NormalizedCropRectDto
import com.papereraser.android.core.model.PreprocessOptionsDto
import com.papereraser.android.core.model.TaskStatus
import java.util.UUID
import org.json.JSONException
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Test

class GatewayEndpointConfigAndJsonCodecTest {
    @Test
    fun defaultsToHostedHttpsGatewayWithDeploymentSubpathAndMigratesLegacyIpUrl() {
        assertEquals("https://falimora.cn/paper-eraser", GatewaySettings().gatewayBaseUrl)
        assertEquals("https://falimora.cn/paper-eraser/api/v1", GatewaySettings().endpoint.normalizedApiBaseUrl)
        assertEquals(
            "https://falimora.cn/paper-eraser",
            GatewaySettings.migrateLegacyBaseUrl("http://47.105.114.38/paper-eraser/"),
        )
        assertEquals(
            "https://falimora.cn/paper-eraser",
            GatewaySettings.migrateLegacyBaseUrl("HTTP://47.105.114.38:80/paper-eraser"),
        )
        assertEquals(
            "http://10.0.2.2:8000",
            GatewaySettings.migrateLegacyBaseUrl("http://10.0.2.2:8000"),
        )
    }

    @Test
    fun authRequestsAndResponsesUseBackendWireFields() {
        val input = UUID.randomUUID().toString()
        val login = JSONObject(GatewayJsonCodec.encodeLoginRequest(LoginRequestDto("admin", input)))
        assertEquals(setOf("username", "password"), login.keySet())
        assertEquals("admin", login.getString("username"))
        assertEquals(input, login.getString("password"))
        val invite = JSONObject(GatewayJsonCodec.encodeInviteLoginRequest(InviteLoginRequestDto(input, "Tablet")))
        assertEquals(setOf("invite_code", "device_label"), invite.keySet())
        assertEquals(input, invite.getString("invite_code"))
        assertEquals("Tablet", invite.getString("device_label"))
        val withoutLabel = JSONObject(GatewayJsonCodec.encodeInviteLoginRequest(InviteLoginRequestDto(input)))
        assertEquals(JSONObject.NULL, withoutLabel.get("device_label"))

        val session = authFixture()
        val sessionJson = authSessionJson(session)
        assertEquals(session, GatewayJsonCodec.decodeAuthSession(sessionJson.toString()))
        assertEquals(session.user, GatewayJsonCodec.decodeAuthUser(sessionJson.getJSONObject("user").toString()))
        assertThrows(JSONException::class.java) {
            GatewayJsonCodec.decodeAuthSession(sessionJson.put("token_type", "unknown").toString())
        }
    }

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

internal fun authFixture() = AuthSessionDto(
    UUID.randomUUID().toString(), "bearer", 4_000_000_000L, AuthUserDto("u-1", "tester", AuthRole.TESTER, true),
)

internal fun authSessionJson(dto: AuthSessionDto) = JSONObject()
    .put("access_token", dto.accessToken)
    .put("token_type", dto.tokenType)
    .put("expires_at_epoch_s", dto.expiresAtEpochS)
    .put("user", JSONObject()
        .put("id", dto.user.id)
        .put("username", dto.user.username)
        .put("role", dto.user.role.wireValue)
        .put("is_active", dto.user.isActive))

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
