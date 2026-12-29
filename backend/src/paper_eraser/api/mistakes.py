"""Authenticated, account-scoped mistake book endpoints."""

from collections.abc import AsyncIterator, Callable
from datetime import date
from typing import Annotated

import anyio
from fastapi import APIRouter, Depends, Form, Query, Request, Response, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BeforeValidator, Json

from paper_eraser.api.auth import GATEWAY_SECURITY, AuthPrincipal
from paper_eraser.api.routes import ROUTE_MISTAKES
from paper_eraser.api.schemas import (
    ExportMistakePdfRequestDTO,
    MistakeDeleteResponseDTO,
    MistakeItemDTO,
    MistakeListResponseDTO,
    MistakeMetaDTO,
    UpdateMistakeRequestDTO,
)
from paper_eraser.api.worker import run_request_worker
from paper_eraser.config import AppSettings
from paper_eraser.domain.mistakes import (
    MistakeFields,
    MistakeQuery,
    MistakeRecord,
    MistakeUpdatePatch,
)
from paper_eraser.ports.mistake_store import MistakeStore


def _resolve_mistake_owner(principal: AuthPrincipal | None) -> str:
    if principal is None:
        return "local-dev"
    return "operator" if principal.is_operator else principal.user.id


async def _owner(request: Request) -> str:
    return _resolve_mistake_owner(getattr(request.state, "auth_principal", None))


_Owner = Annotated[str, Depends(_owner)]


def _check_count_types(value: object) -> object:
    # JSON booleans and numeric strings must not be coerced to practice counts.
    if isinstance(value, dict):
        for name in ("practice_count", "correct_count"):
            if value.get(name) is not None and type(value[name]) is not int:
                raise ValueError("Expected an integer count.")
    return value


def build_mistake_router(
    settings: AppSettings,
    store: MistakeStore,
    *,
    token_required: bool,
    preprocess_limiter: anyio.CapacityLimiter,
    read_upload: Callable[[UploadFile], bytes],
) -> APIRouter:
    router = APIRouter(
        prefix=ROUTE_MISTAKES, dependencies=GATEWAY_SECURITY if token_required else []
    )
    prefix = settings.build_artifact_url_prefix(route_prefix=ROUTE_MISTAKES)

    def item(record: MistakeRecord) -> MistakeItemDTO:
        return MistakeItemDTO(
            id=record.id,
            title=record.title,
            category=record.category,
            tags=record.tags,
            practice_count=record.practice_count,
            correct_count=record.correct_count,
            image_url=f"{prefix}/{record.id}/image",
            image_format=record.image_format,
            width=record.width,
            height=record.height,
            file_size_bytes=record.file_size_bytes,
            created_at_epoch_s=record.created_at_epoch_s,
            updated_at_epoch_s=record.updated_at_epoch_s,
            deleted_at_epoch_s=record.deleted_at_epoch_s,
        )

    @router.get("/meta")
    def meta(owner: _Owner) -> MistakeMetaDTO:
        data = store.get_meta(owner)
        return MistakeMetaDTO(
            data.categories, data.tags, data.preset_categories, data.preset_tags, data.max_pdf_items
        )

    @router.post("/export-pdf", response_class=Response)
    async def export_pdf(owner: _Owner, payload: ExportMistakePdfRequestDTO) -> Response:
        def render() -> tuple[bytes, int]:
            from paper_eraser.adapters.mistakes.pdf_renderer import render_mistakes_pdf

            records = store.get_many_active_in_order(owner, payload.mistake_ids)
            return render_mistakes_pdf(
                records,
                payload.layout,
                store.read_image,
                sheet_title=payload.sheet_title,
                max_pdf_items=settings.mistake_pdf_max_items,
                font_path=settings.mistake_pdf_font_path,
            )

        content, pages = await run_request_worker(render)

        async def chunks() -> AsyncIterator[bytes]:
            nonlocal content
            try:
                size = 64 * 1024
                for offset in range(0, len(content), size):
                    yield content[offset : offset + size]
            finally:
                content = b""

        filename = f"mistakes-{payload.layout.value}-{date.today():%Y%m%d}.pdf"
        return StreamingResponse(
            chunks(),
            media_type="application/pdf",
            headers={
                "Content-Length": str(len(content)),
                "Content-Disposition": f'attachment; filename="{filename}"',
                "X-Content-Type-Options": "nosniff",
                "X-Paper-Eraser-Page-Count": str(pages),
                "X-Paper-Eraser-Item-Count": str(len(payload.mistake_ids)),
            },
        )

    @router.post("", status_code=201)
    async def create(
        owner: _Owner,
        file: UploadFile,
        category: Annotated[str, Form()],
        tags: Annotated[Json[tuple[str, ...]], Form()] = (),
        title: Annotated[str, Form()] = "",
        practice_count: Annotated[int, Form()] = 0,
        correct_count: Annotated[int, Form()] = 0,
    ) -> MistakeItemDTO:
        fields = MistakeFields(category, title, tags, practice_count, correct_count).normalized()
        content = await anyio.to_thread.run_sync(read_upload, file)
        record = await run_request_worker(
            lambda: store.create(owner, content, fields), limiter=preprocess_limiter
        )
        return item(record)

    @router.get("")
    def list_mistakes(
        owner: _Owner,
        trashed: bool = False,
        category: str | None = None,
        tag: Annotated[tuple[str, ...], Query()] = (),
        min_practice_count: int | None = None,
        max_practice_count: int | None = None,
        min_correct_count: int | None = None,
        max_correct_count: int | None = None,
        limit: Annotated[int, Query(ge=1, le=200)] = 100,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> MistakeListResponseDTO:
        query = MistakeQuery(
            trashed=trashed,
            category=category,
            tags=tag,
            min_practice_count=min_practice_count,
            max_practice_count=max_practice_count,
            min_correct_count=min_correct_count,
            max_correct_count=max_correct_count,
            limit=limit,
            offset=offset,
        )
        result = store.list_mistakes(owner, query)
        return MistakeListResponseDTO(tuple(map(item, result.items)), result.total, result.trashed)

    @router.get("/{mistake_id}")
    def get(owner: _Owner, mistake_id: str) -> MistakeItemDTO:
        return item(store.get(owner, mistake_id))

    @router.get("/{mistake_id}/image", response_class=Response)
    def image(owner: _Owner, mistake_id: str) -> Response:
        photo = store.read_image(owner, mistake_id)
        return Response(
            photo.content,
            media_type=photo.image_format.mime_type,
            headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=3600"},
        )

    @router.patch("/{mistake_id}")
    def update(
        owner: _Owner,
        mistake_id: str,
        payload: Annotated[UpdateMistakeRequestDTO, BeforeValidator(_check_count_types)],
    ) -> MistakeItemDTO:
        patch = MistakeUpdatePatch(
            category=payload.category,
            title=payload.title,
            tags=payload.tags,
            practice_count=payload.practice_count,
            correct_count=payload.correct_count,
        )
        return item(store.update(owner, mistake_id, patch))

    @router.post("/{mistake_id}/trash")
    def trash(owner: _Owner, mistake_id: str) -> MistakeItemDTO:
        return item(store.trash(owner, mistake_id))

    @router.post("/{mistake_id}/restore")
    def restore(owner: _Owner, mistake_id: str) -> MistakeItemDTO:
        return item(store.restore(owner, mistake_id))

    @router.delete("/{mistake_id}")
    def delete(owner: _Owner, mistake_id: str) -> MistakeDeleteResponseDTO:
        store.delete_permanently(owner, mistake_id)
        return MistakeDeleteResponseDTO(mistake_id, "deleted")

    return router
