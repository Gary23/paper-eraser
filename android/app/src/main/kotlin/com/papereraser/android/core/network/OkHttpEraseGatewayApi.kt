package com.papereraser.android.core.network

import com.papereraser.android.core.config.GatewayEndpointConfig
import com.papereraser.android.core.config.GatewaySettings
import com.papereraser.android.core.config.normalizeGatewayHeader
import com.papereraser.android.core.config.validateGatewayTarget
import com.papereraser.android.core.model.ApiErrorDto
import com.papereraser.android.core.model.AuthSessionDto
import com.papereraser.android.core.model.AuthUserDto
import com.papereraser.android.core.model.EraseResponseDto
import com.papereraser.android.core.model.HealthStatusDto
import com.papereraser.android.core.model.InviteLoginRequestDto
import com.papereraser.android.core.model.LoginRequestDto
import java.io.IOException
import java.util.concurrent.TimeUnit.MILLISECONDS
import kotlin.coroutines.resume
import kotlinx.coroutines.suspendCancellableCoroutine
import okhttp3.Call
import okhttp3.Callback
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.Interceptor
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MultipartBody
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import okhttp3.ResponseBody
import okio.Buffer
import org.json.JSONException

class OkHttpEraseGatewayApi(
    private val endpoint: GatewayEndpointConfig,
    headerValue: String? = null,
    bearerToken: String? = null,
) : EraseGatewayApi {
    constructor(settings: GatewaySettings) : this(settings.endpoint, settings.headerValue)

    private val apiBase = endpoint.normalizedApiBaseUrl.toHttpUrl()
    private val apiBasePath = apiBase.encodedPath.trimEnd('/') + "/"
    private val credential = normalizeGatewayHeader(headerValue)
    private val sessionBearer = normalizeGatewayHeader(bearerToken)
    private val healthUrl = apiBase.newBuilder().addPathSegment("health").build()

    /** Reuse this client to load artifacts with the same origin and redirect checks. */
    private class UploadListener(val notifyUploaded: () -> Unit) : okhttp3.EventListener() {
        override fun requestBodyEnd(call: Call, byteCount: Long) = notifyUploaded()
    }

    val client: OkHttpClient = OkHttpClient.Builder()
        .eventListenerFactory { it.request().tag(UploadListener::class.java) ?: okhttp3.EventListener.NONE }
        .connectTimeout(endpoint.connectTimeoutMs, MILLISECONDS)
        .readTimeout(endpoint.readTimeoutMs, MILLISECONDS)
        .writeTimeout(endpoint.writeTimeoutMs, MILLISECONDS)
        .followRedirects(false)
        .retryOnConnectionFailure(false)
        .addInterceptor(::sendWithGatewayHeader)
        .build()

    override suspend fun checkHealth(): GatewayResult<HealthStatusDto> =
        execute(Request.Builder().url(healthUrl).build()) { GatewayJsonCodec.decodeHealthStatus(it.jsonText()) }

    override fun withSessionBearer(bearerToken: String?): EraseGatewayApi =
        if (bearerToken == sessionBearer) this else OkHttpEraseGatewayApi(endpoint, credential, bearerToken)

    override suspend fun loginWithPassword(request: LoginRequestDto): GatewayResult<AuthSessionDto> =
        postLogin("login", GatewayJsonCodec.encodeLoginRequest(request))

    override suspend fun loginWithInviteCode(request: InviteLoginRequestDto): GatewayResult<AuthSessionDto> =
        postLogin("invite", GatewayJsonCodec.encodeInviteLoginRequest(request))

    private suspend fun postLogin(path: String, json: String): GatewayResult<AuthSessionDto> =
        execute(Request.Builder().url(authUrl(path)).post(json.toRequestBody(JSON)).build()) {
            GatewayJsonCodec.decodeAuthSession(it.jsonText())
        }

    override suspend fun fetchCurrentUser(): GatewayResult<AuthUserDto> =
        execute(Request.Builder().url(authUrl("me")).build()) { GatewayJsonCodec.decodeAuthUser(it.jsonText()) }

    override suspend fun logout(): GatewayResult<Unit> =
        execute(Request.Builder().url(authUrl("logout")).post(ByteArray(0).toRequestBody()).build()) {}

    private fun authUrl(path: String) = apiBase.newBuilder().addPathSegment("auth").addPathSegment(path).build()

    override suspend fun submitErase(request: SubmitEraseRequest) = submitErase(request) {}

    override suspend fun submitErase(
        request: SubmitEraseRequest, onUploaded: () -> Unit,
    ): GatewayResult<EraseResponseDto> {
        val options = request.preprocessOptions
        val payload = request.payload
        val form = MultipartBody.Builder().setType(MultipartBody.FORM)
            .addFormDataPart("file", payload.filename, payload.bytes.toRequestBody(payload.format.mimeType.toMediaType()))
            .addFormDataPart("mode", request.mode.wireValue)
            .addFormDataPart("auto_orient", options.autoOrient.toString())
            .addFormDataPart("auto_crop_dewarp", options.autoCropDewarp.toString())
            .addFormDataPart("normalize_size", options.normalizeSize.toString())
        request.clientTaskId?.let { form.addFormDataPart("task_id", it) }
        options.maxLongEdgePx?.let { form.addFormDataPart("max_long_edge_px", it.toString()) }
        options.manualRotationDegrees?.let { form.addFormDataPart("manual_rotation_degrees", it.toString()) }
        options.manualCropRect?.let { form.addFormDataPart("manual_crop_rect", GatewayJsonCodec.encode(it)) }
        val url = apiBase.newBuilder().addPathSegment("erase").build()
        return execute(Request.Builder().url(url).tag(UploadListener::class.java, UploadListener(onUploaded)).post(form.build()).build()) {
            GatewayJsonCodec.decodeEraseResponse(it.jsonText())
        }
    }

    override suspend fun getTaskResult(taskId: String): GatewayResult<EraseResponseDto> {
        if (!TASK_ID.matches(taskId)) return failure("INVALID_TASK_ID", "Invalid task ID.")
        val url = apiBase.newBuilder().addPathSegment("tasks").addPathSegment(taskId).build()
        return execute(Request.Builder().url(url).build()) { GatewayJsonCodec.decodeEraseResponse(it.jsonText()) }
    }

    override suspend fun downloadArtifact(artifactUrl: String): GatewayResult<ByteArray> {
        val url = try {
            endpoint.resolveArtifactUrl(artifactUrl)
        } catch (_: IllegalArgumentException) {
            return failure("INVALID_ARTIFACT_URL", "Invalid artifact URL.")
        }
        return execute(Request.Builder().url(url).build(), maxBytes = MAX_ARTIFACT_BYTES) { it }
    }

    private fun sendWithGatewayHeader(chain: Interceptor.Chain): Response {
        var request = chain.request()
        var withinGateway = true
        repeat(MAX_REDIRECTS + 1) { attempt ->
            val url = request.url
            try {
                validateGatewayTarget(url)
            } catch (_: IllegalArgumentException) {
                throw IOException("Invalid gateway request URL.")
            }
            val builder = request.newBuilder().removeHeader(GATEWAY_HEADER).removeHeader(AUTHORIZATION)
            // A redirected request cannot regain credentials after leaving the gateway.
            withinGateway = withinGateway && url.sameOrigin(apiBase) && url.encodedPath.startsWith(apiBasePath)
            if (withinGateway && PROTECTED_ROUTE.matches(url.encodedPath.removePrefix(apiBasePath))) {
                when {
                    sessionBearer != null -> builder.header(AUTHORIZATION, "Bearer $sessionBearer")
                    credential != null -> builder.header(GATEWAY_HEADER, credential)
                }
            }
            val response = chain.proceed(builder.build())
            val location = response.header("Location")
            if (request.method != "GET" || response.code !in REDIRECT_CODES || location == null) return response
            val nextUrl = url.resolve(location) ?: return response
            response.close()
            if (attempt == MAX_REDIRECTS) throw IOException("Too many gateway redirects.")
            request = request.newBuilder().url(nextUrl).build()
        }
        error("Redirect limit must be reached.")
    }

    private suspend fun <T> execute(
        request: Request,
        maxBytes: Long = MAX_JSON_BYTES,
        decodeBody: (ByteArray) -> T,
    ): GatewayResult<T> = suspendCancellableCoroutine { continuation ->
        val call = client.newCall(request)
        continuation.invokeOnCancellation { call.cancel() }
        call.enqueue(object : Callback {
            override fun onFailure(call: Call, e: IOException) {
                continuation.resume(failure("NETWORK_ERROR", "Could not reach the gateway.", retryable = true))
            }

            override fun onResponse(call: Call, response: Response) {
                val result = response.use {
                    try {
                        val body = it.body
                        when {
                            !it.isSuccessful -> decodeError(it.code, body)
                            body == null -> failure("INVALID_RESPONSE", "Empty gateway response.", it.code)
                            else -> GatewayResult.Success(decodeBody(readBoundedBytes(body, maxBytes)))
                        }
                    } catch (_: ResponseTooLarge) {
                        if (it.isSuccessful && maxBytes == MAX_ARTIFACT_BYTES) {
                            failure("IMAGE_TOO_LARGE", "Gateway artifact exceeds the download limit.", it.code)
                        } else {
                            failure("PROVIDER_RESPONSE_INVALID", "Gateway JSON exceeds the response limit.", it.code)
                        }
                    } catch (_: JSONException) {
                        failure("INVALID_RESPONSE", "Invalid gateway response.", it.code)
                    } catch (_: IOException) {
                        if (it.isSuccessful) failure("NETWORK_ERROR", "Could not read the gateway response.", retryable = true)
                        else httpFailure(it.code)
                    }
                }
                continuation.resume(result)
            }
        })
    }

    private fun decodeError(status: Int, body: ResponseBody?): GatewayResult.Failure {
        if (body != null) {
            try {
                return GatewayResult.Failure(GatewayJsonCodec.decodeApiError(readBoundedBytes(body, MAX_JSON_BYTES).jsonText()), status)
            } catch (_: JSONException) {
                // A reverse proxy may supply a non-JSON error page.
            }
        }
        return httpFailure(status)
    }

    private class ResponseTooLarge : IOException()

    private fun readBoundedBytes(body: ResponseBody, maxBytes: Long): ByteArray {
        if (body.contentLength() > maxBytes) throw ResponseTooLarge()
        val source = body.source()
        val buffer = Buffer()
        while (buffer.size < maxBytes) {
            val chunk = minOf(8192L, maxBytes - buffer.size)
            if (source.read(buffer, chunk) == -1L) return buffer.readByteArray()
        }
        if (!source.exhausted()) throw ResponseTooLarge()
        return buffer.readByteArray()
    }

    private fun ByteArray.jsonText() = decodeToString().removePrefix("\uFEFF")

    private fun httpFailure(status: Int) =
        failure("HTTP_$status", "Gateway request failed (HTTP $status).", status, retryable = status in 500..599)

    private fun failure(code: String, message: String, status: Int? = null, retryable: Boolean = false) =
        GatewayResult.Failure(ApiErrorDto(code, message, retryable), status)

    private fun HttpUrl.sameOrigin(other: HttpUrl): Boolean =
        scheme == other.scheme && host == other.host && port == other.port

    private companion object {
        const val AUTHORIZATION = "Authorization"
        const val GATEWAY_HEADER = "X-Paper-Eraser-Token"
        val JSON = "application/json".toMediaType()
        const val MAX_REDIRECTS = 5
        const val MAX_JSON_BYTES = 2L * 1024 * 1024
        const val MAX_ARTIFACT_BYTES = 24L * 1024 * 1024
        val REDIRECT_CODES = setOf(301, 302, 303, 307, 308)
        val PROTECTED_ROUTE = Regex("erase|(?:tasks|artifacts)/[A-Za-z0-9_-]+|auth/(?:me|logout)")
        val TASK_ID = Regex("[A-Za-z0-9_-]{1,64}")
    }
}
