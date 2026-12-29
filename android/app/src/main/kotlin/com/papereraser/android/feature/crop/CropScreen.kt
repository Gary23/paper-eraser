package com.papereraser.android.feature.crop

import android.graphics.BitmapFactory
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.gestures.detectDragGestures
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.*
import androidx.compose.ui.graphics.*
import androidx.compose.ui.graphics.drawscope.*
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import com.papereraser.android.core.imaging.AndroidPreUploadImagePreparer
import com.papereraser.android.core.model.ClientUploadConstraintsDto
import com.papereraser.android.core.model.NormalizedCropRectDto
import com.papereraser.android.feature.workspace.*
import com.papereraser.android.feature.workspace.PortraitWorkspaceIntent.*
import kotlinx.coroutines.*
import kotlin.math.abs

@Composable
fun CropScreen(
    review: PendingCropReviewState,
    isPreparingDraft: Boolean,
    canSaveMistake: Boolean,
    send: (PortraitWorkspaceIntent) -> Unit,
) {
    val context = LocalContext.current
    var image by remember(review.imageRef) { mutableStateOf<ImageBitmap?>(null) }
    var failed by remember(review.imageRef) { mutableStateOf(false) }
    LaunchedEffect(review.imageRef) {
        try {
            val preview = AndroidPreUploadImagePreparer(context).prepareForUpload(
                review.imageRef, ClientUploadConstraintsDto(recommendedMaxLongEdgePx = 1440),
            ).payload.bytes
            image = withContext(Dispatchers.Default) {
                requireNotNull(BitmapFactory.decodeByteArray(preview, 0, preview.size)).asImageBitmap()
            }
        } catch (e: Exception) {
            ensureActive()
            failed = true
        }
    }
    Column(Modifier.fillMaxSize().padding(horizontal = 12.dp), horizontalAlignment = Alignment.CenterHorizontally) {
        Row(Modifier.fillMaxWidth(), Arrangement.SpaceBetween, Alignment.CenterVertically) {
            TextButton({ send(ReturnToCapture) }) { Text("重拍") }
            Text("旋转与裁剪", style = MaterialTheme.typography.titleMedium)
            TextButton({ send(ResetCropAndRotation) }) { Text("重置") }
        }
        Box(Modifier.weight(1f).fillMaxWidth().padding(12.dp), contentAlignment = Alignment.Center) {
            val bitmap = image
            when {
                failed -> Text("无法读取图片，请返回重新选图")
                bitmap == null -> CircularProgressIndicator()
                else -> CropCanvas(bitmap, review) { send(UpdateCropRect(it)) }
            }
        }
        Text("拖动四角调整范围，拖动框内移动选区", style = MaterialTheme.typography.bodySmall)
        if (isPreparingDraft) LinearProgressIndicator(Modifier.fillMaxWidth().padding(top = 8.dp))
        val enabled = image != null && !isPreparingDraft
        val compactPadding = PaddingValues(horizontal = 4.dp, vertical = 8.dp)
        Row(Modifier.fillMaxWidth().padding(vertical = 16.dp), Arrangement.spacedBy(8.dp)) {
            OutlinedButton(
                { send(RotateCropClockwise90) }, Modifier.weight(1f), enabled, contentPadding = compactPadding,
            ) { Text("旋转 90°", maxLines = 1, softWrap = false) }
            if (canSaveMistake) {
                FilledTonalButton(
                    { send(PrepareDirectMistakeDraft) }, Modifier.weight(1.15f), enabled, contentPadding = compactPadding,
                ) { Text("直接存错题", maxLines = 1, softWrap = false) }
            }
            Button(
                { send(ConfirmCropAndErase) }, Modifier.weight(1f), enabled, contentPadding = compactPadding,
            ) { Text("确认擦除", maxLines = 1, softWrap = false) }
        }
    }
}

private fun Size.fit(image: ImageBitmap, rotation: Int): Rect {
    val swap = rotation % 180 != 0
    val w = if (swap) image.height else image.width
    val h = if (swap) image.width else image.height
    val scale = minOf(width / w, height / h)
    return Rect(Offset((width - w * scale) / 2, (height - h * scale) / 2), Size(w * scale, h * scale))
}

private fun Rect.selection(r: NormalizedCropRectDto) = Rect(
    left + width * r.left, top + height * r.top, left + width * r.right, top + height * r.bottom,
)

@Composable
private fun CropCanvas(image: ImageBitmap, review: PendingCropReviewState, update: (NormalizedCropRectDto) -> Unit) {
    val rect by rememberUpdatedState(review.cropRect)
    val rotation = review.rotationDegrees
    var target by remember { mutableFloatStateOf(rotation.toFloat()) }
    LaunchedEffect(rotation) { target += (rotation - target % 360f + 360f) % 360f }
    val angle by animateFloatAsState(target, label = "旋转试卷")
    val accent = MaterialTheme.colorScheme.primary
    Canvas(Modifier.fillMaxSize().pointerInput(image, rotation) {
        val bounds = Size(size.width.toFloat(), size.height.toFloat()).fit(image, rotation)
        var start = rect
        var total = Offset.Zero
        var horizontal = 0
        var vertical = 0
        var moving = false
        detectDragGestures(onDragStart = { p ->
            start = rect
            total = Offset.Zero
            val box = bounds.selection(start)
            fun side(value: Float, low: Float, high: Float): Int {
                if (minOf(abs(value - low), abs(value - high)) > 26.dp.toPx()) return 0
                return if (value < (low + high) / 2) -1 else 1
            }
            horizontal = side(p.x, box.left, box.right)
            vertical = side(p.y, box.top, box.bottom)
            moving = (horizontal == 0 || vertical == 0) && p in box
        }) { change, amount ->
            change.consume()
            total += amount
            val dx = total.x / bounds.width
            val dy = total.y / bounds.height
            with(start) {
                if (moving) {
                    val x = dx.coerceIn(-left, 1f - right)
                    val y = dy.coerceIn(-top, 1f - bottom)
                    update(NormalizedCropRectDto(left + x, top + y, right + x, bottom + y))
                } else if (horizontal != 0 && vertical != 0) {
                    update(NormalizedCropRectDto(
                        if (horizontal < 0) (left + dx).coerceIn(0f, (right - .05f).coerceAtLeast(0f)) else left,
                        if (vertical < 0) (top + dy).coerceIn(0f, (bottom - .05f).coerceAtLeast(0f)) else top,
                        if (horizontal > 0) (right + dx).coerceIn((left + .05f).coerceAtMost(1f), 1f) else right,
                        if (vertical > 0) (bottom + dy).coerceIn((top + .05f).coerceAtMost(1f), 1f) else bottom,
                    ))
                }
            }
        }
    }) {
        val bounds = size.fit(image, rotation)
        val factor = if (rotation % 180 == 0) bounds.width / image.width else bounds.height / image.width
        rotate(angle) {
            scale(factor) {
                drawImage(image, center - Offset(image.width / 2f, image.height / 2f))
            }
        }
        if (angle != target) return@Canvas
        val box = bounds.selection(rect)
        clipRect(box.left, box.top, box.right, box.bottom, ClipOp.Difference) {
            drawRect(Color.Black.copy(alpha = .5f), bounds.topLeft, bounds.size)
        }
        drawRect(accent, box.topLeft, box.size, style = Stroke(2.dp.toPx()))
        listOf(box.topLeft, box.topRight, box.bottomLeft, box.bottomRight).forEach {
            drawCircle(accent, 9.dp.toPx(), it)
            drawCircle(Color.White, 6.dp.toPx(), it)
        }
    }
}
