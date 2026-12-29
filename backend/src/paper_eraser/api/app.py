"""FastAPI transport and dependency wiring for the Phase 1 gateway."""

from __future__ import annotations

import functools
import json
import logging
import re
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import replace
from typing import Any, cast

import anyio
from fastapi import APIRouter, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers
from starlette.datastructures import UploadFile as StarletteUploadFile
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.formparsers import MultiPartException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from paper_eraser.adapters.auth.rate_limiter import AuthRateLimiter
from paper_eraser.adapters.auth.sqlite_store import SqliteAuthStore
from paper_eraser.adapters.preprocessing import NoopPreprocessor
from paper_eraser.adapters.preprocessing.image_probe import probe_image_dimensions
from paper_eraser.adapters.providers import MockEraserProvider, TextInEraserProvider
from paper_eraser.adapters.storage import InMemoryArtifactStore, InMemoryTaskResultStore
from paper_eraser.api.auth import (
    AUTH_INVITE,
    AUTH_LOGIN,
    AUTH_LOGOUT,
    AUTH_ME,
    GATEWAY_SECURITY,
    AuthPrincipal,
    build_auth_router,
    resolve_principal,
)
from paper_eraser.api.mistakes import build_mistake_router
from paper_eraser.api.routes import (
    ROUTE_ARTIFACTS,
    ROUTE_ERASE,
    ROUTE_HEALTH,
    ROUTE_MISTAKES,
    ROUTE_TASKS,
    EraseGatewayController,
)
from paper_eraser.api.schemas import ApiErrorDTO, EraseResponseDTO, HealthStatusDTO
from paper_eraser.api.worker import run_request_worker
from paper_eraser.config import AppSettings, load_dotenv_into_env
from paper_eraser.domain.enums import EraseMode, ErrorCode, ImageFormat
from paper_eraser.domain.errors import (
    ConfigurationError,
    InvalidImageError,
    InvalidMistakeRequestError,
    MistakeConflictError,
    MistakeQuotaExceededError,
    PaperEraserError,
    UnsupportedModeError,
)
from paper_eraser.domain.models import (
    ClientUploadConstraints,
    NormalizedCropRect,
    PreprocessOptions,
)
from paper_eraser.pipeline import ErasePipeline
from paper_eraser.ports import ArtifactStore, EraserProvider, ImagePreprocessor, TaskResultStore
from paper_eraser.ports.auth_store import AuthStore
from paper_eraser.ports.mistake_store import MistakeStore

logger = logging.getLogger(__name__)

_UPLOAD_CHUNK_BYTES = 64 * 1024
_MULTIPART_OVERHEAD_BYTES = 256 * 1024
_MAX_MULTIPART_FILES = 1
_MAX_MULTIPART_FIELDS = 10
_AUTH_MAX_BODY_BYTES = 16 * 1024
_MISTAKE_JSON_MAX_BODY_BYTES = 64 * 1024
_TASK_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_TRUE_BOOLS = {"1", "true", "yes", "on"}
_FALSE_BOOLS = {"0", "false", "no", "off"}

_HEIF_BRANDS = {
    b"heic",
    b"heix",
    b"hevc",
    b"hevx",
    b"heim",
    b"heis",
    b"hevm",
    b"hevs",
    b"mif1",
    b"msf1",
}

_ERROR_RESPONSES = {
    ErrorCode.MISTAKE_NOT_FOUND: (404, "Mistake not found."),
    ErrorCode.INVALID_MISTAKE_REQUEST: (400, "Invalid mistake request."),
    ErrorCode.MISTAKE_CONFLICT: (409, "Mistake state conflict."),
    ErrorCode.MISTAKE_QUOTA_EXCEEDED: (413, "Mistake quota exceeded."),
    ErrorCode.INVALID_IMAGE: (400, "Invalid or unsupported image upload."),
    ErrorCode.UNAUTHORIZED: (401, "Missing or invalid credentials."),
    ErrorCode.IMAGE_TOO_LARGE: (413, "Image exceeds the upload limit."),
    ErrorCode.UNSUPPORTED_MODE: (400, "Erase mode is unsupported."),
    ErrorCode.PREPROCESSING_FAILED: (400, "Image preprocessing failed."),
    ErrorCode.ARTIFACT_NOT_FOUND: (404, "Artifact not found or expired."),
    ErrorCode.TASK_NOT_FOUND: (404, "Task not found or expired."),
    ErrorCode.TASK_ALREADY_EXISTS: (409, "Task ID already exists."),
    ErrorCode.PROVIDER_AUTH_ERROR: (502, "Erase provider authentication failed."),
    ErrorCode.PROVIDER_CLIENT_ERROR: (502, "Erase provider rejected the request."),
    ErrorCode.PROVIDER_RESPONSE_INVALID: (502, "Erase provider response was invalid."),
    ErrorCode.PROVIDER_INSUFFICIENT_BALANCE: (503, "Erase provider has insufficient balance."),
    ErrorCode.PROVIDER_TRANSIENT_ERROR: (503, "Erase provider is temporarily unavailable."),
    ErrorCode.CONFIGURATION_ERROR: (500, "Erase gateway is misconfigured."),
}


def _is_mistake_route(path: str) -> bool:
    return path == ROUTE_MISTAKES or path.startswith(f"{ROUTE_MISTAKES}/")


class _RequestBodyTooLargeError(StarletteHTTPException):
    """Internal sentinel raised while streaming an oversized request body."""

    def __init__(self) -> None:
        # FastAPI wraps non-HTTP exceptions during multipart parsing as a 400.
        super().__init__(413)


class _GatewayGuardMiddleware:
    """Authenticate protected requests and limit request bodies before parsing."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        max_body_bytes: int,
        max_in_flight_erases: int,
        settings: AppSettings,
        auth_store: AuthStore,
        protect_business_routes: bool,
    ) -> None:
        self.app = app
        self._max_body_bytes = max_body_bytes
        self._pdf_export_limiter = anyio.CapacityLimiter(1)
        self._upload_slots = anyio.CapacityLimiter(max_in_flight_erases)
        self._access_token = settings.gateway_access_token.encode()
        self._jwt_secret = settings.auth_jwt_secret
        self._auth_store = auth_store
        self._protect_business_routes = protect_business_routes
        self._root_path = settings.api_root_path
        self._auth_limiter = AuthRateLimiter(
            settings.auth_rate_limit_max_attempts, settings.auth_rate_limit_window_seconds
        )

    async def _check_auth(self, scope: Scope, path: str, auth_entry: bool) -> JSONResponse | None:
        if auth_entry:
            # Uvicorn resolves the client address only for configured proxy peers.
            client = scope.get("client")
            retry_after = self._auth_limiter.check(client[0] if client else "")
            if retry_after is not None:
                return _api_error_response(
                    429, ErrorCode.RATE_LIMITED.value,
                    "Too many authentication attempts. Please retry later.",
                    retryable=True, headers={"Retry-After": str(retry_after)},
                )

        business_route = (
            _is_mistake_route(path) or path == ROUTE_ERASE
            or path.startswith((f"{ROUTE_TASKS}/", f"{ROUTE_ARTIFACTS}/"))
        )
        if path in {AUTH_ME, AUTH_LOGOUT} or (business_route and self._protect_business_routes):
            principal = await run_in_threadpool(
                resolve_principal, Headers(scope=scope), self._access_token,
                self._jwt_secret, self._auth_store,
            )
            if principal is None:
                return _api_error_response(
                    401, ErrorCode.UNAUTHORIZED.value, "Missing or invalid credentials.",
                    headers={"WWW-Authenticate": "Bearer"},
                )
            scope.setdefault("state", {})["auth_principal"] = principal
        return None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope["path"]
        root_path = scope.get("root_path") or self._root_path
        scope["root_path"] = root_path
        if root_path and path.startswith(root_path + "/"):
            path = path[len(root_path):]
        is_post = scope["method"] == "POST"
        auth_entry = is_post and path in {AUTH_LOGIN, AUTH_INVITE}
        auth_route = auth_entry or path in {AUTH_ME, AUTH_LOGOUT}
        erase_upload = is_post and path == ROUTE_ERASE
        mistake_upload = is_post and path == ROUTE_MISTAKES
        image_upload = erase_upload or mistake_upload
        mistake_action = (
            not image_upload and _is_mistake_route(path)
            and scope["method"] in {"POST", "PATCH", "DELETE"}
        )
        limited = image_upload or auth_route or mistake_action
        if image_upload:
            body_limit = self._max_body_bytes
            limit_code, limit_message = ErrorCode.IMAGE_TOO_LARGE, "Image exceeds the upload limit."
        elif mistake_action:
            body_limit = _MISTAKE_JSON_MAX_BODY_BYTES
            limit_code = ErrorCode.REQUEST_TOO_LARGE
            limit_message = "Mistake request exceeds the body limit."
        else:
            body_limit = _AUTH_MAX_BODY_BYTES
            limit_code = ErrorCode.REQUEST_TOO_LARGE
            limit_message = "Authentication request exceeds the body limit."
        received_bytes = 0
        response_started = False
        has_upload_slot = False

        async def limited_receive() -> Message:
            nonlocal received_bytes
            message = await receive()
            if limited and message["type"] == "http.request":
                received_bytes += len(message.get("body", b""))
                if received_bytes > body_limit:
                    raise _RequestBodyTooLargeError()
            return message

        async def tracked_send(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            rejection = await self._check_auth(scope, path, auth_entry)
            if rejection is not None:
                await rejection(scope, receive, send)
                return
            if limited:
                content_length = _parse_content_length(scope.get("headers", []))
                if content_length is not None and content_length < 0:
                    code = ErrorCode.INVALID_AUTH_REQUEST if auth_route else ErrorCode.INVALID_IMAGE
                    if mistake_action:
                        code = ErrorCode.INVALID_MISTAKE_REQUEST
                    response = _api_error_response(400, code.value, "Invalid Content-Length.")
                    await response(scope, receive, send)
                    return
                if content_length is not None and content_length > body_limit:
                    raise _RequestBodyTooLargeError()

            if image_upload:
                try:
                    self._upload_slots.acquire_nowait()
                    has_upload_slot = True
                except anyio.WouldBlock:
                    response = _api_error_response(
                        503, ErrorCode.PROVIDER_TRANSIENT_ERROR.value,
                        "Erase gateway is busy; please retry.",
                        retryable=True, headers={"Retry-After": "3"},
                    )
                    await response(scope, receive, send)
                    return

            if auth_route or mistake_action:
                # Count streamed bytes before actions that never read their request body.
                body: bytes | None = await Request(scope, limited_receive).body()

                async def replay_body() -> Message:
                    nonlocal body
                    if body is None:
                        return await receive()
                    message: Message = {"type": "http.request", "body": body, "more_body": False}
                    body = None
                    return message

                if is_post and path == f"{ROUTE_MISTAKES}/export-pdf":
                    # Keep the slot through the last ASGI send, including slow clients.
                    async with self._pdf_export_limiter:
                        await self.app(scope, replay_body, tracked_send)
                else:
                    await self.app(scope, replay_body, tracked_send)
            else:
                await self.app(scope, limited_receive, tracked_send)
        except _RequestBodyTooLargeError:
            if not response_started:
                response = _api_error_response(413, limit_code.value, limit_message)
                await response(scope, receive, send)
        except Exception:  # noqa: BLE001 - Sanitize all unexpected errors at the HTTP boundary.
            logger.error("Unexpected erase gateway error.")
            if not response_started:
                response = _api_error_response(
                    500, "INTERNAL_ERROR", "An unexpected gateway error occurred."
                )
                await response(scope, receive, send)
        finally:
            if has_upload_slot:
                self._upload_slots.release()


def _parse_content_length(headers: list[tuple[bytes, bytes]]) -> int | None:
    for name, value in headers:
        if name.lower() == b"content-length":
            try:
                return int(value.decode("ascii").strip())
            except (UnicodeDecodeError, ValueError):
                return -1
    return None


def _api_error_response(
    status_code: int,
    code: str,
    message: str,
    *,
    retryable: bool = False,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    return JSONResponse(
        ApiErrorDTO(code, message, retryable).to_dict(), status_code=status_code, headers=headers
    )


def _read_upload(file: StarletteUploadFile, limit: int) -> bytes:
    if file.size is not None and file.size > limit:
        raise InvalidImageError("Image exceeds the upload limit.", code=ErrorCode.IMAGE_TOO_LARGE)
    content = bytearray()
    while chunk := file.file.read(_UPLOAD_CHUNK_BYTES):
        if len(content) + len(chunk) > limit:
            raise InvalidImageError(
                "Image exceeds the upload limit.",
                code=ErrorCode.IMAGE_TOO_LARGE,
            )
        content.extend(chunk)
    if not content:
        raise InvalidImageError("Uploaded image is empty.")
    return bytes(content)


def _magic_format(content: bytes) -> ImageFormat | None:
    if content.startswith(b"\xff\xd8\xff"):
        return ImageFormat.JPEG
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return ImageFormat.PNG
    if content.startswith(b"RIFF") and len(content) >= 12 and content[8:12] == b"WEBP":
        return ImageFormat.WEBP
    if content.startswith(b"BM"):
        return ImageFormat.BMP
    if len(content) >= 16 and content[4:8] == b"ftyp":
        box_end = min(int.from_bytes(content[:4], "big"), len(content), 256)
        brands = {content[8:12]}
        brands.update(content[i : i + 4] for i in range(16, box_end - 3, 4))
        if not brands.intersection({b"avif", b"avis"}) and brands.intersection(_HEIF_BRANDS):
            return ImageFormat.HEIC
    return None


def _detect_and_validate_image(
    content: bytes,
    *,
    accepted_formats: tuple[ImageFormat, ...],
) -> ImageFormat:
    image_format = _magic_format(content)
    if image_format is None or image_format not in accepted_formats:
        raise InvalidImageError("Unsupported or invalid image signature.")
    if image_format is not ImageFormat.HEIC and probe_image_dimensions(content, image_format) is None:
        raise InvalidImageError("Corrupted image header or unreadable image dimensions.")
    return image_format


def _parse_bool_field(raw: Any, *, default: bool) -> bool:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return default
    if not isinstance(raw, str):
        raise InvalidImageError("Invalid boolean upload field.")
    normalized = raw.strip().lower()
    if normalized in _TRUE_BOOLS:
        return True
    if normalized in _FALSE_BOOLS:
        return False
    raise InvalidImageError("Invalid boolean upload field.")


def _parse_optional_positive_int(raw: Any) -> int | None:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    if not isinstance(raw, str):
        raise InvalidImageError("Invalid integer upload field.")
    try:
        value = int(raw.strip())
    except ValueError:
        raise InvalidImageError("Invalid integer upload field.") from None
    if value <= 0:
        raise InvalidImageError("max_long_edge_px must be positive.")
    return value


_MANUAL_ROTATIONS = {"0": 0, "90": 90, "180": 180, "270": 270}
_MAX_CROP_JSON_CHARS = 1024
_ERASE_OPENAPI_EXTRA: dict[str, Any] = {
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["file"],
                    "properties": {
                        "file": {"type": "string", "format": "binary"},
                        "mode": {"type": "string", "default": EraseMode.RAW_ERASE.value},
                        "task_id": {"type": "string", "default": "", "nullable": True},
                        "auto_orient": {"type": "boolean", "default": True},
                        "auto_crop_dewarp": {"type": "boolean", "default": True},
                        "normalize_size": {"type": "boolean", "default": True},
                        "max_long_edge_px": {
                            "type": "integer",
                            "minimum": 64,
                            "default": 2400,
                            "nullable": True,
                        },
                        "manual_rotation_degrees": {
                            "type": "integer",
                            "enum": [0, 90, 180, 270],
                            "nullable": True,
                        },
                        "manual_crop_rect": {
                            "type": "string",
                            "default": "",
                            "nullable": True,
                            "description": 'Optional JSON object with double quotes, e.g. {"left":0.05,"top":0.02,"right":0.96,"bottom":0.90}',
                        },
                    },
                }
            }
        },
    }
}


def _parse_manual_rotation(raw: object) -> int | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise InvalidImageError("Invalid manual rotation.")
    stripped = raw.strip(" \t")
    if not stripped:
        return None
    angle = _MANUAL_ROTATIONS.get(stripped)
    if angle is None:
        raise InvalidImageError("Invalid manual rotation.")
    return angle


def _crop_object(pairs: list[tuple[str, Any]]) -> NormalizedCropRect:
    fields = dict(pairs)
    if len(pairs) != 4 or fields.keys() != {"left", "top", "right", "bottom"}:
        raise InvalidImageError("Invalid crop rectangle fields.")
    rect = NormalizedCropRect(**fields)
    rect.validate()
    return rect


def _parse_manual_crop(raw: object) -> NormalizedCropRect | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise InvalidImageError("Expected a valid JSON crop rectangle.")
    if not raw.strip():
        return None
    if len(raw) > _MAX_CROP_JSON_CHARS:
        raise InvalidImageError("Expected a valid JSON crop rectangle.")
    try:
        rect = json.loads(raw, object_pairs_hook=_crop_object)
    except (ValueError, RecursionError):
        raise InvalidImageError("Invalid crop rectangle JSON.") from None
    if not isinstance(rect, NormalizedCropRect):
        raise InvalidImageError("Expected a JSON crop rectangle.")
    return rect


def _validate_task_id(raw: Any) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise InvalidImageError("Invalid task_id.")
    task_id = raw.strip()
    if not task_id:
        return None
    if _TASK_ID_RE.fullmatch(task_id) is None:
        raise InvalidImageError("Invalid task_id format.")
    return task_id


def _request_principal(request: Request) -> AuthPrincipal | None:
    return cast(AuthPrincipal | None, getattr(request.state, "auth_principal", None))


def _build_router(
    controller: EraseGatewayController,
    *,
    options: PreprocessOptions,
    constraints: ClientUploadConstraints,
    preprocess_limiter: anyio.CapacityLimiter,
    token_required: bool,
) -> APIRouter:
    router = APIRouter()
    # The middleware enforces auth before any parsing. These dependencies describe it in OpenAPI.
    security = GATEWAY_SECURITY if token_required else []

    @router.get(ROUTE_HEALTH)
    def get_health() -> HealthStatusDTO:
        return controller.get_health()

    @router.post(ROUTE_ERASE, openapi_extra=_ERASE_OPENAPI_EXTRA, dependencies=security)
    async def submit_erase(request: Request) -> EraseResponseDTO:
        try:
            form = await request.form(
                max_files=_MAX_MULTIPART_FILES,
                max_fields=_MAX_MULTIPART_FIELDS,
            )
        except MultiPartException:
            raise InvalidImageError("Invalid multipart upload.") from None

        try:
            raw_file = form.get("file")
            if not isinstance(raw_file, StarletteUploadFile):
                raise InvalidImageError("Missing uploaded file.")

            raw_mode = form.get("mode", EraseMode.RAW_ERASE.value)
            if not isinstance(raw_mode, str):
                raise UnsupportedModeError("")
            try:
                erase_mode = EraseMode(raw_mode)
            except ValueError:
                raise UnsupportedModeError(raw_mode) from None

            task_id = _validate_task_id(form.get("task_id"))
            auto_orient = _parse_bool_field(form.get("auto_orient"), default=True)
            auto_crop_dewarp = _parse_bool_field(form.get("auto_crop_dewarp"), default=True)
            normalize_size = _parse_bool_field(form.get("normalize_size"), default=True)
            max_long_edge_px = _parse_optional_positive_int(form.get("max_long_edge_px"))

            manual_rotation = _parse_manual_rotation(form.get("manual_rotation_degrees"))
            manual_crop = _parse_manual_crop(form.get("manual_crop_rect"))

            content = await run_in_threadpool(
                _read_upload,
                raw_file,
                constraints.max_upload_bytes,
            )
        finally:
            await form.close()

        image_format = _detect_and_validate_image(
            content,
            accepted_formats=constraints.accepted_input_formats,
        )
        principal = _request_principal(request)
        call = functools.partial(
            controller.submit_erase,
            content=content,
            image_format=image_format,
            filename=raw_file.filename,
            mode=erase_mode,
            task_id=task_id,
            owner_user_id=principal.user.id if principal is not None else None,
            preprocess_options=replace(
                options,
                auto_orient=auto_orient,
                manual_rotation_degrees=manual_rotation,
                manual_crop_rect=manual_crop,
                auto_crop_dewarp=auto_crop_dewarp,
                normalize_size=normalize_size,
                max_long_edge_px=max_long_edge_px or options.max_long_edge_px,
            ),
        )
        return await run_request_worker(call, limiter=preprocess_limiter)

    @router.get(f"{ROUTE_TASKS}/{{task_id}}", dependencies=security)
    def get_task(task_id: str, request: Request) -> EraseResponseDTO:
        validated = _validate_task_id(task_id)
        if validated is None:
            raise InvalidImageError("Invalid task_id format.")
        principal = _request_principal(request)
        return controller.get_task(
            validated,
            owner_user_id=principal.user.id if principal is not None else None,
            allow_cross_owner=principal is not None and principal.is_operator,
        )

    @router.get(f"{ROUTE_ARTIFACTS}/{{artifact_id}}", response_class=Response, dependencies=security)
    def get_artifact(artifact_id: str, request: Request) -> Response:
        principal = _request_principal(request)
        image = controller.get_artifact(
            artifact_id,
            owner_user_id=principal.user.id if principal is not None else None,
            allow_cross_owner=principal is not None and principal.is_operator,
        )
        return Response(
            content=image.content,
            media_type=image.image_format.mime_type,
            headers={"X-Content-Type-Options": "nosniff"},
        )

    return router


def _register_error_handlers(app: FastAPI, settings: AppSettings) -> None:
    @app.exception_handler(PaperEraserError)
    async def handle_domain_error(_request: Request, exc: PaperEraserError) -> JSONResponse:
        status, message = _ERROR_RESPONSES.get(exc.code, (500, "Erase gateway failed."))
        if isinstance(exc, (
            InvalidImageError, InvalidMistakeRequestError,
            MistakeConflictError, MistakeQuotaExceededError,
        )):
            message = exc.message
        request_id = exc.provider_request_id
        for credential in (
            settings.textin.app_id, settings.textin.secret_code,
            settings.gateway_access_token, settings.auth_jwt_secret,
        ):
            if credential:
                message = message.replace(credential, "***")
                if request_id and credential in request_id:
                    request_id = None
        error = ApiErrorDTO(exc.code.value, message, exc.retryable, request_id)
        headers = {"WWW-Authenticate": "Bearer"} if status == 401 else None
        return JSONResponse(error.to_dict(), status_code=status, headers=headers)

    @app.exception_handler(RequestValidationError)
    async def handle_invalid_form(_request: Request, _exc: RequestValidationError) -> JSONResponse:
        route = _request.scope.get("route")
        if _is_mistake_route(getattr(route, "path", "")):
            return _api_error_response(
                400, ErrorCode.INVALID_MISTAKE_REQUEST.value, "Invalid mistake request."
            )
        if getattr(route, "path", None) in {AUTH_LOGIN, AUTH_INVITE}:
            return _api_error_response(
                400, ErrorCode.INVALID_AUTH_REQUEST.value, "Invalid authentication request."
            )
        return _api_error_response(400, ErrorCode.INVALID_IMAGE.value, "Invalid upload form.")

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
        if isinstance(exc, _RequestBodyTooLargeError):
            return _api_error_response(
                413, ErrorCode.IMAGE_TOO_LARGE.value, "Image exceeds the upload limit."
            )
        code = ErrorCode.INVALID_IMAGE.value if exc.status_code == 400 else f"HTTP_{exc.status_code}"
        return _api_error_response(exc.status_code, code, "HTTP request could not be processed.")


def _effective_constraints(
    settings: AppSettings,
    *,
    preprocessor: ImagePreprocessor,
    eraser_provider: EraserProvider,
) -> ClientUploadConstraints:
    constraints = settings.preprocess.to_upload_constraints()
    if eraser_provider.provider_name == "textin" and isinstance(preprocessor, NoopPreprocessor):
        return replace(
            constraints,
            accepted_input_formats=constraints.normalized_output_formats,
        )
    return constraints


def create_app(
    settings: AppSettings | None = None,
    *,
    preprocessor: ImagePreprocessor | None = None,
    eraser_provider: EraserProvider | None = None,
    artifact_store: ArtifactStore | None = None,
    task_store: TaskResultStore | None = None,
    auth_store: AuthStore | None = None,
    mistake_store: MistakeStore | None = None,
    load_dotenv: bool = True,
    preprocess_concurrency: int | None = None,
) -> FastAPI:
    """Build the gateway and its default adapters with optional dependency injection."""
    if settings is None:
        if load_dotenv:
            load_dotenv_into_env()
        settings = AppSettings.from_env()
    if preprocess_concurrency is None:
        preprocess_concurrency = settings.preprocess_concurrency
    if preprocess_concurrency <= 0:
        raise ConfigurationError("preprocess_concurrency must be positive.")

    owned_provider: TextInEraserProvider | None = None
    if eraser_provider is None:
        if settings.eraser_provider == "mock":
            eraser_provider = MockEraserProvider()
        elif settings.eraser_provider == "textin":
            owned_provider = eraser_provider = TextInEraserProvider(settings.textin)
        else:
            raise ConfigurationError("Unsupported erase provider configuration.")

    if artifact_store is None:
        artifact_store = InMemoryArtifactStore(
            ttl_seconds=settings.artifact_ttl_seconds,
            max_total_bytes=settings.artifact_max_total_mb * 1024 * 1024,
        )
    if task_store is None:
        task_store = InMemoryTaskResultStore(ttl_seconds=settings.artifact_ttl_seconds)
    if preprocessor is None:
        try:
            from paper_eraser.adapters.preprocessing.opencv_preprocessor import (
                OpenCVPreprocessor,
            )
        except ImportError as exc:
            raise ConfigurationError(
                "OpenCVPreprocessor requires optional 'cv' dependencies."
            ) from exc
        preprocessor = OpenCVPreprocessor()

    pipeline = ErasePipeline.create_phase1_default(
        preprocessor=preprocessor,
        eraser_provider=eraser_provider,
        artifact_store=artifact_store,
        task_store=task_store,
    )
    constraints = _effective_constraints(
        settings,
        preprocessor=preprocessor,
        eraser_provider=eraser_provider,
    )
    controller = EraseGatewayController(
        pipeline=pipeline,
        artifact_store=artifact_store,
        provider_name=eraser_provider.provider_name,
        public_base_url=settings.public_base_url,
        upload_constraints=constraints,
    )
    preprocess_limiter = anyio.CapacityLimiter(preprocess_concurrency)

    def read_mistake_upload(file: StarletteUploadFile) -> bytes:
        content = _read_upload(file, constraints.max_upload_bytes)
        _detect_and_validate_image(content, accepted_formats=constraints.accepted_input_formats)
        return content

    owned_mistake_store = None
    if mistake_store is None:
        from paper_eraser.adapters.mistakes.sqlite_store import SqliteMistakeStore

        owned_mistake_store = mistake_store = SqliteMistakeStore(
            settings.mistake_db_path, settings.mistake_media_dir,
            constraints=constraints,
            max_long_edge_px=settings.preprocess.max_long_edge_px,
            max_items_per_user=settings.mistake_max_items_per_user,
            max_media_total_bytes=settings.mistake_max_media_total_mb * 1024 * 1024,
            max_pdf_items=settings.mistake_pdf_max_items,
        )
    owned_auth_store: SqliteAuthStore | None = None
    if auth_store is None:
        owned_auth_store = auth_store = SqliteAuthStore(settings.auth_db_path)
    protect_business_routes = bool(settings.gateway_access_token or settings.auth_jwt_secret) or (
        settings.app_env.strip().lower() == "production" or settings.eraser_provider != "mock"
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        async with AsyncExitStack() as stack:
            if owned_mistake_store is not None:
                stack.push_async_callback(run_in_threadpool, owned_mistake_store.close)
            if owned_auth_store is not None:
                stack.push_async_callback(run_in_threadpool, owned_auth_store.close)
            if owned_provider is not None:
                stack.push_async_callback(run_in_threadpool, owned_provider.close)
            yield

    app = FastAPI(
        title="Paper Eraser", lifespan=lifespan,
        redirect_slashes=False,
    )
    app.include_router(
        _build_router(
            controller,
            options=settings.preprocess.to_options(),
            constraints=constraints,
            preprocess_limiter=preprocess_limiter,
            token_required=protect_business_routes,
        )
    )
    app.include_router(build_auth_router(settings, auth_store))
    app.include_router(
        build_mistake_router(
            settings, mistake_store,
            token_required=protect_business_routes,
            preprocess_limiter=preprocess_limiter,
            read_upload=read_mistake_upload,
        )
    )
    _register_error_handlers(app, settings)
    app.add_middleware(
        _GatewayGuardMiddleware,
        max_body_bytes=constraints.max_upload_bytes + _MULTIPART_OVERHEAD_BYTES,
        max_in_flight_erases=settings.max_in_flight_erases or preprocess_concurrency,
        settings=settings,
        auth_store=auth_store,
        protect_business_routes=protect_business_routes,
    )
    return app
