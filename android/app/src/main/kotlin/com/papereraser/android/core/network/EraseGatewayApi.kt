package com.papereraser.android.core.network

import com.papereraser.android.core.imaging.PreUploadPreparationReport
import com.papereraser.android.core.model.ApiErrorDto
import com.papereraser.android.core.model.AuthSessionDto
import com.papereraser.android.core.model.AuthUserDto
import com.papereraser.android.core.model.EraseMode
import com.papereraser.android.core.model.EraseResponseDto
import com.papereraser.android.core.model.ExportMistakePdfRequestDto
import com.papereraser.android.core.model.HealthStatusDto
import com.papereraser.android.core.model.ImageFormat
import com.papereraser.android.core.model.InviteLoginRequestDto
import com.papereraser.android.core.model.LoginRequestDto
import com.papereraser.android.core.model.MistakeDeleteResponseDto
import com.papereraser.android.core.model.MistakeItemDto
import com.papereraser.android.core.model.MistakeListResponseDto
import com.papereraser.android.core.model.MistakeMetaDto
import com.papereraser.android.core.model.PreprocessOptionsDto
import com.papereraser.android.core.model.UpdateMistakeRequestDto

/**
 * Binary upload payload produced by `PreUploadImagePreparer` after client-side
 * EXIF orientation correction, HEIC->JPEG transcoding, and long-edge downscaling.
 */
data class PreparedUploadPayload(
    val bytes: ByteArray,
    val format: ImageFormat,
    val filename: String,
    val widthPx: Int,
    val heightPx: Int,
) {
    val sizeBytes: Int get() = bytes.size

    override fun equals(other: Any?): Boolean {
        if (this === other) return true
        if (other !is PreparedUploadPayload) return false
        return bytes.contentEquals(other.bytes) &&
            format == other.format &&
            filename == other.filename &&
            widthPx == other.widthPx &&
            heightPx == other.heightPx
    }

    override fun hashCode(): Int {
        var result = bytes.contentHashCode()
        result = 31 * result + format.hashCode()
        result = 31 * result + filename.hashCode()
        result = 31 * result + widthPx
        result = 31 * result + heightPx
        return result
    }
}

data class SubmitEraseRequest(
    val payload: PreparedUploadPayload,
    /**
     * Optional client-generated task ID sent on upload so if the Android app is
     * backgrounded mid-request, it can recover via `GET /api/v1/tasks/{taskId}`.
     */
    val clientTaskId: String? = null,
    /** Phase 1 locks this to `EraseMode.RAW_ERASE`; reserved seam for Phase 2. */
    val mode: EraseMode = EraseMode.RAW_ERASE,
    val preprocessOptions: PreprocessOptionsDto = PreprocessOptionsDto(),
) {
    companion object {
        fun fromPreparationReport(
            report: PreUploadPreparationReport,
            clientTaskId: String? = null,
            mode: EraseMode = EraseMode.RAW_ERASE,
        ): SubmitEraseRequest = SubmitEraseRequest(
            payload = report.payload,
            clientTaskId = clientTaskId,
            mode = mode,
            preprocessOptions = report.recommendedPreprocessOptions,
        )
    }
}

data class MistakeListQuery(
    val trashed: Boolean = false,
    val category: String? = null,
    val tags: List<String> = emptyList(),
    val minPracticeCount: Int? = null,
    val maxPracticeCount: Int? = null,
    val minCorrectCount: Int? = null,
    val maxCorrectCount: Int? = null,
    val limit: Int = 100,
    val offset: Int = 0,
)

data class CreateMistakeRequest(
    val payload: PreparedUploadPayload,
    val category: String,
    val tags: List<String> = emptyList(),
    val title: String = "",
    val practiceCount: Int = 0,
    val correctCount: Int = 0,
)

data class ExportedPdfResponse(
    val bytes: ByteArray,
    val filename: String,
    val pageCount: Int,
    val itemCount: Int,
)

sealed interface GatewayResult<out T> {
    data class Success<T>(val data: T) : GatewayResult<T>
    data class Failure(
        val error: ApiErrorDto,
        val httpStatusCode: Int? = null,
    ) : GatewayResult<Nothing>
}

/**
 * Sole network gateway port for the Android client.
 *
 * JSON and uploads go through the Paper Eraser backend gateway.
 */
interface EraseGatewayApi {
    /** Return a client scoped to this endpoint and the supplied session. */
    fun withSessionBearer(bearerToken: String?): EraseGatewayApi

    suspend fun loginWithPassword(request: LoginRequestDto): GatewayResult<AuthSessionDto>
    suspend fun loginWithInviteCode(request: InviteLoginRequestDto): GatewayResult<AuthSessionDto>
    suspend fun fetchCurrentUser(): GatewayResult<AuthUserDto>
    suspend fun logout(): GatewayResult<Unit>

    /** `GET /api/v1/health` — fetch readiness, active modes, URL prefix & upload constraints. */
    suspend fun checkHealth(): GatewayResult<HealthStatusDto>

    /** `POST /api/v1/erase` — multipart upload of pre-compressed paper photo. */
    suspend fun submitErase(request: SubmitEraseRequest): GatewayResult<EraseResponseDto>

    suspend fun submitErase(request: SubmitEraseRequest, onUploaded: () -> Unit): GatewayResult<EraseResponseDto> {
        onUploaded()
        return submitErase(request)
    }

    /** `GET /api/v1/tasks/{task_id}` — recover task result after app backgrounding/reconnect. */
    suspend fun getTaskResult(taskId: String): GatewayResult<EraseResponseDto>

    /** `GET /api/v1/artifacts/{artifact_id}` (or absolute resolved URL) — download image bytes. */
    suspend fun downloadArtifact(artifactUrl: String): GatewayResult<ByteArray>

    suspend fun fetchMistakeMeta(): GatewayResult<MistakeMetaDto> = mistakesUnavailable()
    suspend fun createMistake(request: CreateMistakeRequest): GatewayResult<MistakeItemDto> = mistakesUnavailable()
    suspend fun listMistakes(query: MistakeListQuery = MistakeListQuery()): GatewayResult<MistakeListResponseDto> =
        mistakesUnavailable()
    suspend fun getMistake(mistakeId: String): GatewayResult<MistakeItemDto> = mistakesUnavailable()
    suspend fun downloadMistakeImage(imageUrl: String): GatewayResult<ByteArray> = mistakesUnavailable()
    suspend fun updateMistake(mistakeId: String, request: UpdateMistakeRequestDto): GatewayResult<MistakeItemDto> =
        mistakesUnavailable()
    suspend fun trashMistake(mistakeId: String): GatewayResult<MistakeItemDto> = mistakesUnavailable()
    suspend fun restoreMistake(mistakeId: String): GatewayResult<MistakeItemDto> = mistakesUnavailable()
    suspend fun deleteMistakePermanently(mistakeId: String): GatewayResult<MistakeDeleteResponseDto> =
        mistakesUnavailable()
    suspend fun exportMistakesPdf(request: ExportMistakePdfRequestDto): GatewayResult<ExportedPdfResponse> =
        mistakesUnavailable()

    private fun mistakesUnavailable() = GatewayResult.Failure(
        ApiErrorDto("NOT_IMPLEMENTED", "Mistake book is unavailable on this gateway.", false),
    )
}
