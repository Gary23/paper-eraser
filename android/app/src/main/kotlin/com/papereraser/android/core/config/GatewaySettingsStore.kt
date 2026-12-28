package com.papereraser.android.core.config

import android.content.Context
import com.papereraser.android.core.model.AuthRole
import com.papereraser.android.core.model.AuthUserDto

class GatewaySettings(
    gatewayBaseUrl: String = DEFAULT_GATEWAY_BASE_URL,
    headerValue: String? = null,
) {
    val endpoint = GatewayEndpointConfig(gatewayBaseUrl)
    val gatewayBaseUrl: String get() = endpoint.normalizedGatewayBaseUrl
    val headerValue: String? = normalizeGatewayHeader(headerValue)

    fun withoutOperatorCredential(): GatewaySettings = GatewaySettings(gatewayBaseUrl)

    companion object {
        const val DEFAULT_GATEWAY_BASE_URL = "https://falimora.cn/paper-eraser"
        private val LEGACY_PRE_ICP_URLS = setOf(
            "http://47.105.114.38/paper-eraser",
            "http://47.105.114.38:80/paper-eraser",
        )

        internal fun migrateLegacyBaseUrl(storedUrl: String?): String? {
            val normalized = storedUrl?.trim()?.trimEnd('/')?.lowercase() ?: return null
            return if (normalized in LEGACY_PRE_ICP_URLS) DEFAULT_GATEWAY_BASE_URL else storedUrl
        }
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

    override fun load(): GatewaySettings {
        val rawUrl = preferences.getString("gateway_base_url", null)
        val migratedUrl = GatewaySettings.migrateLegacyBaseUrl(rawUrl)
        if (migratedUrl != null && migratedUrl != rawUrl) {
            preferences.edit().putString("gateway_base_url", migratedUrl).apply()
        }
        return GatewaySettings(
            gatewayBaseUrl = migratedUrl ?: GatewaySettings.DEFAULT_GATEWAY_BASE_URL,
            headerValue = preferences.getString("gateway_header_value", null),
        )
    }

    override fun save(settings: GatewaySettings) {
        preferences.edit()
            .putString("gateway_base_url", settings.gatewayBaseUrl)
            .putString("gateway_header_value", settings.headerValue)
            .apply()
    }
}

data class PersistedAuthSession(
    val bearerToken: String,
    val expiresAtEpochS: Long,
    val user: AuthUserDto,
) {
    fun isExpired(nowEpochSeconds: Long): Boolean = expiresAtEpochS <= nowEpochSeconds

    override fun toString(): String =
        "PersistedAuthSession(expiresAtEpochS=$expiresAtEpochS, user=$user)"
}

interface AuthSessionStore {
    fun load(): PersistedAuthSession?
    fun save(session: PersistedAuthSession)
    fun clear()
}

class SharedPreferencesAuthSessionStore(
    context: Context,
    private val gatewaySettings: GatewaySettingsStore = SharedPreferencesGatewaySettingsStore(context),
) : AuthSessionStore {
    private val preferences = context.applicationContext.getSharedPreferences(
        "paper_eraser_auth",
        Context.MODE_PRIVATE,
    )

    override fun load(): PersistedAuthSession? {
        if (preferences.getString("api_base", null) != gatewaySettings.load().endpoint.normalizedApiBaseUrl) {
            clear()
            return null
        }
        val bearer = preferences.getString("bearer", null) ?: return null
        val id = preferences.getString("user_id", null) ?: return null
        val username = preferences.getString("username", null) ?: return null
        val role = AuthRole.entries.find { it.wireValue == preferences.getString("role", null) } ?: return null
        return PersistedAuthSession(
            bearer,
            preferences.getLong("expires_at_epoch_s", 0L),
            AuthUserDto(id, username, role, preferences.getBoolean("is_active", false)),
        )
    }

    override fun save(session: PersistedAuthSession) {
        preferences.edit()
            .putString("api_base", gatewaySettings.load().endpoint.normalizedApiBaseUrl)
            .putString("bearer", session.bearerToken)
            .putLong("expires_at_epoch_s", session.expiresAtEpochS)
            .putString("user_id", session.user.id)
            .putString("username", session.user.username)
            .putString("role", session.user.role.wireValue)
            .putBoolean("is_active", session.user.isActive)
            .apply()
    }

    override fun clear() {
        preferences.edit().clear().apply()
    }
}

internal fun normalizeGatewayHeader(value: String?): String? {
    val trimmed = value?.trim()?.takeIf(String::isNotEmpty)
    require(trimmed.orEmpty().all { it in ' '..'~' }) {
        "The gateway credential contains unsupported characters."
    }
    return trimmed
}
