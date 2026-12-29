package com.papereraser.android.feature.mistakes

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Remove
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import com.papereraser.android.core.model.MistakeMetaDto

@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun SaveMistakeSheet(draft: PendingMistakeDraft, state: MistakeBookUiState, vm: MistakeBookViewModel) {
    val isSaving by rememberUpdatedState(state.isSavingDraft)
    val sheetState = rememberModalBottomSheetState(
        skipPartiallyExpanded = true,
        confirmValueChange = { it != SheetValue.Hidden || !isSaving },
    )
    ModalBottomSheet(onDismissRequest = vm::dismissSaveDraft, sheetState = sheetState) {
        Column(
            Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 20.dp).padding(bottom = 24.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Text("存入错题本", style = MaterialTheme.typography.headlineSmall)
            MistakeImage("待保存的错题", Modifier.fillMaxWidth().height(164.dp), draft, 640) { draft.imageBytes }
            Text("${draft.widthPx} × ${draft.heightPx}", style = MaterialTheme.typography.labelMedium)
            MistakeForm(
                draft, MistakeFormValues(), state.meta, !isSaving,
                if (isSaving) "正在保存…" else "保存错题", vm::submitNewMistake,
            )
        }
    }
}

internal data class MistakeFormValues(
    val category: String = "",
    val tags: List<String> = emptyList(),
    val title: String = "",
    val practice: Int = 0,
    val correct: Int = 0,
)

private enum class CustomField(val label: String, val maxLength: Int) {
    CATEGORY("分类", 32),
    TAG("标签", 24),
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun MistakeForm(
    resetKey: Any,
    initial: MistakeFormValues,
    meta: MistakeMetaDto,
    enabled: Boolean,
    submitLabel: String,
    submit: (category: String, tags: List<String>, title: String, practice: Int, correct: Int) -> Unit,
) {
    var category by rememberSaveable(resetKey) { mutableStateOf(initial.category) }
    var selectedTags by rememberSaveable(resetKey) { mutableStateOf(ArrayList(initial.tags)) }
    var title by rememberSaveable(resetKey) { mutableStateOf(initial.title) }
    var practiceText by rememberSaveable(resetKey) { mutableStateOf(initial.practice.toString()) }
    var correctText by rememberSaveable(resetKey) { mutableStateOf(initial.correct.toString()) }
    var custom by rememberSaveable(resetKey) { mutableStateOf<CustomField?>(null) }
    val counts = MistakeCountInput(practiceText, correctText)
    Text("学科分类", style = MaterialTheme.typography.titleSmall)
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        (meta.categories + category).filter { it.isNotBlank() }.distinct().forEach { option ->
            FilterChip(category == option, { category = option },
                label = { Text(option) }, enabled = enabled)
        }
        AssistChip({ custom = CustomField.CATEGORY }, { Text("自定义分类") }, enabled = enabled)
    }
    Text("标签", style = MaterialTheme.typography.titleSmall)
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        (meta.tags + selectedTags).distinct().forEach { tag ->
            FilterChip(tag in selectedTags, {
                selectedTags = ArrayList(if (tag in selectedTags) selectedTags - tag else selectedTags + tag)
            }, { Text(tag) }, enabled = enabled && (tag in selectedTags || selectedTags.size < MAX_MISTAKE_TAGS))
        }
        AssistChip({ custom = CustomField.TAG }, { Text("新标签") }, enabled = enabled && selectedTags.size < MAX_MISTAKE_TAGS)
    }
    OutlinedTextField(title, { if (it.length <= 120) title = it },
        label = { Text("标题或备注（选填）") }, modifier = Modifier.fillMaxWidth(), enabled = enabled, maxLines = 3)
    val countError = counts.error
    val canStep = enabled && counts.practice != null && counts.correct != null
    CounterRow("做题次数", practiceText, counts.practice, enabled, canStep, { practiceText = it }) { delta ->
        val next = counts.stepPractice(delta)
        practiceText = next.practiceText
        correctText = next.correctText
    }
    CounterRow("做对次数", correctText, counts.correct, enabled, canStep, { correctText = it }) { delta ->
        val next = counts.stepCorrect(delta)
        practiceText = next.practiceText
        correctText = next.correctText
    }
    if (countError != null) Text(countError, color = MaterialTheme.colorScheme.error)
    if (!enabled) LinearProgressIndicator(Modifier.fillMaxWidth())
    Button(
        onClick = {
            val practice = counts.practice
            val correct = counts.correct
            if (countError == null && practice != null && correct != null) {
                submit(category, selectedTags, title, practice, correct)
            }
        },
        modifier = Modifier.fillMaxWidth(),
        enabled = enabled && category.isNotBlank() && countError == null,
    ) { Text(submitLabel) }
    custom?.let { field ->
        var name by rememberSaveable(resetKey, field) { mutableStateOf("") }
        AlertDialog(
            onDismissRequest = { custom = null },
            title = { Text("添加${field.label}") },
            text = {
                OutlinedTextField(name, { if (it.length <= field.maxLength) name = it },
                    label = { Text(field.label) }, singleLine = true)
            },
            confirmButton = {
                TextButton(enabled = name.isNotBlank(), onClick = {
                    val value = name.trim()
                    if (field == CustomField.CATEGORY) category = value
                    else if (value !in selectedTags) selectedTags = ArrayList(selectedTags + value)
                    custom = null
                }) { Text("添加") }
            },
            dismissButton = { TextButton({ custom = null }) { Text("取消") } },
        )
    }
}

@Composable
private fun CounterRow(
    label: String,
    text: String,
    value: Int?,
    enabled: Boolean,
    canStep: Boolean,
    onTextChange: (String) -> Unit,
    onStep: (Int) -> Unit,
) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Text(label, Modifier.weight(1f), style = MaterialTheme.typography.titleSmall)
        OutlinedIconButton({ onStep(-1) }, enabled = canStep && value != null && value > 0) {
            Icon(Icons.Default.Remove, "减少$label")
        }
        OutlinedTextField(
            text,
            { input -> onTextChange(input.filter { it in '0'..'9' }) },
            modifier = Modifier.width(88.dp).padding(horizontal = 4.dp).semantics { contentDescription = label },
            enabled = enabled, singleLine = true, keyboardOptions = countKeyboardOptions, isError = value == null,
        )
        OutlinedIconButton({ onStep(1) }, enabled = canStep && value != null && value < Int.MAX_VALUE) {
            Icon(Icons.Default.Add, "增加$label")
        }
    }
}
