package com.papereraser.android

import android.os.Bundle
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.BackHandler
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.viewModels
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalLayoutDirection
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.papereraser.android.core.config.*
import com.papereraser.android.core.imaging.*
import com.papereraser.android.core.network.OkHttpEraseGatewayApi
import com.papereraser.android.feature.auth.LoginScreen
import com.papereraser.android.feature.capture.CaptureScreen
import com.papereraser.android.feature.crop.CropScreen
import com.papereraser.android.feature.editor.*
import com.papereraser.android.feature.settings.GatewaySettingsSheet
import com.papereraser.android.feature.workspace.*
import com.papereraser.android.feature.workspace.PortraitWorkspaceIntent.*
import com.papereraser.android.feature.workspace.PortraitWorkspacePhase.*

class MainActivity : ComponentActivity() {
    private val store by lazy { SharedPreferencesGatewaySettingsStore(applicationContext) }
    private val workspace by viewModels<PortraitWorkspaceViewModel> {
        PortraitWorkspaceViewModel.factory {
            PortraitWorkspaceViewModel(
                OkHttpEraseGatewayApi(store.load()), AndroidPreUploadImagePreparer(applicationContext),
                AndroidFallbackLayerComposer(), DefaultManualFallbackCanvasEngine(),
                authStore = SharedPreferencesAuthSessionStore(applicationContext, store), store = store,
                discardCapture = CaptureCache(applicationContext.cacheDir)::discard,
            )
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        workspace.exportPort = AndroidPaperExportPort(this)
        setContent {
            MaterialTheme(colorScheme = lightColorScheme(
                primary = Color(0xff00695c), primaryContainer = Color(0xffa3f2df),
                onPrimaryContainer = Color(0xff00382e), secondaryContainer = Color(0xffc7ede4),
                surface = Color(0xfff8faf9), surfaceContainerHighest = Color(0xffdce5e3),
            )) {
                Surface(Modifier.fillMaxSize()) { Workspace(workspace, store) }
            }
        }
    }

    override fun onDestroy() {
        workspace.exportPort = null
        super.onDestroy()
    }
}

@Composable
private fun Workspace(vm: PortraitWorkspaceViewModel, store: GatewaySettingsStore) {
    val state by vm.state.collectAsStateWithLifecycle()
    val context = LocalContext.current
    val send = remember(vm) { vm::dispatch }
    var settings by remember { mutableStateOf(false) }
    val padding = WindowInsets.safeDrawing.asPaddingValues()
    val direction = LocalLayoutDirection.current
    val insets = SafeAreaInsetsDp(padding.calculateTopPadding().value, padding.calculateBottomPadding().value,
        padding.calculateStartPadding(direction).value, padding.calculateEndPadding(direction).value)
    LaunchedEffect(insets) { send(UpdateSafeAreaInsets(insets)) }
    LaunchedEffect(state.phase == LOGIN) { if (state.phase == LOGIN) settings = false }
    LifecycleEventEffect(Lifecycle.Event.ON_PAUSE) { send(OnAppBackgrounded) }
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { send(OnAppResumed) }
    LaunchedEffect(vm) {
        vm.effects.collect { effect ->
            val text = when (effect) {
                is PortraitWorkspaceEffect.ExportCompleted -> when (val result = effect.outcome) {
                    is ExportOutcome.Failed -> result.reason
                    is ExportOutcome.SavedToGallery -> "已保存到相册"
                    is ExportOutcome.PrintJobSubmitted -> "已提交打印任务"
                    ExportOutcome.SharedViaSystemSheet -> return@collect
                }
                is PortraitWorkspaceEffect.ShowTransientBanner -> effect.message
                else -> return@collect
            }
            Toast.makeText(context, text, Toast.LENGTH_SHORT).show()
        }
    }
    BackHandler(state.phase != CAPTURE_GUIDE && state.phase != LOGIN && !settings) { send(ReturnToCapture) }
    Box(Modifier.fillMaxSize().padding(padding).consumeWindowInsets(padding), contentAlignment = Alignment.Center) {
        when (state.phase) {
            LOGIN -> LoginScreen(state.gatewayBaseUrl, state, send) { settings = true }
            CAPTURE_GUIDE -> CaptureScreen(state, send) { settings = true }
            CROP_ROTATE_REVIEW -> CropScreen(checkNotNull(state.pendingCropReview), send)
            FALLBACK_EDITING -> EditorScreen(state, vm.composer as AndroidFallbackLayerComposer, send) { settings = true }
            ERROR -> Column(Modifier.padding(20.dp), horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.spacedBy(12.dp)) {
                Text("处理失败", style = MaterialTheme.typography.headlineSmall)
                Text(state.error?.message.orEmpty())
                Button({ send(RetryLastFailedTask) }) { Text("重试") }
                OutlinedButton({ state.lastCapturedImageRef?.let { send(BeginCropReview(it)) } }) { Text("裁剪后重试") }
                TextButton({ settings = true }) { Text("网关设置") }
                TextButton({ send(ReturnToCapture) }) { Text("返回拍照") }
            }
            else -> Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(16.dp)) {
                CircularProgressIndicator()
                Text(when (state.phase) {
                    PRE_COMPRESSING -> "正在转正并压缩图片…"
                    UPLOADING -> "正在上传试卷…"
                    ERASING -> "正在擦除手写并加载结果…"
                    RECOVERING_TASK -> "正在恢复任务…"
                    EXPORTING -> "正在导出试卷…"
                    else -> ""
                })
                if (state.phase == PRE_COMPRESSING) {
                    TextButton({ state.lastCapturedImageRef?.let { send(BeginCropReview(it)) } }) { Text("调整裁剪或旋转") }
                }
                TextButton({ send(ReturnToCapture) }) { Text("返回拍照") }
            }
        }
    }
    if (settings) GatewaySettingsSheet(remember { store.load() }, {
        vm.saveSettings(it)
        settings = false
    }) { settings = false }
}
