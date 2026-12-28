package com.papereraser.android.feature.auth

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Visibility
import androidx.compose.material.icons.filled.VisibilityOff
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalSoftwareKeyboardController
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.unit.dp
import com.papereraser.android.feature.workspace.PortraitWorkspaceIntent
import com.papereraser.android.feature.workspace.PortraitWorkspaceIntent.*
import com.papereraser.android.feature.workspace.PortraitWorkspaceUiState

@Composable
fun LoginScreen(
    gatewayBaseUrl: String,
    state: PortraitWorkspaceUiState,
    send: (PortraitWorkspaceIntent) -> Unit,
    openSettings: () -> Unit,
) = key(gatewayBaseUrl) {
    LoginForm(gatewayBaseUrl, state, send, openSettings)
}

@Composable
private fun LoginForm(
    gatewayBaseUrl: String,
    state: PortraitWorkspaceUiState,
    send: (PortraitWorkspaceIntent) -> Unit,
    openSettings: () -> Unit,
) {
    var admin by remember { mutableStateOf(false) }
    var invite by remember { mutableStateOf("") }
    var username by remember { mutableStateOf("") }
    var passcode by remember { mutableStateOf("") }
    var showPasscode by remember { mutableStateOf(false) }
    val keyboard = LocalSoftwareKeyboardController.current
    val enabled = !state.isSubmittingAuth
    val canSubmit = enabled && if (admin) username.isNotBlank() && passcode.isNotEmpty() else invite.isNotBlank()

    fun submit() {
        if (!canSubmit) return
        keyboard?.hide()
        send(if (admin) LoginWithPassword(username, passcode) else LoginWithInviteCode(invite))
    }

    Column(
        Modifier.fillMaxSize().imePadding().padding(horizontal = 24.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Column(
            Modifier.weight(1f).widthIn(max = 480.dp).fillMaxWidth().verticalScroll(rememberScrollState())
                .padding(top = 48.dp, bottom = 16.dp),
            verticalArrangement = Arrangement.spacedBy(16.dp),
        ) {
            Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Text("Paper Eraser", style = MaterialTheme.typography.headlineLarge)
                Text("拍卷擦除 · 内测登录", color = MaterialTheme.colorScheme.onSurfaceVariant)
            }

            if (gatewayBaseUrl.trim().startsWith("http://", ignoreCase = true)) {
                Surface(
                    Modifier.fillMaxWidth(),
                    shape = MaterialTheme.shapes.medium,
                    color = MaterialTheme.colorScheme.tertiaryContainer,
                    contentColor = MaterialTheme.colorScheme.onTertiaryContainer,
                ) {
                    Text("当前使用 HTTP 明文连接，仅用于 ICP 备案前内测。请勿复用个人密码。", Modifier.padding(12.dp))
                }
            }

            TabRow(selectedTabIndex = if (admin) 1 else 0) {
                Tab(selected = !admin, enabled = enabled, onClick = {
                    admin = false
                    passcode = ""
                    showPasscode = false
                    send(ClearAuthError)
                }, text = { Text("邀请码登录") })
                Tab(selected = admin, enabled = enabled, onClick = {
                    admin = true
                    invite = ""
                    send(ClearAuthError)
                }, text = { Text("管理员登录") })
            }

            if (admin) {
                OutlinedTextField(username, {
                    username = it
                    send(ClearAuthError)
                }, Modifier.fillMaxWidth(), enabled = enabled, singleLine = true,
                    label = { Text("用户名") }, keyboardOptions = KeyboardOptions(imeAction = ImeAction.Next))
                OutlinedTextField(passcode, {
                    passcode = it
                    send(ClearAuthError)
                }, Modifier.fillMaxWidth(), enabled = enabled, singleLine = true, label = { Text("密码") },
                    visualTransformation = if (showPasscode) VisualTransformation.None else PasswordVisualTransformation(),
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password, imeAction = ImeAction.Done),
                    keyboardActions = KeyboardActions(onDone = { submit() }),
                    trailingIcon = {
                        IconButton({ showPasscode = !showPasscode }, enabled = enabled) {
                            Icon(if (showPasscode) Icons.Default.VisibilityOff else Icons.Default.Visibility,
                                if (showPasscode) "隐藏密码" else "显示密码")
                        }
                    })
            } else {
                OutlinedTextField(invite, {
                    invite = it
                    send(ClearAuthError)
                }, Modifier.fillMaxWidth(), enabled = enabled, singleLine = true, label = { Text("邀请码") },
                    visualTransformation = PasswordVisualTransformation(),
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password, imeAction = ImeAction.Done),
                    keyboardActions = KeyboardActions(onDone = { submit() }))
            }

            state.authErrorMessage?.let { message ->
                Surface(
                    Modifier.fillMaxWidth().semantics { liveRegion = LiveRegionMode.Polite },
                    shape = MaterialTheme.shapes.medium,
                    color = MaterialTheme.colorScheme.errorContainer,
                    contentColor = MaterialTheme.colorScheme.onErrorContainer,
                ) {
                    Text(message, Modifier.padding(12.dp))
                }
            }

            Button(::submit, Modifier.fillMaxWidth().heightIn(min = 48.dp), enabled = canSubmit) {
                if (state.isSubmittingAuth) {
                    CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
                    Spacer(Modifier.width(8.dp))
                }
                Text(if (state.isSubmittingAuth) "正在登录…" else if (admin) "登录" else "进入使用")
            }
        }
        TextButton(openSettings, enabled = enabled, modifier = Modifier.padding(bottom = 8.dp)) {
            Text("服务器设置", color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}
