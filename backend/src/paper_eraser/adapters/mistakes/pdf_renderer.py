"""Plan from metadata, then paint one reusable 150 DPI A4 surface."""

from __future__ import annotations

import os
from collections.abc import Callable, Sequence
from datetime import date
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING

from PIL import Image, ImageDraw, ImageFont

from paper_eraser.domain.enums import PdfLayoutMode
from paper_eraser.domain.errors import (
    InvalidImageError,
    InvalidMistakeRequestError,
    MistakeQuotaExceededError,
)
from paper_eraser.domain.mistakes import MistakeRecord, PdfCardPlan, PdfPagePlan
from paper_eraser.domain.models import ImagePayload

if TYPE_CHECKING:
    from _typeshed import ReadableBuffer

DEFAULT_MAX_PDF_BYTES = 40 * 1024 * 1024
PAGE_WIDTH_PX, PAGE_HEIGHT_PX = 1240, 1754
MARGIN_X_PX, MARGIN_TOP_PX, MARGIN_BOTTOM_PX = 64, 60, 56
PAGE_HEADER_HEIGHT_PX, PAGE_FOOTER_HEIGHT_PX = 54, 36
CONTENT_BOTTOM = PAGE_HEIGHT_PX - MARGIN_BOTTOM_PX - PAGE_FOOTER_HEIGHT_PX
CARD_PADDING_PX, CARD_HEADER_HEIGHT_PX = 12, 34
ITEM_GAP_Y_PX, COLUMN_GAP_PX = 20, 24
_CARD_OVERHEAD = CARD_HEADER_HEIGHT_PX + 2 * CARD_PADDING_PX
_FONT_PATHS = (
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/System/Library/Fonts/STHeiti Light.ttc",
)
_Font = ImageFont.FreeTypeFont | ImageFont.ImageFont
_ImageReader = Callable[[str, str], ImagePayload]


def resolve_pdf_font(explicit_path: str | None = None) -> str | None:
    """Explicit overrides can force fallback. Empty settings enable system discovery."""
    paths = (
        (explicit_path,)
        if explicit_path
        else (os.getenv("MISTAKE_PDF_FONT_PATH", ""), *_FONT_PATHS)
    )
    for path in paths:
        try:
            if path and Path(path).is_file():
                font = ImageFont.truetype(path, 20)
                if bytes(font.getmask("错")) != bytes(font.getmask("题")):
                    return path
        except (OSError, ValueError):
            continue
    return None


def plan_pdf_pages(
    items: Sequence[MistakeRecord], layout: PdfLayoutMode, *, max_pdf_items: int = 50
) -> list[PdfPagePlan]:
    if not 1 <= len(items) <= max_pdf_items or layout not in tuple(PdfLayoutMode):
        raise InvalidMistakeRequestError("Invalid PDF selection or layout.")
    columns = 2 if layout == PdfLayoutMode.TWO_COLUMN else 1
    width = (PAGE_WIDTH_PX - 2 * MARGIN_X_PX - (columns - 1) * COLUMN_GAP_PX) // columns
    pages: list[PdfPagePlan] = []
    cards: list[PdfCardPlan] = []
    top = y = MARGIN_TOP_PX + PAGE_HEADER_HEIGHT_PX
    column = 0
    for index, item in enumerate(items):
        if min(item.width, item.height) < 1:
            raise InvalidMistakeRequestError("Invalid source dimensions.")
        while True:
            scale = min(
                (width - 2 * CARD_PADDING_PX) / item.width,
                (CONTENT_BOTTOM - top - _CARD_OVERHEAD) / item.height,
                2.0,
            )
            w, h = max(1, round(item.width * scale)), max(1, round(item.height * scale))
            if y + h + _CARD_OVERHEAD <= CONTENT_BOTTOM:
                break
            column += 1
            if column == columns:
                pages.append(PdfPagePlan(tuple(cards), top))
                cards = []
                column = 0
                top = MARGIN_TOP_PX
            y = top
        x = MARGIN_X_PX + column * (width + COLUMN_GAP_PX)
        cards.append(PdfCardPlan(index, x, y, width, h + _CARD_OVERHEAD, w, h))
        y += h + _CARD_OVERHEAD + ITEM_GAP_Y_PX
    pages.append(PdfPagePlan(tuple(cards), top))
    return pages


def _fit(text: str, font: _Font, width: float) -> str:
    text = " ".join(text[:120].split())
    if font.getlength(text) <= width:
        return text
    low, high = 0, len(text)
    while low < high:
        mid = (low + high + 1) // 2
        if font.getlength(text[:mid] + "...") <= width:
            low = mid
        else:
            high = mid - 1
    return text[:low] + "..." if low else ""


class _DeferredPage(Image.Image):
    """Pillow collects append_images eagerly, then seeks frame 0 just before encoding.

    Each entry references the same RGB buffer. Only seek paints its page, after
    the preceding JPEG stream has been written to the PDF.
    """

    def __init__(self, canvas: Image.Image, paint: Callable[[int], None], index: int) -> None:
        super().__init__()
        self.im = canvas.im
        self._mode = canvas.mode
        self._size = canvas.size
        self._paint = paint
        self._index = index

    def seek(self, frame: int) -> None:
        if frame != 0:
            raise EOFError
        self._paint(self._index)


class _BudgetExceeded(Exception):
    pass


class _PdfBuffer(BytesIO):
    """Stop encoding before a large selection can grow past the memory budget."""

    def __init__(self, max_bytes: int) -> None:
        super().__init__()
        self._max_bytes = max_bytes

    def write(self, data: ReadableBuffer, /) -> int:
        if self.tell() + memoryview(data).nbytes > self._max_bytes:
            raise _BudgetExceeded
        return super().write(data)


def render_mistakes_pdf(
    items: Sequence[MistakeRecord],
    layout: PdfLayoutMode,
    read_image: _ImageReader,
    *,
    sheet_title: str | None = None,
    max_pdf_items: int = 50,
    font_path: str | None = None,
    max_bytes: int = DEFAULT_MAX_PDF_BYTES,
) -> tuple[bytes, int]:
    """Return PDF bytes and page count for an authorized ordered selection."""
    pages = plan_pdf_pages(items, layout, max_pdf_items=max_pdf_items)
    path = resolve_pdf_font(font_path)
    supports_cjk = path is not None
    title_font = ImageFont.truetype(path, 30) if path else ImageFont.load_default(size=30)
    body = ImageFont.truetype(path, 20) if path else ImageFont.load_default(size=20)
    title = ((sheet_title or "").strip() or "错题练习卷") if supports_cjk else "Mistake Sheet"
    count = f"共 {len(items)} 题" if supports_cjk else f"{len(items)} items"
    subtitle = f"{count}    {date.today().isoformat()}"
    first_page = Image.new("RGB", (PAGE_WIDTH_PX, PAGE_HEIGHT_PX), "white")

    def paint(index: int) -> None:
        page = pages[index]
        draw = ImageDraw.Draw(first_page)
        draw.rectangle((0, 0, PAGE_WIDTH_PX, PAGE_HEIGHT_PX), fill="white")
        if index == 0:
            right = PAGE_WIDTH_PX - MARGIN_X_PX
            available = right - MARGIN_X_PX - body.getlength(subtitle) - 24
            draw.text(
                (MARGIN_X_PX, MARGIN_TOP_PX),
                _fit(title, title_font, available),
                font=title_font,
                fill="#0F172A",
                anchor="lt",
            )
            draw.text((right, MARGIN_TOP_PX + 6), subtitle, font=body, fill="#475569", anchor="rt")
        if layout == PdfLayoutMode.TWO_COLUMN:
            middle = PAGE_WIDTH_PX // 2
            draw.line((middle, page.content_top, middle, CONTENT_BOTTOM), fill="#E2E8F0")
        footer = (
            f"第 {index + 1} 页 / 共 {len(pages)} 页"
            if supports_cjk
            else f"Page {index + 1} / {len(pages)}"
        )
        draw.text(
            (PAGE_WIDTH_PX // 2, CONTENT_BOTTOM + PAGE_FOOTER_HEIGHT_PX // 2),
            footer,
            font=body,
            fill="#475569",
            anchor="mm",
        )
        for card in page.cards:
            item = items[card.item_index]
            x, y = card.x, card.y
            draw.rectangle((x, y, x + card.width - 1, y + card.height - 1), outline="#CBD5E1")
            left = x + CARD_PADDING_PX
            right = x + card.width - CARD_PADDING_PX
            label = f"#{card.item_index + 1}"
            if supports_cjk:
                label += f"  {item.category}  {item.title}"
                score = f"做{item.practice_count}/对{item.correct_count}"
            else:
                score = f"[{item.correct_count}/{item.practice_count}]"
            label = _fit(label, body, right - left - body.getlength(score) - 12)
            draw.text((left, y + CARD_PADDING_PX), label, font=body, fill="#1E293B", anchor="lt")
            draw.text((right, y + CARD_PADDING_PX), score, font=body, fill="#475569", anchor="rt")
            image = read_image(item.owner_user_id, item.id)
            try:
                with Image.open(BytesIO(image.content)) as source:
                    if source.size != (item.width, item.height):
                        raise InvalidImageError("Stored mistake dimensions changed.")
                    with source.resize(
                        (card.image_width, card.image_height), Image.Resampling.LANCZOS
                    ) as scaled:
                        first_page.paste(
                            scaled,
                            (
                                x + (card.width - card.image_width) // 2,
                                y + CARD_PADDING_PX + CARD_HEADER_HEIGHT_PX,
                            ),
                        )
            except (OSError, Image.DecompressionBombError) as exc:
                raise InvalidImageError("Unreadable mistake image.") from exc

    try:
        for quality in (85, 72, 58):
            with _PdfBuffer(max_bytes) as output:
                paint(0)
                rest = (_DeferredPage(first_page, paint, i) for i in range(1, len(pages)))
                try:
                    first_page.save(
                        output,
                        format="PDF",
                        resolution=150.0,
                        save_all=True,
                        append_images=rest,
                        quality=quality,
                    )
                except _BudgetExceeded:
                    continue
                return output.getvalue(), len(pages)
        raise MistakeQuotaExceededError("生成的 PDF 体积超过限制，请减少勾选的错题数量后重试。")
    finally:
        first_page.close()


render_mistake_pdf = render_mistakes_pdf
