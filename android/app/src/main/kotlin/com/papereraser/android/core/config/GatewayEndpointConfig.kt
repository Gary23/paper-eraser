package com.papereraser.android.core.config

/**
 * Backend HTTP Gateway endpoint configuration for the Android client.
 *
 * SECURITY RED LINE (AGENTS.md & docs/kb/03-textin-api-and-security.md):
 *  - Android APKs MUST NEVER embed `TEXTIN_APP_ID` or `TEXTIN_SECRET_CODE`.
 *  - Android clients MUST NEVER connect directly to `api.textin.com`.
 *  - All erasure traffic is routed exclusively through the Paper Eraser backend gateway.
 */
data class GatewayEndpointConfig(
    /** Base URL of the Paper Eraser backend gateway (e.g. `https://api.example.com`). */
    val gatewayBaseUrl: String,
    val apiPrefix: String = "/api/v1",
    val connectTimeoutMs: Long = 15_000L,
    /** Must accommodate backend preprocess + TextIn latency (recommended 30s~60s). */
    val readTimeoutMs: Long = 60_000L,
    val writeTimeoutMs: Long = 30_000L,
) {
    init {
        val normalized = gatewayBaseUrl.trim().lowercase()
        require(!normalized.contains("api.textin.com")) {
            "Security violation: Android client must never target TextIn directly; " +
                "configure the Paper Eraser backend proxy gateway URL instead."
        }
    }

    val normalizedApiBaseUrl: String
        get() {
            val base = gatewayBaseUrl.trim().trimEnd('/')
            val prefix = "/" + apiPrefix.trim('/')
            return "$base$prefix"
        }

    fun resolveArtifactUrl(artifactUrlOrPath: String): String {
        val trimmed = artifactUrlOrPath.trim()
        if (trimmed.startsWith("http://") || trimmed.startsWith("https://")) {
            return trimmed
        }
        val base = gatewayBaseUrl.trim().trimEnd('/')
        val path = "/" + trimmed.trimStart('/')
        return "$base$path"
    }
}
