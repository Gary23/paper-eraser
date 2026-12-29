package com.papereraser.android.feature.editor

import android.Manifest
import android.os.Build
import android.widget.Toast
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts.RequestPermission
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.*
import androidx.compose.foundation.layout.*
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.*
import androidx.compose.material.icons.filled.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.nativeCanvas
import androidx.compose.ui.input.pointer.*
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import com.papereraser.android.core.model.*
import com.papereraser.android.core.model.PortraitBottomBarTab.*
import com.papereraser.android.feature.workspace.*
import com.papereraser.android.feature.workspace.PortraitWorkspaceIntent.*

private fun Offset.screen() = ScreenPoint(x, y)

private suspend fun PointerInputScope.editGestures(brush: Boolean, send: (PortraitWorkspaceIntent) -> Unit) {
    awaitEachGesture {
        val down = awaitFirstDown(requireUnconsumed = false)
        var navigating = false
        var painting = false
        try {
            do {
                val event = awaitPointerEvent()
                val fingers = event.changes.count { it.pressed }
                val pointer = event.changes.firstOrNull { it.id == down.id }
                if (fingers >= 2) {
                    if (!navigating) send(CancelGesture)
                    navigating = true
                    val pan = event.calculatePan()
                    val anchor = event.calculateCentroid(useCurrent = false)
                    if (anchor != Offset.Unspecified) {
                        send(TransformCanvas(event.calculateZoom(), pan.x, pan.y, anchor.screen()))
                    }
                } else if (!navigating && brush && pointer != null) {
                    if (!painting && (pointer.position - down.position).getDistance() > viewConfiguration.touchSlop) {
                        send(BeginStroke(down.position.screen()))
                        painting = true
                    }
                    if (painting) send(AppendStroke(pointer.position.screen()))
                    if (!pointer.pressed) {
                        if (!painting) send(BeginStroke(down.position.screen()))
                        send(EndStroke)
                    }
                }
                event.changes.forEach { it.consume() }
            } while (fingers > 0)
        } finally {
            send(CancelGesture)
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun EditorScreen(
    state: PortraitWorkspaceUiState, composer: AndroidFallbackLayerComposer,
    send: (PortraitWorkspaceIntent) -> Unit, settings: () -> Unit,
) {
    val chrome = state.chrome
    val tab = chrome.activeBottomTab
    val context = LocalContext.current
    val permission = rememberLauncherForActivityResult(RequestPermission()) {
        if (it) send(ExportCleanPaper(ExportTarget.MEDIA_STORE_GALLERY))
        else Toast.makeText(context, "需要存储权限才能保存到相册", Toast.LENGTH_SHORT).show()
    }
    Column(Modifier.fillMaxSize()) {
        Row(Modifier.fillMaxWidth(), Arrangement.SpaceEvenly) {
            IconButton({ send(ReturnToCapture) }) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "返回拍照") }
            IconButton({ send(UndoStroke) }, enabled = state.strokeHistory.canUndo) { Icon(Icons.AutoMirrored.Filled.Undo, "撤销") }
            IconButton({ send(RedoStroke) }, enabled = state.strokeHistory.canRedo) { Icon(Icons.AutoMirrored.Filled.Redo, "重做") }
            IconButton({ send(ResetAllManualStrokes) }, enabled = state.strokeHistory.canUndo || state.strokeHistory.canRedo) {
                Icon(Icons.Default.RestartAlt, "清空笔迹")
            }
            if (state.currentUser != null) {
                IconButton({ send(PrepareEditedMistakeDraft) }, enabled = !state.isPreparingMistakeDraft) {
                    Icon(Icons.Default.BookmarkAdd, "存入错题本")
                }
            }
            Box {
                var menuOpen by remember { mutableStateOf(false) }
                IconButton({ menuOpen = true }) { Icon(Icons.Default.MoreVert, "更多选项") }
                DropdownMenu(menuOpen, { menuOpen = false }) {
                    DropdownMenuItem(text = { Text("重新裁剪原图") }, onClick = {
                        menuOpen = false
                        state.lastCapturedImageRef?.let { send(BeginCropReview(it)) }
                    })
                    DropdownMenuItem(text = { Text("网关设置") }, onClick = {
                        menuOpen = false
                        settings()
                    })
                }
            }
        }
        if (state.isPreparingMistakeDraft) LinearProgressIndicator(Modifier.fillMaxWidth())
        Canvas(Modifier.fillMaxWidth().weight(1f).clipToBounds().background(MaterialTheme.colorScheme.surfaceContainerHighest)
            .onSizeChanged { if (it.width > 0 && it.height > 0) send(FitCanvas(it.width.toFloat(), it.height.toFloat())) }
            .pointerInput(state.canvasDocument, tab) { editGestures(tab == MANUAL_ERASE || tab == RESTORE_ORIGINAL, send) }) {
            val applied = state.strokeHistory.appliedStrokes
            val strokes = state.activeStroke?.let { applied + it } ?: applied
            composer.renderFrame(strokes, state.viewport, chrome.comparisonMode, chrome.isComparingOriginal)
            composer.drawIntoCanvas(drawContext.canvas.nativeCanvas)
        }
        Row(Modifier.fillMaxWidth().height(68.dp).padding(horizontal = 20.dp),
            Arrangement.spacedBy(16.dp), Alignment.CenterVertically) {
            if (tab == COMPARE) {
                CompareControls(chrome, send)
            } else {
                Text("笔刷 ${state.brushConfig.sizePx.toInt()} px")
                Slider(state.brushConfig.sizePx, { send(UpdateBrushSizePx(it)) }, Modifier.weight(1f), valueRange = 2f..160f)
            }
        }
        NavigationBar(windowInsets = WindowInsets(0)) {
            val items = listOf(
                Triple(MANUAL_ERASE, "补擦", Icons.Default.Brush),
                Triple(RESTORE_ORIGINAL, "还原", Icons.Default.Restore),
                Triple(COMPARE, "对比", Icons.Default.Compare),
                Triple(EXPORT, "导出", Icons.Default.IosShare),
            )
            items.forEach { (item, name, icon) ->
                NavigationBarItem(tab == item, { send(SelectBottomTab(item)) },
                    icon = { Icon(icon, null) }, label = { Text(name) })
            }
        }
    }
    if (tab == EXPORT) {
        fun dismiss() = send(SelectBrushTool(state.brushConfig.tool))
        ModalBottomSheet(onDismissRequest = { dismiss() }) {
            Column(Modifier.fillMaxWidth().padding(20.dp)) {
                Text("导出洁净试卷", style = MaterialTheme.typography.titleLarge)
                if (state.currentUser != null) {
                    TextButton(modifier = Modifier.fillMaxWidth(), enabled = !state.isPreparingMistakeDraft, onClick = {
                        dismiss()
                        send(PrepareEditedMistakeDraft)
                    }) { Text("存入错题本") }
                }
                for (target in ExportTarget.entries) {
                    TextButton(modifier = Modifier.fillMaxWidth(), onClick = {
                        dismiss()
                        if (target == ExportTarget.MEDIA_STORE_GALLERY && Build.VERSION.SDK_INT < 29) {
                            permission.launch(Manifest.permission.WRITE_EXTERNAL_STORAGE)
                        } else send(ExportCleanPaper(target))
                    }) {
                        Text(when (target) {
                            ExportTarget.MEDIA_STORE_GALLERY -> "保存到相册"
                            ExportTarget.SYSTEM_SHARE_SHEET -> "系统分享"
                            ExportTarget.ANDROID_PRINT_MANAGER -> "A4 打印"
                        })
                    }
                }
            }
        }
    }
}

@Composable
private fun RowScope.CompareControls(chrome: PortraitChromeState, send: (PortraitWorkspaceIntent) -> Unit) {
    val hold = chrome.comparisonMode == ComparisonMode.HOLD_TO_COMPARE
    TextButton({ send(SetComparisonMode(if (hold) ComparisonMode.TOGGLE else ComparisonMode.HOLD_TO_COMPARE)) }) {
        Text(if (hold) "改为点击" else "改为按住")
    }
    if (hold) {
        Surface(Modifier.weight(1f).height(48.dp).pointerInput(Unit) {
            detectTapGestures(onPress = {
                send(SetComparingOriginal(true))
                try { tryAwaitRelease() } finally { send(SetComparingOriginal(false)) }
            })
        }, shape = MaterialTheme.shapes.large, color = MaterialTheme.colorScheme.primaryContainer) {
            Box(contentAlignment = Alignment.Center) { Text(if (chrome.isComparingOriginal) "松开看结果" else "按住看原图") }
        }
    } else Button({ send(SetComparingOriginal(!chrome.isComparingOriginal)) }, Modifier.weight(1f)) {
        Text(if (chrome.isComparingOriginal) "查看结果" else "查看原图")
    }
}
