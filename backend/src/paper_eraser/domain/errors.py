"""Domain and provider error hierarchy with explicit retry semantics."""

from __future__ import annotations

from paper_eraser.domain.enums import ErrorCode


class PaperEraserError(Exception):
    """Base exception for all Paper Eraser domain and infrastructure errors."""

    def __init__(
        self,
        message: str,
        *,
        code: ErrorCode,
        retryable: bool = False,
        provider_request_id: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.retryable = retryable
        self.provider_request_id = provider_request_id


class ConfigurationError(PaperEraserError):
    """Raised when required configuration is missing or invalid."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code=ErrorCode.CONFIGURATION_ERROR, retryable=False)


class InvalidImageError(PaperEraserError):
    """Raised when uploaded image bytes or format fail validation."""

    def __init__(self, message: str, *, code: ErrorCode = ErrorCode.INVALID_IMAGE) -> None:
        super().__init__(message, code=code, retryable=False)


class UnsupportedModeError(PaperEraserError):
    """Raised when a requested EraseMode has no registered strategy (e.g., Phase 2)."""

    def __init__(self, mode: str) -> None:
        super().__init__(
            f"Erase mode '{mode}' is not supported in Phase 1.",
            code=ErrorCode.UNSUPPORTED_MODE,
            retryable=False,
        )


class PreprocessingError(PaperEraserError):
    """Raised when the image preprocessing stage fails."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code=ErrorCode.PREPROCESSING_FAILED, retryable=False)


class EraserProviderError(PaperEraserError):
    """Base exception for external or mock handwriting erasure provider failures."""


class InsufficientBalanceError(EraserProviderError):
    """Fail-fast error for provider quota/balance exhaustion (TextIn code 40003)."""

    def __init__(self, message: str, *, provider_request_id: str | None = None) -> None:
        super().__init__(
            message,
            code=ErrorCode.PROVIDER_INSUFFICIENT_BALANCE,
            retryable=False,
            provider_request_id=provider_request_id,
        )


class ProviderAuthError(EraserProviderError):
    """Fail-fast error for 401/403 authentication or permission errors."""

    def __init__(self, message: str, *, provider_request_id: str | None = None) -> None:
        super().__init__(
            message,
            code=ErrorCode.PROVIDER_AUTH_ERROR,
            retryable=False,
            provider_request_id=provider_request_id,
        )


class ProviderClientError(EraserProviderError):
    """Fail-fast error for non-retryable 4xx client errors from provider."""

    def __init__(self, message: str, *, provider_request_id: str | None = None) -> None:
        super().__init__(
            message,
            code=ErrorCode.PROVIDER_CLIENT_ERROR,
            retryable=False,
            provider_request_id=provider_request_id,
        )


class ProviderTransientError(EraserProviderError):
    """Retryable error for network timeouts or 5xx upstream failures."""

    def __init__(self, message: str, *, provider_request_id: str | None = None) -> None:
        super().__init__(
            message,
            code=ErrorCode.PROVIDER_TRANSIENT_ERROR,
            retryable=True,
            provider_request_id=provider_request_id,
        )


class ProviderResponseInvalidError(EraserProviderError):
    """Raised when upstream provider returns malformed JSON or invalid base64 image."""

    def __init__(self, message: str, *, provider_request_id: str | None = None) -> None:
        super().__init__(
            message,
            code=ErrorCode.PROVIDER_RESPONSE_INVALID,
            retryable=False,
            provider_request_id=provider_request_id,
        )


class ArtifactNotFoundError(PaperEraserError):
    """Raised when a requested ephemeral image artifact cannot be found or has expired."""

    def __init__(self, artifact_id: str) -> None:
        super().__init__(
            f"Artifact '{artifact_id}' not found or expired.",
            code=ErrorCode.ARTIFACT_NOT_FOUND,
            retryable=False,
        )


class TaskNotFoundError(PaperEraserError):
    """Raised when a requested erasure task cannot be found or has expired."""

    def __init__(self, task_id: str) -> None:
        super().__init__(
            f"Task '{task_id}' not found or expired.",
            code=ErrorCode.TASK_NOT_FOUND,
            retryable=False,
        )


class TaskConflictError(PaperEraserError):
    """Raised when a client-supplied task_id already exists and has not expired."""

    def __init__(self, task_id: str) -> None:
        super().__init__(
            f"Task '{task_id}' already exists.",
            code=ErrorCode.TASK_ALREADY_EXISTS,
            retryable=False,
        )


class UnauthorizedError(PaperEraserError):
    def __init__(self) -> None:
        super().__init__("Missing or invalid credentials.", code=ErrorCode.UNAUTHORIZED)


class MistakeNotFoundError(PaperEraserError):
    def __init__(self) -> None:
        super().__init__("Mistake not found.", code=ErrorCode.MISTAKE_NOT_FOUND)


class InvalidMistakeRequestError(PaperEraserError):
    def __init__(self, message: str) -> None:
        super().__init__(message, code=ErrorCode.INVALID_MISTAKE_REQUEST)


class MistakeConflictError(PaperEraserError):
    def __init__(self, message: str) -> None:
        super().__init__(message, code=ErrorCode.MISTAKE_CONFLICT)


class MistakeQuotaExceededError(PaperEraserError):
    def __init__(self, message: str) -> None:
        super().__init__(message, code=ErrorCode.MISTAKE_QUOTA_EXCEEDED)
