package com.papereraser.android.feature.mistakes

internal data class MistakeCountInput(val practiceText: String, val correctText: String) {
    val practice: Int? get() = parse(practiceText)
    val correct: Int? get() = parse(correctText)

    val error: String?
        get() {
            val practice = practice ?: return "做题次数必须是 0 到 ${Int.MAX_VALUE} 之间的整数"
            val correct = correct ?: return "做对次数必须是 0 到 ${Int.MAX_VALUE} 之间的整数"
            return if (correct > practice) "做对次数不能大于做题次数" else null
        }

    fun stepPractice(delta: Int): MistakeCountInput {
        val practice = practice ?: return this
        val correct = correct ?: return this
        val next = step(practice, delta)
        return copy(
            practiceText = next.toString(),
            correctText = if (delta < 0 && correct > next) next.toString() else correctText,
        )
    }

    fun stepCorrect(delta: Int): MistakeCountInput {
        val practice = practice ?: return this
        val correct = correct ?: return this
        val next = step(correct, delta)
        return copy(
            practiceText = if (delta > 0 && next > practice) next.toString() else practiceText,
            correctText = next.toString(),
        )
    }

    private fun parse(text: String): Int? =
        text.ifEmpty { "0" }.toIntOrNull()?.takeIf { it >= 0 }

    private fun step(count: Int, delta: Int): Int =
        (count.toLong() + delta).coerceIn(0L, Int.MAX_VALUE.toLong()).toInt()
}
