package com.papereraser.android.feature.mistakes

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.ArrowDownward
import androidx.compose.material.icons.filled.ArrowUpward
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Description
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.papereraser.android.R
import com.papereraser.android.core.model.PdfLayoutMode

@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun MistakePdfExportSheet(state: MistakeBookUiState, vm: MistakeBookViewModel, onDismiss: () -> Unit) {
    var layout by rememberSaveable { mutableStateOf(PdfLayoutMode.SINGLE_COLUMN) }
    var title by rememberSaveable { mutableStateOf("") }
    val savePdf = rememberStorageAction<MistakeBookIntent.ExportPdf>(
        "需要存储权限才能保存 PDF", vm::dispatch,
    )
    val enabled = !state.isExportingPdf
    ModalBottomSheet(onDismissRequest = onDismiss) {
        Column(
            Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 20.dp).padding(bottom = 24.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Text("生成 A4 PDF", style = MaterialTheme.typography.headlineSmall)
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                PdfLayoutCard("一栏布局", layout == PdfLayoutMode.SINGLE_COLUMN, enabled, Modifier.weight(1f)) {
                    layout = PdfLayoutMode.SINGLE_COLUMN
                }
                PdfLayoutCard("两栏布局", layout == PdfLayoutMode.TWO_COLUMN, enabled, Modifier.weight(1f)) {
                    layout = PdfLayoutMode.TWO_COLUMN
                }
            }
            OutlinedTextField(title, { if (it.length <= 120) title = it }, Modifier.fillMaxWidth(),
                label = { Text("卷头标题（选填）") }, enabled = enabled, singleLine = true)
            Text("出题顺序 · ${state.selectedIds.size} 题", style = MaterialTheme.typography.titleSmall)
            state.selectedIds.forEachIndexed { index, id ->
                val item = state.selectedItems[id]
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    val name = item?.title?.ifBlank { item.category }.orEmpty()
                    Text("${index + 1}. $name", Modifier.weight(1f), maxLines = 2, overflow = TextOverflow.Ellipsis)
                    IconButton({ vm.moveSelectedItem(id, -1) }, enabled = enabled && index > 0) {
                        Icon(Icons.Default.ArrowUpward, "上移第 ${index + 1} 题")
                    }
                    IconButton({ vm.moveSelectedItem(id, 1) }, enabled = enabled && index < state.selectedIds.lastIndex) {
                        Icon(Icons.Default.ArrowDownward, "下移第 ${index + 1} 题")
                    }
                    IconButton({ vm.removeSelectedItem(id) }, enabled = enabled) {
                        Icon(Icons.Default.Close, "移除第 ${index + 1} 题")
                    }
                }
            }
            if (state.isExportingPdf) LinearProgressIndicator(Modifier.fillMaxWidth())
            Button(
                { savePdf(MistakeBookIntent.ExportPdf(layout, title)) }, Modifier.fillMaxWidth(),
                enabled = enabled && state.selectedIds.isNotEmpty(),
            ) { Text(if (state.isExportingPdf) "正在生成并保存…" else "生成并保存 PDF") }
            state.lastExportedPdf?.let { exported ->
                Card(Modifier.fillMaxWidth(), colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.secondaryContainer)) {
                    Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                        Text(stringResource(R.string.mistake_pdf_saved), style = MaterialTheme.typography.titleSmall)
                        Text("${exported.savedDisplayName ?: exported.asset.suggestedFilename} · ${exported.asset.pageCount} 页",
                            style = MaterialTheme.typography.bodySmall)
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
                            TextButton(vm::openLastExportedPdf) { Text(stringResource(R.string.mistake_pdf_open)) }
                            TextButton(vm::shareLastExportedPdf) { Text(stringResource(R.string.mistake_pdf_share)) }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun PdfLayoutCard(label: String, selected: Boolean, enabled: Boolean, modifier: Modifier, choose: () -> Unit) {
    OutlinedCard(
        choose, modifier, enabled,
        colors = CardDefaults.outlinedCardColors(
            containerColor = if (selected) MaterialTheme.colorScheme.primaryContainer else MaterialTheme.colorScheme.surface,
        ),
    ) {
        Row(Modifier.padding(10.dp), horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
            Icon(Icons.Default.Description, null, Modifier.size(18.dp))
            Text(label, style = MaterialTheme.typography.bodyMedium)
        }
    }
}
