package com.papereraser.android.feature.settings

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import com.papereraser.android.core.config.GatewaySettings
import com.papereraser.android.core.network.*
import kotlinx.coroutines.launch

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun GatewaySettingsSheet(initial: GatewaySettings, save: (GatewaySettings) -> Unit, dismiss: () -> Unit) {
    var url by remember { mutableStateOf(initial.gatewayBaseUrl) }
    var header by remember { mutableStateOf(initial.headerValue.orEmpty()) }
    var status by remember { mutableStateOf("") }
    var testing by remember { mutableStateOf(false) }
    var advanced by remember { mutableStateOf(initial.headerValue != null) }
    val scope = rememberCoroutineScope()
    fun settings() = runCatching { GatewaySettings(url.trim(), header) }.getOrElse {
        status = "请检查网关地址和令牌格式"
        null
    }
    ModalBottomSheet(dismiss, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(Modifier.fillMaxWidth().imePadding().verticalScroll(rememberScrollState()).padding(20.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp)) {
            Text("服务器设置", style = MaterialTheme.typography.headlineSmall)
            Text("默认服务器为 ${GatewaySettings.DEFAULT_GATEWAY_BASE_URL}",
                style = MaterialTheme.typography.bodyMedium)
            OutlinedTextField(url, {
                if (url == initial.gatewayBaseUrl && it != url) header = ""
                url = it
                status = ""
            }, Modifier.fillMaxWidth(), enabled = !testing, singleLine = true, label = { Text("网关地址") },
                placeholder = { Text(GatewaySettings.DEFAULT_GATEWAY_BASE_URL) },
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri))
            TextButton({ advanced = !advanced }) { Text(if (advanced) "收起高级设置" else "高级设置") }
            if (advanced) {
                OutlinedTextField(header, { header = it }, Modifier.fillMaxWidth(), singleLine = true,
                    label = { Text("运维令牌（可选）") }, visualTransformation = PasswordVisualTransformation(),
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password))
            }
            if (url.startsWith("http:", true)) Text("HTTP 会明文传输登录信息和图片，仅用于可信测试环境。")
            Text("/api/v1/health · ${status.ifEmpty { "仅检查服务状态，不验证令牌" }}")
            Row(Modifier.fillMaxWidth(), Arrangement.SpaceBetween) {
                OutlinedButton(enabled = !testing, onClick = {
                    val config = settings() ?: return@OutlinedButton
                    testing = true
                    status = "检查中…"
                    scope.launch {
                        status = when (val result = OkHttpEraseGatewayApi(config).checkHealth()) {
                            is GatewayResult.Success -> result.data.status
                            is GatewayResult.Failure -> "连接失败 · ${result.error.code}"
                        }
                        testing = false
                    }
                }) { Text("测试连接") }
                Button(enabled = !testing, onClick = { settings()?.let(save) }) { Text("保存") }
            }
        }
    }
}
