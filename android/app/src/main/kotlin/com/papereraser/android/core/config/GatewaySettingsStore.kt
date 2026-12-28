package com.papereraser.android.core.config

import android.content.Context

class GatewaySettings(
    gatewayBaseUrl: String = DEFAULT_GATEWAY_BASE_URL,
    headerValue: String? = null,
) {
    val endpoint = GatewayEndpointConfig(gatewayBaseUrl)
    val gatewayBaseUrl: String get() = endpoint.gatewayBaseUrl
    val headerValue: String? = normalizeGatewayHeader(headerValue)

    companion object {
        const val DEFAULT_GATEWAY_BASE_URL = "http://10.0.2.2:8000"
    }
}

interface GatewaySettingsStore {
    fun load(): GatewaySettings
    fun save(settings: GatewaySettings)
}

class SharedPreferencesGatewaySettingsStore(context: Context) : GatewaySettingsStore {
    private val preferences = context.applicationContext.getSharedPreferences(
        "paper_eraser_gateway",
        Context.MODE_PRIVATE,
    )

    override fun load(): GatewaySettings = GatewaySettings(
        gatewayBaseUrl = preferences.getString("gateway_base_url", null)
            ?: GatewaySettings.DEFAULT_GATEWAY_BASE_URL,
        headerValue = preferences.getString("gateway_header_value", null),
    )

    override fun save(settings: GatewaySettings) {
        preferences.edit()
            .putString("gateway_base_url", settings.gatewayBaseUrl)
            .putString("gateway_header_value", settings.headerValue)
            .apply()
    }
}

internal fun normalizeGatewayHeader(value: String?): String? {
    val trimmed = value?.trim()?.takeIf(String::isNotEmpty)
    require(trimmed.orEmpty().all { it in ' '..'~' }) {
        "The gateway credential contains unsupported characters."
    }
    return trimmed
}
