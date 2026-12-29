package com.papereraser.android.feature.mistakes

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import com.papereraser.android.core.model.MistakeMetaDto

internal val countKeyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number)

@OptIn(ExperimentalMaterial3Api::class, ExperimentalLayoutApi::class)
@Composable
internal fun MistakeFilterSheet(
    applied: MistakeFilterState,
    meta: MistakeMetaDto,
    onApply: (MistakeFilterState) -> Unit,
    onDismiss: () -> Unit,
) {
    var category by remember(applied) { mutableStateOf(applied.category) }
    var tags by remember(applied) { mutableStateOf(applied.selectedTags) }
    var practiceMin by remember(applied) { mutableStateOf(applied.minPracticeCount?.toString().orEmpty()) }
    var practiceMax by remember(applied) { mutableStateOf(applied.maxPracticeCount?.toString().orEmpty()) }
    var correctMin by remember(applied) { mutableStateOf(applied.minCorrectCount?.toString().orEmpty()) }
    var correctMax by remember(applied) { mutableStateOf(applied.maxCorrectCount?.toString().orEmpty()) }
    val draft = MistakeFilterState(category, tags, practiceMin.toIntOrNull(), practiceMax.toIntOrNull(),
        correctMin.toIntOrNull(), correctMax.toIntOrNull())
    val valid = draft.isValid && listOf(practiceMin, practiceMax, correctMin, correctMax)
        .all { it.isEmpty() || it.toIntOrNull() != null }

    ModalBottomSheet(onDismissRequest = onDismiss) {
        Column(
            Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 20.dp).padding(bottom = 24.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Text("筛选错题", style = MaterialTheme.typography.headlineSmall)
            Text("学科分类", style = MaterialTheme.typography.titleSmall)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                FilterChip(category == null, { category = null }, { Text("全部分类") })
                (meta.categories + listOfNotNull(applied.category)).distinct().forEach { name ->
                    FilterChip(category == name, { category = name }, { Text(name) })
                }
            }
            Text("标签（同时包含所选标签）", style = MaterialTheme.typography.titleSmall)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                (meta.tags + applied.selectedTags).distinct().forEach { name ->
                    FilterChip(
                        name in tags, { tags = if (name in tags) tags - name else tags + name }, { Text(name) },
                        enabled = name in tags || tags.size < MAX_MISTAKE_TAGS,
                    )
                }
            }
            CountRange("做题次数", practiceMin, practiceMax, { practiceMin = it }, { practiceMax = it })
            CountRange("做对次数", correctMin, correctMax, { correctMin = it }, { correctMax = it })
            Row(Modifier.fillMaxWidth(), Arrangement.spacedBy(12.dp), Alignment.CenterVertically) {
                OutlinedButton({
                    category = null
                    tags = emptySet()
                    practiceMin = ""
                    practiceMax = ""
                    correctMin = ""
                    correctMax = ""
                }) { Text("清空条件") }
                Button({ onApply(draft); onDismiss() }, Modifier.weight(1f), enabled = valid) { Text("确认筛选") }
            }
        }
    }
}

@Composable
private fun CountRange(label: String, min: String, max: String, changeMin: (String) -> Unit, changeMax: (String) -> Unit) {
    val minValue = min.toIntOrNull()
    val maxValue = max.toIntOrNull()
    val invalid = (min.isNotEmpty() && minValue == null) || (max.isNotEmpty() && maxValue == null) ||
        (minValue != null && maxValue != null && minValue > maxValue)
    Text(label, style = MaterialTheme.typography.titleSmall)
    Row(Modifier.fillMaxWidth(), Arrangement.spacedBy(12.dp)) {
        OutlinedTextField(min, { if (it.all { c -> c in '0'..'9' }) changeMin(it) },
            Modifier.weight(1f), label = { Text("最少") }, singleLine = true, isError = invalid, keyboardOptions = countKeyboardOptions)
        OutlinedTextField(max, { if (it.all { c -> c in '0'..'9' }) changeMax(it) },
            Modifier.weight(1f), label = { Text("最多") }, singleLine = true, isError = invalid, keyboardOptions = countKeyboardOptions)
    }
    if (invalid) Text("请输入有效次数，最少不能大于最多", color = MaterialTheme.colorScheme.error)
}

@Composable
internal fun AppliedMistakeFilters(filter: MistakeFilterState, clear: () -> Unit) {
    if (!filter.isActive) return
    val labels = buildList {
        filter.category?.let(::add)
        addAll(filter.selectedTags)
        if (filter.minPracticeCount != null || filter.maxPracticeCount != null) {
            add("做题 ${filter.minPracticeCount ?: 0}–${filter.maxPracticeCount ?: "不限"} 次")
        }
        if (filter.minCorrectCount != null || filter.maxCorrectCount != null) {
            add("做对 ${filter.minCorrectCount ?: 0}–${filter.maxCorrectCount ?: "不限"} 次")
        }
    }
    Surface(color = MaterialTheme.colorScheme.secondaryContainer, shape = MaterialTheme.shapes.medium) {
        Row(Modifier.fillMaxWidth().padding(start = 12.dp, end = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(labels.joinToString(" · "), Modifier.weight(1f), style = MaterialTheme.typography.bodySmall)
            TextButton(clear) { Text("清空") }
        }
    }
}
