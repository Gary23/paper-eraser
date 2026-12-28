package com.papereraser.android.core.config

import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull

/** Paper Eraser gateway URL, including any deployment subpath. */
data class GatewayEndpointConfig(
    val gatewayBaseUrl: String,
    val apiPrefix: String = "/api/v1",
    val connectTimeoutMs: Long = 15_000L,
    val readTimeoutMs: Long = 60_000L,
    val writeTimeoutMs: Long = 30_000L,
) {
    private val baseUrl = requireNotNull(gatewayBaseUrl.trim().toHttpUrlOrNull()) {
        "The gateway base URL must be an HTTP or HTTPS URL."
    }.also {
        validateGatewayTarget(it)
        require(it.query == null && it.fragment == null) {
            "The gateway base URL cannot include a query or fragment."
        }
    }

    private val prefix = "/" + apiPrefix.trim('/')
    val normalizedGatewayBaseUrl: String = baseUrl.toString().trimEnd('/')
    val normalizedApiBaseUrl: String = normalizedGatewayBaseUrl + prefix

    fun resolveArtifactUrl(artifactUrlOrPath: String): String {
        val path = artifactUrlOrPath.trim()
        require(path.isNotEmpty()) { "The artifact URL is empty." }
        val candidate = if (path.removePrefix("/").startsWith(prefix.removePrefix("/") + "/")) {
            // The backend can emit an API-rooted path without the deployment subpath.
            baseUrl.toString().trimEnd('/') + "/" + path.trimStart('/')
        } else {
            val directory = (baseUrl.toString().trimEnd('/') + "/").toHttpUrl()
            requireNotNull(directory.resolve(path)) { "Invalid artifact URL." }.toString()
        }
        return candidate.toHttpUrl().also(::validateGatewayTarget).toString()
    }
}

/** Validate canonical URLs, including hosts normalized from encoded input. */
internal fun validateGatewayTarget(url: HttpUrl) {
    val normalized = url.host
    require(!normalized.contains("api.textin.com")) {
        "Configure the Paper Eraser backend proxy gateway URL."
    }
    require(url.username.isEmpty() && url.password.isEmpty()) {
        "Gateway URLs cannot contain credentials."
    }
}
