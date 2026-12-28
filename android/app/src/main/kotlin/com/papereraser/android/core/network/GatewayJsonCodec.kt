package com.papereraser.android.core.network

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
import com.papereraser.android.core.model.ImageFormat
import com.papereraser.android.core.model.InviteLoginRequestDto
import com.papereraser.android.core.model.LoginRequestDto
import com.papereraser.android.core.model.ManualFallbackDto
import com.papereraser.android.core.model.NormalizedCropRectDto
import com.papereraser.android.core.model.PreprocessOptionsDto
import com.papereraser.android.core.model.TaskStatus
import org.json.JSONArray
import org.json.JSONException
import org.json.JSONObject

object GatewayJsonCodec {
    fun encodeLoginRequest(dto: LoginRequestDto): String = JSONObject()
        .put("username", dto.username)
        .put("password", dto.password)
        .toString()

    fun encodeInviteLoginRequest(dto: InviteLoginRequestDto): String = JSONObject()
        .put("invite_code", dto.inviteCode)
        .put("device_label", dto.deviceLabel ?: JSONObject.NULL)
        .toString()

    fun decodeAuthSession(json: String): AuthSessionDto = JSONObject(json).run {
        val bearer = getString("access_token")
        val type = getString("token_type")
        if (type != "bearer" || bearer.isEmpty() || !bearer.all { it in '!'..'~' }) {
            throw JSONException("Invalid session bearer.")
        }
        AuthSessionDto(bearer, type, getLong("expires_at_epoch_s"), decodeAuthUser(getJSONObject("user")))
    }

    fun decodeAuthUser(json: String): AuthUserDto = decodeAuthUser(JSONObject(json))

    private fun decodeAuthUser(json: JSONObject): AuthUserDto = json.run {
        AuthUserDto(
            id = getString("id"),
            username = getString("username"),
            role = wireEnum(getString("role"), AuthRole.entries, AuthRole::wireValue),
            isActive = getBoolean("is_active"),
        )
    }

    fun decodeHealthStatus(json: String): HealthStatusDto = JSONObject(json).run {
        HealthStatusDto(
            status = getString("status"),
            supportedModes = getStrings("supported_modes").map { wireEnum(it, EraseMode.entries, EraseMode::wireValue) },
            providerName = getString("provider_name"),
            artifactUrlPrefix = getString("artifact_url_prefix"),
            uploadConstraints = decodeConstraints(getJSONObject("upload_constraints")),
        )
    }

    fun decodeEraseResponse(json: String): EraseResponseDto = JSONObject(json).run {
        EraseResponseDto(
            taskId = getString("task_id"),
            mode = wireEnum(getString("mode"), EraseMode.entries, EraseMode::wireValue),
            status = wireEnum(getString("status"), TaskStatus.entries, TaskStatus::wireValue),
            originalArtifactId = getString("original_artifact_id"),
            preprocessedArtifactId = getString("preprocessed_artifact_id"),
            erasedArtifactId = getString("erased_artifact_id"),
            fallback = decodeFallback(getJSONObject("fallback")),
            providerName = getString("provider_name"),
            providerRequestId = getString("provider_request_id"),
            timings = getJSONObject("timings").run {
                EraseTimingsDto(getLong("preprocess_ms"), getLong("provider_ms"), getLong("total_ms"))
            },
        )
    }

    fun decodeApiError(json: String): ApiErrorDto = JSONObject(json).run {
        ApiErrorDto(
            code = getString("code"),
            message = getString("message"),
            retryable = getBoolean("retryable"),
            providerRequestId = if (isNull("provider_request_id")) null else getString("provider_request_id"),
        )
    }

    fun decodeCropRect(json: String): NormalizedCropRectDto = decodeCropRect(JSONObject(json))

    fun decodePreprocessOptions(json: String): PreprocessOptionsDto = JSONObject(json).run {
        PreprocessOptionsDto(
            autoOrient = optBoolean("auto_orient", true),
            autoCropDewarp = optBoolean("auto_crop_dewarp", true),
            normalizeSize = optBoolean("normalize_size", true),
            maxLongEdgePx = if (isNull("max_long_edge_px")) null else getInt("max_long_edge_px"),
            manualRotationDegrees = if (isNull("manual_rotation_degrees")) null else getInt("manual_rotation_degrees"),
            manualCropRect = optJSONObject("manual_crop_rect")?.let(::decodeCropRect),
        )
    }

    fun encode(dto: HealthStatusDto): String = JSONObject()
        .put("status", dto.status)
        .put("supported_modes", JSONArray(dto.supportedModes.map(EraseMode::wireValue)))
        .put("provider_name", dto.providerName)
        .put("artifact_url_prefix", dto.artifactUrlPrefix)
        .put("upload_constraints", encodeConstraints(dto.uploadConstraints))
        .toString()

    fun encode(dto: EraseResponseDto): String = JSONObject()
        .put("task_id", dto.taskId)
        .put("mode", dto.mode.wireValue)
        .put("status", dto.status.wireValue)
        .put("original_artifact_id", dto.originalArtifactId)
        .put("preprocessed_artifact_id", dto.preprocessedArtifactId)
        .put("erased_artifact_id", dto.erasedArtifactId)
        .put("fallback", encodeFallback(dto.fallback))
        .put("provider_name", dto.providerName)
        .put("provider_request_id", dto.providerRequestId)
        .put("timings", JSONObject()
            .put("preprocess_ms", dto.timings.preprocessMs)
            .put("provider_ms", dto.timings.providerMs)
            .put("total_ms", dto.timings.totalMs))
        .toString()

    fun encode(dto: ApiErrorDto): String = JSONObject()
        .put("code", dto.code)
        .put("message", dto.message)
        .put("retryable", dto.retryable)
        .put("provider_request_id", dto.providerRequestId ?: JSONObject.NULL)
        .toString()

    fun encode(dto: NormalizedCropRectDto): String = encodeCropRect(dto).toString()

    fun encode(dto: PreprocessOptionsDto): String = JSONObject()
        .put("auto_orient", dto.autoOrient)
        .put("auto_crop_dewarp", dto.autoCropDewarp)
        .put("normalize_size", dto.normalizeSize)
        .put("max_long_edge_px", dto.maxLongEdgePx)
        .put("manual_rotation_degrees", dto.manualRotationDegrees)
        .put("manual_crop_rect", dto.manualCropRect?.let(::encodeCropRect))
        .toString()

    private fun decodeCropRect(json: JSONObject): NormalizedCropRectDto = json.run {
        NormalizedCropRectDto(
            left = getDouble("left").toFloat(),
            top = getDouble("top").toFloat(),
            right = getDouble("right").toFloat(),
            bottom = getDouble("bottom").toFloat(),
        )
    }

    private fun encodeCropRect(dto: NormalizedCropRectDto): JSONObject = JSONObject()
        .put("left", dto.left.toDouble())
        .put("top", dto.top.toDouble())
        .put("right", dto.right.toDouble())
        .put("bottom", dto.bottom.toDouble())

    private fun decodeConstraints(json: JSONObject): ClientUploadConstraintsDto = json.run {
        ClientUploadConstraintsDto(
            maxUploadBytes = getLong("max_upload_bytes"),
            recommendedMaxLongEdgePx = getInt("recommended_max_long_edge_px"),
            recommendedJpegQuality = getInt("recommended_jpeg_quality"),
            acceptedInputFormats = getStrings("accepted_input_formats").map(::decodeImageFormat),
            normalizedOutputFormats = getStrings("normalized_output_formats").map(::decodeImageFormat),
            recommendClientExifOrient = getBoolean("recommend_client_exif_orient"),
        )
    }

    private fun encodeConstraints(dto: ClientUploadConstraintsDto): JSONObject = JSONObject()
        .put("max_upload_bytes", dto.maxUploadBytes)
        .put("recommended_max_long_edge_px", dto.recommendedMaxLongEdgePx)
        .put("recommended_jpeg_quality", dto.recommendedJpegQuality)
        .put("accepted_input_formats", JSONArray(dto.acceptedInputFormats.map(ImageFormat::wireValue)))
        .put("normalized_output_formats", JSONArray(dto.normalizedOutputFormats.map(ImageFormat::wireValue)))
        .put("recommend_client_exif_orient", dto.recommendClientExifOrient)

    private fun decodeFallback(json: JSONObject): ManualFallbackDto = json.run {
        ManualFallbackDto(
            erasedArtifactId = getString("erased_artifact_id"),
            erasedImageUrl = getString("erased_image_url"),
            restoreSourceArtifactId = getString("restore_source_artifact_id"),
            restoreSourceImageUrl = getString("restore_source_image_url"),
            coordinateSpace = getJSONObject("coordinate_space").run {
                CoordinateSpaceDto(
                    width = getInt("width"),
                    height = getInt("height"),
                    rotationAppliedDegrees = getInt("rotation_applied_degrees"),
                    cropped = getBoolean("cropped"),
                    dewarped = getBoolean("dewarped"),
                    scaleFactor = getDouble("scale_factor").toFloat(),
                )
            },
            supportedTools = getStrings("supported_tools").map {
                wireEnum(it, BrushToolKind.entries, BrushToolKind::wireValue)
            },
            recommendedBackgroundHex = getString("recommended_background_hex"),
        )
    }

    private fun encodeFallback(dto: ManualFallbackDto): JSONObject = JSONObject()
        .put("erased_artifact_id", dto.erasedArtifactId)
        .put("erased_image_url", dto.erasedImageUrl)
        .put("restore_source_artifact_id", dto.restoreSourceArtifactId)
        .put("restore_source_image_url", dto.restoreSourceImageUrl)
        .put("coordinate_space", JSONObject()
            .put("width", dto.coordinateSpace.width)
            .put("height", dto.coordinateSpace.height)
            .put("rotation_applied_degrees", dto.coordinateSpace.rotationAppliedDegrees)
            .put("cropped", dto.coordinateSpace.cropped)
            .put("dewarped", dto.coordinateSpace.dewarped)
            .put("scale_factor", dto.coordinateSpace.scaleFactor.toDouble()))
        .put("supported_tools", JSONArray(dto.supportedTools.map(BrushToolKind::wireValue)))
        .put("recommended_background_hex", dto.recommendedBackgroundHex)

    private fun JSONObject.getStrings(key: String): List<String> {
        val array = getJSONArray(key)
        return List(array.length(), array::getString)
    }

    private fun decodeImageFormat(value: String): ImageFormat =
        wireEnum(value, ImageFormat.entries, ImageFormat::wireValue)

    private fun <E : Enum<E>> wireEnum(value: String, entries: List<E>, wireValue: (E) -> String): E =
        entries.firstOrNull { wireValue(it) == value } ?: throw JSONException("Unknown gateway enum value.")
}
