package com.papereraser.android

import android.os.Bundle
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.BackHandler
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.viewModels
import androidx.compose.foundation.layout.*
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Bookmarks
import androidx.compose.material.icons.filled.DocumentScanner
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalLayoutDirection
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.lifecycleScope
import com.papereraser.android.core.config.*
import com.papereraser.android.core.imaging.*
import com.papereraser.android.core.network.OkHttpEraseGatewayApi
import com.papereraser.android.feature.auth.LoginScreen
import com.papereraser.android.feature.capture.CaptureScreen
import com.papereraser.android.feature.crop.CropScreen
import com.papereraser.android.feature.editor.*
import com.papereraser.android.feature.mistakes.*
import com.papereraser.android.feature.settings.GatewaySettingsSheet
import com.papereraser.android.feature.workspace.*
import com.papereraser.android.feature.workspace.PortraitWorkspaceIntent.*
import com.papereraser.android.feature.workspace.PortraitWorkspacePhase.*
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.launch

class MainActivity : ComponentActivity() {
    private val mistakes by viewModels<MistakeBookViewModel>()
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
        val exportPort = AndroidPaperExportPort(this)
        workspace.exportPort = exportPort
        mistakes.paperExportPort = exportPort
        mistakes.pdfExportPort = exportPort
        lifecycleScope.launch {
            workspace.state.map { it.currentUser?.id }.distinctUntilChanged()
                .combine(workspace.activeGateway) { _, _ -> Unit }
                .collect {
                    val userId = workspace.currentState.currentUser?.id
                    val gateway = workspace.activeGateway.value
                    mistakes.bindGateway(gateway, userId)
                    mistakes.onUnauthorized = {
                        if (workspace.activeGateway.value === gateway && workspace.currentState.currentUser?.id == userId) {
                            workspace.handleExternalUnauthorized()
                        }
                    }
                }
        }
        setContent {
            MaterialTheme(colorScheme = lightColorScheme(
                primary = Color(0xff00695c), primaryContainer = Color(0xffa3f2df),
                onPrimaryContainer = Color(0xff00382e), secondaryContainer = Color(0xffc7ede4),
                surface = Color(0xfff8faf9), surfaceContainerHighest = Color(0xffdce5e3),
            )) {
                Surface(Modifier.fillMaxSize()) { Workspace(workspace, mistakes, store) }
            }
        }
    }

    override fun onDestroy() {
        workspace.exportPort = null
        mistakes.paperExportPort = null
        mistakes.pdfExportPort = null
        mistakes.onUnauthorized = null
        super.onDestroy()
    }
}

private enum class AppRootTab { ERASE, MISTAKES }

@Composable
private fun Workspace(vm: PortraitWorkspaceViewModel, mistakeVm: MistakeBookViewModel, store: GatewaySettingsStore) {
    val state by vm.state.collectAsStateWithLifecycle()
    val book by mistakeVm.state.collectAsStateWithLifecycle()
    val gateway by vm.activeGateway.collectAsStateWithLifecycle()
    val userId = state.currentUser?.id
    val bookReady = userId != null && mistakeVm.isBoundTo(gateway, userId)
    var tab by rememberSaveable(gateway, userId) { mutableStateOf(AppRootTab.ERASE) }
    val snackbar = remember(gateway, userId) { SnackbarHostState() }
    val context = LocalContext.current
    val send = remember(vm) { vm::dispatch }
    var settings by rememberSaveable(userId) { mutableStateOf(false) }
    val padding = WindowInsets.safeDrawing.asPaddingValues()
    val direction = LocalLayoutDirection.current
    val insets = SafeAreaInsetsDp(padding.calculateTopPadding().value, padding.calculateBottomPadding().value,
        padding.calculateStartPadding(direction).value, padding.calculateEndPadding(direction).value)
    LaunchedEffect(insets) { send(UpdateSafeAreaInsets(insets)) }
    LifecycleEventEffect(Lifecycle.Event.ON_PAUSE) { send(OnAppBackgrounded) }
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { send(OnAppResumed) }
    LaunchedEffect(bookReady, tab) {
        if (bookReady && tab == AppRootTab.MISTAKES) mistakeVm.dispatch(MistakeBookIntent.Refresh)
    }
    LaunchedEffect(vm, mistakeVm) {
        vm.effects.collect { effect ->
            val text = when (effect) {
                is PortraitWorkspaceEffect.ExportCompleted -> when (val result = effect.outcome) {
                    is ExportOutcome.Failed -> result.reason
                    is ExportOutcome.SavedToGallery -> "已保存到相册"
                    is ExportOutcome.PrintJobSubmitted -> "已提交打印任务"
                    ExportOutcome.SharedViaSystemSheet -> return@collect
                }
                is PortraitWorkspaceEffect.ShowTransientBanner -> effect.message
                is PortraitWorkspaceEffect.MistakeDraftReady -> {
                    val currentUser = vm.currentState.currentUser ?: return@collect
                    mistakeVm.bindGateway(vm.activeGateway.value, currentUser.id)
                    mistakeVm.openSaveDraft(effect.draft)
                    return@collect
                }
                else -> return@collect
            }
            Toast.makeText(context, text, Toast.LENGTH_SHORT).show()
        }
    }
    LaunchedEffect(mistakeVm, snackbar) {
        mistakeVm.effects.collect { effect ->
            when (effect) {
                MistakeBookEffect.MistakeSaved -> launch {
                    val result = snackbar.showSnackbar("已存入错题本", "查看", duration = SnackbarDuration.Long)
                    if (result == SnackbarResult.ActionPerformed) {
                        send(ReturnToCapture)
                        mistakeVm.dispatch(MistakeBookIntent.BackToList)
                        tab = AppRootTab.MISTAKES
                    }
                }
                MistakeBookEffect.ImageSavedToGallery -> Toast.makeText(context, "已保存到相册", Toast.LENGTH_SHORT).show()
                is MistakeBookEffect.PdfExported -> Toast.makeText(context, "PDF 已保存到下载目录", Toast.LENGTH_SHORT).show()
                is MistakeBookEffect.ShowMessage -> Toast.makeText(context, effect.message, Toast.LENGTH_SHORT).show()
                MistakeBookEffect.Unauthorized -> Unit
            }
        }
    }
    val showBook = bookReady && tab == AppRootTab.MISTAKES && state.phase == CAPTURE_GUIDE
    val showTabs = userId != null && state.phase == CAPTURE_GUIDE && (!showBook || book.subScreen == MistakeSubScreen.LIST)
    BackHandler(!settings && state.phase != LOGIN && (state.phase != CAPTURE_GUIDE || showBook)) {
        when {
            !showBook -> send(ReturnToCapture)
            book.subScreen != MistakeSubScreen.LIST -> mistakeVm.dispatch(MistakeBookIntent.BackToList)
            book.selectionMode -> mistakeVm.toggleSelectionMode()
            else -> tab = AppRootTab.ERASE
        }
    }
    Column(Modifier.fillMaxSize().padding(padding).consumeWindowInsets(padding)) {
        Box(Modifier.fillMaxWidth().weight(1f), contentAlignment = Alignment.Center) {
            if (showBook) {
                key(book.imageCacheVersion) {
                    when (book.subScreen) {
                        MistakeSubScreen.LIST -> MistakeListScreen(book, mistakeVm) { tab = AppRootTab.ERASE }
                        MistakeSubScreen.DETAIL -> book.selectedDetail?.let { MistakeDetailScreen(it, book, mistakeVm) }
                        MistakeSubScreen.TRASH -> MistakeTrashScreen(book, mistakeVm)
                    }
                }
            } else {
                EraseWorkspace(state, vm, send) { settings = true }
            }
            SnackbarHost(snackbar, Modifier.align(Alignment.BottomCenter))
        }
        if (showTabs) {
            NavigationBar(windowInsets = WindowInsets(0)) {
                NavigationBarItem(
                    selected = tab == AppRootTab.ERASE,
                    onClick = { tab = AppRootTab.ERASE },
                    icon = { Icon(Icons.Default.DocumentScanner, null) },
                    label = { Text(stringResource(R.string.tab_erase)) },
                )
                NavigationBarItem(
                    selected = tab == AppRootTab.MISTAKES,
                    onClick = { tab = AppRootTab.MISTAKES },
                    enabled = bookReady,
                    icon = { Icon(Icons.Default.Bookmarks, null) },
                    label = { Text(stringResource(R.string.tab_mistakes)) },
                )
            }
        }
    }
    if (bookReady) book.pendingDraft?.let { SaveMistakeSheet(it, book, mistakeVm) }
    if (settings) GatewaySettingsSheet(remember { store.load() }, {
        vm.saveSettings(it)
        settings = false
    }) { settings = false }
}

@Composable
private fun EraseWorkspace(
    state: PortraitWorkspaceUiState,
    vm: PortraitWorkspaceViewModel,
    send: (PortraitWorkspaceIntent) -> Unit,
    settings: () -> Unit,
) {
    when (state.phase) {
        LOGIN -> LoginScreen(state.gatewayBaseUrl, state, send, settings)
        CAPTURE_GUIDE -> CaptureScreen(state, send, settings)
        CROP_ROTATE_REVIEW -> CropScreen(
            checkNotNull(state.pendingCropReview), state.isPreparingMistakeDraft, state.currentUser != null, send,
        )
        FALLBACK_EDITING -> EditorScreen(state, vm.composer as AndroidFallbackLayerComposer, send, settings)
        ERROR -> Column(Modifier.padding(20.dp), horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(12.dp)) {
            Text("处理失败", style = MaterialTheme.typography.headlineSmall)
            Text(state.error?.message.orEmpty())
            Button({ send(RetryLastFailedTask) }) { Text("重试") }
            OutlinedButton({ state.lastCapturedImageRef?.let { send(BeginCropReview(it)) } }) { Text("裁剪后重试") }
            TextButton(settings) { Text("网关设置") }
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
