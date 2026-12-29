package com.papereraser.android.feature.mistakes

import android.Manifest
import android.content.pm.PackageManager
import android.graphics.BitmapFactory
import android.os.Build
import android.widget.Toast
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts.RequestPermission
import androidx.compose.foundation.Image
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import com.papereraser.android.core.model.MistakeItemDto
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun MistakeListScreen(state: MistakeBookUiState, vm: MistakeBookViewModel, onCapture: () -> Unit) {
    var filterOpen by rememberSaveable { mutableStateOf(false) }
    var pdfOpen by rememberSaveable { mutableStateOf(false) }
    val saveImage = rememberMistakeImageStorageAction { id ->
        vm.state.value.activeItems.firstOrNull { it.id == id }?.let(vm::downloadMistakeImage)
    }

    Scaffold(
        contentWindowInsets = WindowInsets(0),
        topBar = {
            TopAppBar(
                title = { Text("错题本", maxLines = 1, overflow = TextOverflow.Ellipsis) },
                windowInsets = WindowInsets(0),
                actions = {
                    MistakeFilterButton(state.activeFilter.isActive) { filterOpen = true }
                    IconButton(vm::toggleSelectionMode) {
                        Icon(if (state.selectionMode) Icons.Default.Close else Icons.Default.Checklist,
                            if (state.selectionMode) "退出多选" else "多选导出")
                    }
                    IconButton({ vm.dispatch(MistakeBookIntent.OpenTrash) }) { Icon(Icons.Default.DeleteOutline, "回收站") }
                    IconButton({ vm.dispatch(MistakeBookIntent.Refresh) }) { Icon(Icons.Default.Refresh, "刷新错题本") }
                },
            )
        },
        bottomBar = {
            if (state.selectionMode) {
                Surface(color = MaterialTheme.colorScheme.surfaceContainer, tonalElevation = 2.dp) {
                    Row(
                        Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 6.dp),
                        horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Text("已选 ${state.selectedIds.size} 题")
                        Button({ pdfOpen = true }, enabled = state.selectedIds.isNotEmpty()) { Text("生成 A4 PDF") }
                    }
                }
            }
        },
        floatingActionButton = {
            if (!state.selectionMode) ExtendedFloatingActionButton(
                text = { Text("拍错题") }, icon = { Icon(Icons.Default.CameraAlt, null) }, onClick = onCapture,
            )
        },
    ) { padding ->
        Column(Modifier.fillMaxSize().padding(padding)) {
            Box(Modifier.fillMaxWidth().padding(horizontal = 16.dp)) {
                AppliedMistakeFilters(state.activeFilter, vm::resetActiveFilter)
            }
            if (state.isLoadingActive) LinearProgressIndicator(Modifier.fillMaxWidth())
            if (state.activeItems.isEmpty() && !state.isLoadingActive) {
                Box(Modifier.weight(1f).fillMaxWidth().padding(24.dp), contentAlignment = Alignment.Center) {
                    Text(if (state.activeFilter.isActive) "没有符合条件的错题" else "还没有错题，拍一张开始收集")
                }
            } else {
                LazyColumn(
                    Modifier.weight(1f), contentPadding = PaddingValues(start = 16.dp, top = 10.dp, end = 16.dp,
                        bottom = if (state.selectionMode) 10.dp else 88.dp),
                    verticalArrangement = Arrangement.spacedBy(12.dp),
                ) {
                    items(state.activeItems, key = { it.id }) { item ->
                        val open = {
                            if (state.selectionMode) vm.toggleSelectItem(item.id)
                            else vm.dispatch(MistakeBookIntent.OpenDetail(item.id))
                        }
                        MistakeCard(item, state.imageCacheVersion, vm, onClick = open,
                            selected = if (state.selectionMode) item.id in state.selectedIds else null) {
                            if (!state.selectionMode) {
                                Row(Modifier.fillMaxWidth(), Arrangement.spacedBy(8.dp)) {
                                    FilledTonalButton({ vm.quickIncrementPractice(item.id, false) }, Modifier.weight(1f)) {
                                        Text("+1 做题")
                                    }
                                    FilledTonalButton({ vm.quickIncrementPractice(item.id, true) }, Modifier.weight(1f)) {
                                        Text("+1 做对")
                                    }
                                }
                                Row(Modifier.fillMaxWidth(), Arrangement.End) {
                                    TextButton({ saveImage(item.id) }) { Text("保存到相册") }
                                    TextButton({ vm.trashMistake(item.id) }) { Text("移入回收站") }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
    if (filterOpen) MistakeFilterSheet(state.activeFilter, state.meta, vm::applyActiveFilter) { filterOpen = false }
    if (pdfOpen) MistakePdfExportSheet(state, vm) { pdfOpen = false }
}

@Composable
internal fun MistakeFilterButton(active: Boolean, onClick: () -> Unit) {
    IconButton(onClick) {
        BadgedBox(badge = { if (active) Badge() }) {
            Icon(Icons.Default.FilterList, if (active) "筛选，已有条件" else "筛选")
        }
    }
}

@Composable
internal fun MistakeCard(
    item: MistakeItemDto,
    imageCacheVersion: Long,
    vm: MistakeBookViewModel,
    onClick: (() -> Unit)? = null,
    selected: Boolean? = null,
    actions: @Composable ColumnScope.() -> Unit,
) {
    val colors = if (selected == true) CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.primaryContainer)
    else CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerLow)
    Card(Modifier.fillMaxWidth(), colors = colors) {
        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            val header = Modifier.fillMaxWidth().let { if (onClick != null) it.clickable(onClick = onClick) else it }
            Row(header, horizontalArrangement = Arrangement.spacedBy(12.dp), verticalAlignment = Alignment.CenterVertically) {
                MistakeImage("错题缩略图", Modifier.size(84.dp, 72.dp), item.imageUrl to imageCacheVersion, 256) {
                    vm.loadImage(item.imageUrl)
                }
                Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    Text(item.title.ifBlank { item.category }, style = MaterialTheme.typography.titleMedium,
                        maxLines = 2, overflow = TextOverflow.Ellipsis)
                    MistakeLabels(item)
                    Text("做 ${item.practiceCount} 次 · 对 ${item.correctCount} 次", style = MaterialTheme.typography.bodySmall)
                }
                if (selected != null) Checkbox(selected, onCheckedChange = null)
            }
            actions()
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun MistakeLabels(item: MistakeItemDto) {
    FlowRow(horizontalArrangement = Arrangement.spacedBy(4.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        (listOf(item.category) + item.tags).forEachIndexed { index, label ->
            Surface(
                shape = MaterialTheme.shapes.small,
                color = if (index == 0) MaterialTheme.colorScheme.secondaryContainer else MaterialTheme.colorScheme.surfaceVariant,
            ) {
                Text(label, Modifier.padding(horizontal = 6.dp, vertical = 2.dp), style = MaterialTheme.typography.labelSmall)
            }
        }
    }
}

@Composable
internal fun MistakeImage(
    description: String,
    modifier: Modifier,
    sourceKey: Any,
    decodeLimit: Int,
    load: suspend () -> ByteArray?,
) {
    var bitmap by remember(sourceKey) { mutableStateOf<ImageBitmap?>(null) }
    var loading by remember(sourceKey) { mutableStateOf(true) }
    var retry by remember(sourceKey) { mutableIntStateOf(0) }
    LaunchedEffect(sourceKey, decodeLimit, retry) {
        loading = true
        val bytes = load()
        bitmap = bytes?.let { withContext(Dispatchers.Default) { decodeMistakeBitmap(it, decodeLimit) } }
        loading = false
    }
    Surface(modifier, shape = MaterialTheme.shapes.medium, color = MaterialTheme.colorScheme.surfaceVariant) {
        Box(contentAlignment = Alignment.Center) {
            val image = bitmap
            when {
                image != null -> Image(image, description, Modifier.fillMaxSize(), contentScale = ContentScale.Fit)
                loading -> CircularProgressIndicator(Modifier.size(24.dp), strokeWidth = 2.dp)
                else -> TextButton({ retry++ }, contentPadding = PaddingValues(horizontal = 4.dp)) {
                    Text("重试图片", style = MaterialTheme.typography.labelSmall)
                }
            }
        }
    }
}

private fun decodeMistakeBitmap(bytes: ByteArray, limit: Int): ImageBitmap? {
    val options = BitmapFactory.Options().apply { inJustDecodeBounds = true }
    BitmapFactory.decodeByteArray(bytes, 0, bytes.size, options)
    if (options.outWidth <= 0 || options.outHeight <= 0) return null
    options.inSampleSize = 1
    val longest = maxOf(options.outWidth, options.outHeight)
    while (longest / options.inSampleSize > limit) options.inSampleSize *= 2
    options.inJustDecodeBounds = false
    return BitmapFactory.decodeByteArray(bytes, 0, bytes.size, options)?.asImageBitmap()
}

@Composable
internal fun rememberMistakeImageStorageAction(action: (String) -> Unit): (String) -> Unit {
    val pendingDownloadMistakeId = rememberSaveable { mutableStateOf<String?>(null) }
    return rememberStorageAction("需要存储权限才能保存到相册", action, pendingDownloadMistakeId)
}

@Composable
internal fun <T : Any> rememberStorageAction(
    denied: String,
    action: (T) -> Unit,
    pendingState: MutableState<T?> = remember { mutableStateOf(null) },
): (T) -> Unit {
    val context = LocalContext.current
    val perform by rememberUpdatedState(action)
    var pending by pendingState
    val permission = rememberLauncherForActivityResult(RequestPermission()) { granted ->
        val value = pending
        pending = null
        if (granted && value != null) perform(value)
        else if (!granted) Toast.makeText(context, denied, Toast.LENGTH_SHORT).show()
    }
    return { value ->
        if (Build.VERSION.SDK_INT >= 29 ||
            ContextCompat.checkSelfPermission(context, Manifest.permission.WRITE_EXTERNAL_STORAGE) == PackageManager.PERMISSION_GRANTED
        ) {
            perform(value)
        } else if (pending == null) {
            pending = value
            permission.launch(Manifest.permission.WRITE_EXTERNAL_STORAGE)
        }
    }
}
