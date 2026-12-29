package com.papereraser.android.feature.mistakes

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Close
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import com.papereraser.android.core.model.MistakeItemDto

@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun MistakeDetailScreen(item: MistakeItemDto, state: MistakeBookUiState, vm: MistakeBookViewModel) {
    var fullImage by remember(item.id) { mutableStateOf(false) }
    val imageKey = item.imageUrl to state.imageCacheVersion
    val saveImage = rememberMistakeImageStorageAction { id ->
        vm.state.value.selectedDetail?.takeIf { it.id == id }?.let(vm::downloadMistakeImage)
    }
    Column(Modifier.fillMaxSize()) {
        TopAppBar(
            title = { Text("错题详情") },
            navigationIcon = {
                IconButton({ vm.dispatch(MistakeBookIntent.BackToList) }) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "返回错题本") }
            },
            windowInsets = WindowInsets(0),
        )
        Column(
            Modifier.weight(1f).verticalScroll(rememberScrollState()).padding(horizontal = 16.dp).padding(bottom = 24.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            MistakeImage("错题大图，点击放大", Modifier.fillMaxWidth().height(260.dp).clickable { fullImage = true },
                imageKey, 1280) { vm.loadImage(item.imageUrl) }
            MistakeForm(
                item, MistakeFormValues(item.category, item.tags, item.title, item.practiceCount, item.correctCount),
                state.meta, enabled = true, submitLabel = "保存修改",
            ) { category, tags, title, practice, correct ->
                vm.updateMistakeDetails(item.id, title, category, tags, practice, correct)
            }
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                OutlinedButton({ saveImage(item.id) }) { Text("保存到相册") }
                TextButton({ vm.trashMistake(item.id) }) { Text("移入回收站") }
            }
        }
    }
    if (fullImage) {
        Dialog(onDismissRequest = { fullImage = false }, properties = DialogProperties(usePlatformDefaultWidth = false)) {
            Surface(Modifier.fillMaxSize().safeDrawingPadding()) {
                Column(Modifier.padding(12.dp)) {
                    IconButton({ fullImage = false }, Modifier.align(Alignment.End)) {
                        Icon(Icons.Default.Close, "关闭大图")
                    }
                    MistakeImage("错题大图", Modifier.weight(1f).fillMaxWidth(), imageKey, 2048) { vm.loadImage(item.imageUrl) }
                }
            }
        }
    }
}
