package com.papereraser.android.feature.mistakes

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.papereraser.android.core.model.MistakeItemDto
import java.time.Instant
import java.time.ZoneId

@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun MistakeTrashScreen(state: MistakeBookUiState, vm: MistakeBookViewModel) {
    var filterOpen by remember { mutableStateOf(false) }
    var confirmDeletion by remember { mutableStateOf<MistakeItemDto?>(null) }
    Column(Modifier.fillMaxSize()) {
        TopAppBar(
            title = { Text("回收站") },
            navigationIcon = {
                IconButton({ vm.dispatch(MistakeBookIntent.BackToList) }) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "返回错题本") }
            },
            actions = {
                MistakeFilterButton(state.trashFilter.isActive) { filterOpen = true }
                IconButton({ vm.dispatch(MistakeBookIntent.Refresh) }) { Icon(Icons.Default.Refresh, "刷新回收站") }
            },
            windowInsets = WindowInsets(0),
        )
        Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text("移入回收站的错题仅在此处显示，恢复后会重新出现在错题本。",
                style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
            AppliedMistakeFilters(state.trashFilter, vm::resetTrashFilter)
        }
        if (state.isLoadingTrash) LinearProgressIndicator(Modifier.fillMaxWidth().padding(top = 8.dp))
        if (state.trashItems.isEmpty() && !state.isLoadingTrash) {
            Box(Modifier.weight(1f).fillMaxWidth(), contentAlignment = Alignment.Center) {
                Text(if (state.trashFilter.isActive) "没有符合条件的错题" else "回收站为空")
            }
        } else {
            LazyColumn(
                Modifier.weight(1f), contentPadding = PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                items(state.trashItems, key = { it.id }) { item ->
                    MistakeCard(item, state.imageCacheVersion, vm) {
                        item.deletedAtEpochS?.let { epoch ->
                            val date = Instant.ofEpochSecond(epoch).atZone(ZoneId.systemDefault()).toLocalDate()
                            Text("加入回收站：$date", style = MaterialTheme.typography.bodySmall)
                        }
                        Row(Modifier.fillMaxWidth(), Arrangement.End) {
                            TextButton({ confirmDeletion = item }) {
                                Text("彻底删除", color = MaterialTheme.colorScheme.error)
                            }
                            FilledTonalButton({ vm.restoreMistake(item.id) }) { Text("恢复") }
                        }
                    }
                }
            }
        }
    }
    if (filterOpen) MistakeFilterSheet(state.trashFilter, state.meta, vm::applyTrashFilter) { filterOpen = false }
    confirmDeletion?.let { item ->
        AlertDialog(
            onDismissRequest = { confirmDeletion = null },
            title = { Text("彻底删除错题？") },
            text = { Text("删除后，这道错题和图片将无法恢复。") },
            confirmButton = {
                TextButton({
                    confirmDeletion = null
                    vm.deletePermanently(item.id)
                }) { Text("彻底删除", color = MaterialTheme.colorScheme.error) }
            },
            dismissButton = { TextButton({ confirmDeletion = null }) { Text("取消") } },
        )
    }
}
