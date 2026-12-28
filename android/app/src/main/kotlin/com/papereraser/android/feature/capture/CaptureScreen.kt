package com.papereraser.android.feature.capture

import android.Manifest
import android.content.pm.PackageManager
import android.net.Uri
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts.*
import androidx.camera.core.CameraSelector
import androidx.camera.core.ImageCapture
import androidx.camera.core.ImageCaptureException
import androidx.camera.view.CameraController
import androidx.camera.view.LifecycleCameraController
import androidx.camera.view.PreviewView
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.Logout
import androidx.compose.material.icons.filled.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.core.content.ContextCompat
import androidx.lifecycle.compose.LocalLifecycleOwner
import com.papereraser.android.core.imaging.CaptureCache
import com.papereraser.android.core.imaging.FlashMode
import com.papereraser.android.core.imaging.RawCapturedImageRef
import com.papereraser.android.core.model.ImageFormat
import com.papereraser.android.feature.workspace.*
import com.papereraser.android.feature.workspace.PortraitWorkspaceIntent.*
import java.io.File
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

@Composable
fun CaptureScreen(state: PortraitWorkspaceUiState, send: (PortraitWorkspaceIntent) -> Unit, settings: () -> Unit) {
    val context = LocalContext.current
    val owner = LocalLifecycleOwner.current
    val executor = ContextCompat.getMainExecutor(context)
    val captureCache = remember(context) { CaptureCache(context.cacheDir) }
    LaunchedEffect(captureCache) { withContext(Dispatchers.IO) { captureCache.prune() } }
    var granted by remember {
        mutableStateOf(ContextCompat.checkSelfPermission(context, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED)
    }
    var adjust by rememberSaveable { mutableStateOf(false) }
    var busy by remember { mutableStateOf(false) }
    var unavailable by remember { mutableStateOf(false) }
    var failed by remember { mutableStateOf(false) }
    var showMenu by remember { mutableStateOf(false) }
    var camera by remember { mutableStateOf<LifecycleCameraController?>(null) }
    val permission = rememberLauncherForActivityResult(RequestPermission()) { granted = it }
    fun accept(ref: RawCapturedImageRef) {
        send(if (adjust) BeginCropReview(ref) else SubmitCapturedImage(ref))
    }
    val picker = rememberLauncherForActivityResult(PickVisualMedia()) { uri ->
        if (uri != null) {
            val mime = runCatching { context.contentResolver.getType(uri) }.getOrNull()
            val format = if (mime == "image/heif") ImageFormat.HEIC
                else ImageFormat.entries.find { it.mimeType == mime } ?: ImageFormat.JPEG
            accept(RawCapturedImageRef(uri.toString(), format, "paper.${format.wireValue}"))
        }
    }
    if (granted && !unavailable) {
        DisposableEffect(owner) {
            var disposed = false
            val controller = LifecycleCameraController(context)
            runCatching {
                controller.setEnabledUseCases(CameraController.IMAGE_CAPTURE)
                controller.bindToLifecycle(owner)
                val ready = controller.initializationFuture
                ready.addListener({
                    if (!disposed) {
                        runCatching {
                            ready.get()
                            check(controller.hasCamera(CameraSelector.DEFAULT_BACK_CAMERA))
                        }.onSuccess { camera = controller }.onFailure { unavailable = true }
                    }
                }, executor)
            }.onFailure { unavailable = true }
            onDispose {
                disposed = true
                camera = null
                controller.unbind()
            }
        }
    }
    LaunchedEffect(camera, state.flashMode) {
        camera?.apply {
            imageCaptureFlashMode = if (state.flashMode == FlashMode.AUTO) ImageCapture.FLASH_MODE_AUTO else ImageCapture.FLASH_MODE_OFF
            enableTorch(state.flashMode == FlashMode.TORCH)
        }
    }
    Column(Modifier.fillMaxSize().padding(horizontal = 16.dp), horizontalAlignment = Alignment.CenterHorizontally) {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text("试卷擦除", style = MaterialTheme.typography.titleLarge)
                Text(state.currentUser?.username ?: "已登录", maxLines = 1, overflow = TextOverflow.Ellipsis,
                    style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            TextButton(enabled = camera != null, onClick = {
                send(ToggleFlashMode(FlashMode.entries[(state.flashMode.ordinal + 1) % FlashMode.entries.size]))
            }) {
                Text(when (state.flashMode) {
                    FlashMode.AUTO -> "自动闪光"
                    FlashMode.TORCH -> "常亮"
                    FlashMode.OFF -> "闪光关"
                })
            }
            IconButton({ send(Logout) }) { Icon(Icons.AutoMirrored.Filled.Logout, "退出登录") }
            Box {
                IconButton({ showMenu = true }) { Icon(Icons.Default.MoreVert, "更多选项") }
                DropdownMenu(showMenu, { showMenu = false }) {
                    DropdownMenuItem(text = { Text("服务器设置") }, onClick = {
                        showMenu = false
                        settings()
                    })
                }
            }
        }
        Box(Modifier.weight(1f).fillMaxWidth().clip(RoundedCornerShape(24.dp))
            .background(MaterialTheme.colorScheme.surfaceContainerHigh), contentAlignment = Alignment.Center) {
            if (!granted || unavailable) {
                Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(16.dp)) {
                    Icon(Icons.Default.PhotoLibrary, null, Modifier.size(48.dp))
                    Text(if (unavailable) "相机不可用，请从相册选图" else "开启相机拍照，或从相册选图")
                    if (!granted) Button({ permission.launch(Manifest.permission.CAMERA) }) { Text("允许使用相机") }
                }
            } else {
                AndroidView(factory = { PreviewView(it).apply { implementationMode = PreviewView.ImplementationMode.COMPATIBLE } },
                    modifier = Modifier.fillMaxSize(), update = { it.controller = camera })
                Canvas(Modifier.fillMaxSize().padding(26.dp)) {
                    for (x in listOf(0f, size.width)) for (y in listOf(0f, size.height)) {
                        val corner = Offset(x, y)
                        val length = 26.dp.toPx()
                        drawLine(Color.White, corner, corner + Offset(if (x == 0f) length else -length, 0f), 3.dp.toPx())
                        drawLine(Color.White, corner, corner + Offset(0f, if (y == 0f) length else -length), 3.dp.toPx())
                    }
                }
                Text(if (failed) "拍照失败，请重试" else "将试卷四角对齐边框", color = Color.White,
                    modifier = Modifier.align(Alignment.BottomCenter).padding(bottom = 42.dp)
                        .background(Color.Black.copy(alpha = .55f), CircleShape).padding(12.dp, 6.dp))
            }
        }
        Text(state.gatewayStatus, Modifier.padding(top = 10.dp), style = MaterialTheme.typography.labelMedium)
        Row(Modifier.fillMaxWidth().padding(vertical = 12.dp), Arrangement.SpaceEvenly, Alignment.CenterVertically) {
            TextButton(enabled = !busy, onClick = { picker.launch(PickVisualMediaRequest(PickVisualMedia.ImageOnly)) }) {
                Icon(Icons.Default.PhotoLibrary, null)
                Text(" 相册")
            }
            FilledIconButton(enabled = !busy && camera != null, modifier = Modifier.size(72.dp), onClick = {
                val controller = camera ?: return@FilledIconButton
                busy = true
                failed = false
                var temporaryFile: File? = null
                runCatching {
                    val file = captureCache.create().also { temporaryFile = it }
                    controller.takePicture(ImageCapture.OutputFileOptions.Builder(file).build(), executor,
                        object : ImageCapture.OnImageSavedCallback {
                            override fun onImageSaved(output: ImageCapture.OutputFileResults) {
                                busy = false
                                if (camera === controller) accept(RawCapturedImageRef(Uri.fromFile(file).toString(), ImageFormat.JPEG, file.name))
                                else file.delete()
                            }
                            override fun onError(exception: ImageCaptureException) {
                                file.delete()
                                busy = false
                                failed = true
                            }
                        })
                }.onFailure {
                    temporaryFile?.delete()
                    busy = false
                    failed = true
                }
            }) { Icon(Icons.Default.CameraAlt, "拍照", Modifier.size(32.dp)) }
            FilterChip(adjust, { adjust = !adjust }, enabled = !busy, label = { Text("裁剪/旋转") },
                leadingIcon = if (adjust) ({ Icon(Icons.Default.Check, null) }) else null)
        }
        Text(if (adjust) "拍照或选图后先调整" else "拍照或选图后直接擦除", Modifier.padding(bottom = 12.dp))
    }
}
