"""Offline A4 pagination, font fallback and actual PDF stream checks."""

import re
import unittest
from dataclasses import replace
from io import BytesIO
from unittest.mock import patch

from PIL import Image, ImageDraw

from paper_eraser.adapters.mistakes.pdf_renderer import (
    CONTENT_BOTTOM,
    plan_pdf_pages,
    render_mistake_pdf,
    resolve_pdf_font,
)
from paper_eraser.domain.enums import ImageFormat, PdfLayoutMode
from paper_eraser.domain.errors import InvalidMistakeRequestError, MistakeQuotaExceededError
from paper_eraser.domain.mistakes import MistakeRecord
from paper_eraser.domain.models import ImagePayload

SINGLE = PdfLayoutMode.SINGLE_COLUMN
DOUBLE = PdfLayoutMode.TWO_COLUMN


def record(number: int, w: int = 800, h: int = 400) -> MistakeRecord:
    return MistakeRecord(
        str(number), "owner", "分数计算" * 30, "数学", (), 3, 2, "", ImageFormat.PNG, w, h, 1, 0, 0
    )


def photo(width: int, height: int, color: str = "white") -> ImagePayload:
    out = BytesIO()
    Image.new("RGB", (width, height), color).save(out, "PNG")
    return ImagePayload(out.getvalue(), ImageFormat.PNG, width, height)


class TestMistakePdf(unittest.TestCase):
    def assert_pdf(self, data: bytes, pages: int) -> None:
        self.assertTrue(data.startswith(b"%PDF-"))
        self.assertEqual(data.count(b"%%EOF"), 1)
        self.assertTrue(data.rstrip().endswith(b"%%EOF"))
        self.assertEqual(data.count(b"/MediaBox [ 0 0 595.2 841.92 ]"), pages)
        self.assertEqual(data.count(b"/Type /Page\n"), pages)

    def test_both_layouts_page_counts_and_order(self) -> None:
        items = [record(i) for i in range(17)]
        payload = photo(800, 400)
        seen: list[str] = []

        def read(owner: str, key: str) -> ImagePayload:
            self.assertEqual(owner, "owner")
            seen.append(key)
            return payload

        for layout, expected in ((SINGLE, 9), (DOUBLE, 3)):
            with self.subTest(layout=layout):
                seen.clear()
                data, pages = render_mistake_pdf(items, layout, read, sheet_title="数学期末复习")
                self.assertEqual(pages, expected)
                self.assert_pdf(data, pages)
                self.assertEqual(seen, [item.id for item in items])

    def test_metadata_only_column_flow(self) -> None:
        with patch.object(Image, "open", side_effect=AssertionError):
            pages = plan_pdf_pages([record(i) for i in range(10)], DOUBLE)
        self.assertEqual([card.x for card in pages[0].cards], [64] * 4 + [632] * 4)
        self.assertEqual(pages[0].cards[4].y, 114)
        self.assertEqual(pages[1].cards[0].y, 60)
        self.assertEqual([c.item_index for p in pages for c in p.cards], list(range(10)))

    def test_extreme_aspects_fit_and_scale_cap(self) -> None:
        items = [record(0, 20, 2400), record(1, 2400, 10), record(2, 30, 10), record(3, 1, 2400)]
        photos = {item.id: photo(item.width, item.height) for item in items}
        for layout in (SINGLE, DOUBLE):
            pages = plan_pdf_pages(items, layout)
            for page in pages:
                for c in page.cards:
                    item = items[c.item_index]
                    self.assertLessEqual(c.y + c.height, CONTENT_BOTTOM)
                    self.assertGreaterEqual(c.y, page.content_top)
                    self.assertLessEqual(c.x + c.width, 1176)
                    self.assertLessEqual(c.image_width, c.width - 24)
                    self.assertEqual(c.image_height, c.height - 58)
                    scale = min(
                        (c.width - 24) / item.width,
                        (CONTENT_BOTTOM - page.content_top - 58) / item.height,
                        2,
                    )
                    self.assertEqual(c.image_width, max(1, round(item.width * scale)))
                    self.assertEqual(c.image_height, max(1, round(item.height * scale)))
            data, total = render_mistake_pdf(items, layout, lambda owner, key: photos[key])
            self.assert_pdf(data, total)

    def test_reused_canvas_encodes_distinct_pages(self) -> None:
        colors = ("red", "green", "blue")
        items = [record(i, 800, 1200) for i in range(3)]
        sources = [photo(800, 1200, color) for color in colors]
        with patch.object(Image, "new", wraps=Image.new) as new:
            data, pages = render_mistake_pdf(items, SINGLE, lambda owner, key: sources[int(key)])
        self.assertEqual(pages, 3)
        self.assertEqual(
            sum(call.args[:2] == ("RGB", (1240, 1754)) for call in new.call_args_list), 1
        )
        streams = re.findall(rb"\xff\xd8\xff.*?\xff\xd9", data, re.DOTALL)
        self.assertEqual(len(streams), 3)
        for i, stream in enumerate(streams):
            with Image.open(BytesIO(stream)) as image:
                self.assertEqual(image.size, (1240, 1754))
                pixel = image.getpixel((620, 877))
                assert isinstance(pixel, tuple)
                self.assertEqual(pixel.index(max(pixel)), i)

    def test_ascii_fallback_without_chinese_glyphs(self) -> None:
        self.assertIsNone(resolve_pdf_font("__missing__"))
        with patch.object(ImageDraw.ImageDraw, "text", autospec=True) as draw:
            data, total = render_mistake_pdf(
                [record(1)],
                SINGLE,
                lambda o, k: photo(800, 400),
                sheet_title="数学练习",
                font_path="__missing__",
            )
        self.assert_pdf(data, total)
        labels = [call.args[2] for call in draw.call_args_list]
        self.assertTrue(all(label.isascii() for label in labels))
        self.assertIn("Mistake Sheet", labels)
        self.assertIn("Page 1 / 1", labels)
        self.assertIn("[2/3]", labels)
        self.assertIn("#1", labels)

    def test_installed_cjk_font_and_env_override(self) -> None:
        path = resolve_pdf_font()
        if not path:
            self.skipTest("No system CJK font")
        with patch.dict("os.environ", {"MISTAKE_PDF_FONT_PATH": path}):
            self.assertEqual(resolve_pdf_font(), path)
            with patch.object(ImageDraw.ImageDraw, "text", autospec=True) as draw:
                render_mistake_pdf(
                    [record(1)], DOUBLE, lambda o, k: photo(800, 400), sheet_title="期中复习"
                )
        labels = [call.args[2] for call in draw.call_args_list]
        self.assertIn("期中复习", labels)
        self.assertIn("做3/对2", labels)
        self.assertIn("第 1 页 / 共 1 页", labels)
        self.assertTrue(
            any(label.startswith("#1 数学") and label.endswith("...") for label in labels)
        )

    def test_invalid_selection_before_reading_images(self) -> None:
        def fail(owner: str, key: str) -> ImagePayload:
            raise AssertionError("No image reads expected")

        for items in ([], [record(1), record(2)], [replace(record(1), width=0)]):
            with self.assertRaises(InvalidMistakeRequestError):
                render_mistake_pdf(items, SINGLE, fail, max_pdf_items=1)

    def test_pdf_budget_retries_and_fails_after_lowest_quality(self) -> None:
        payload = photo(800, 400)
        items = [record(1)]
        qualities: list[int] = []
        save = Image.Image.save

        def read(owner: str, key: str) -> ImagePayload:
            return payload

        baseline, _ = render_mistake_pdf(items, SINGLE, read)
        budget = len(baseline) - 1
        with patch.object(Image.Image, "save", autospec=True, side_effect=save) as encode:
            data, pages = render_mistake_pdf(items, SINGLE, read, max_bytes=budget)
            qualities = [c.kwargs["quality"] for c in encode.call_args_list]
            self.assertEqual(qualities, [85, 72])
            self.assertLessEqual(len(data), budget)
            self.assert_pdf(data, pages)
            encode.reset_mock()
            with self.assertRaisesRegex(MistakeQuotaExceededError, "生成的 PDF 体积超过限制"):
                render_mistake_pdf(items, SINGLE, read, max_bytes=1)
            self.assertEqual([c.kwargs["quality"] for c in encode.call_args_list], [85, 72, 58])
