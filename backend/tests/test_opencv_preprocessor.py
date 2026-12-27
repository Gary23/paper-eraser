"""Offline, in-memory image fixtures for the canonical paper preprocessing stage."""

from __future__ import annotations

import struct
import subprocess
import sys
import unittest
import zlib
from dataclasses import replace
from io import BytesIO
from unittest.mock import patch

import numpy as np
from PIL import Image, ImageDraw

from paper_eraser.adapters import OpenCVPreprocessor
from paper_eraser.domain.enums import ErrorCode, ImageFormat
from paper_eraser.domain.errors import InvalidImageError
from paper_eraser.domain.models import (
    ImagePayload,
    NormalizedCropRect,
    Point2D,
    PreprocessOptions,
    PreprocessResult,
)

PNG = PreprocessOptions(target_format=ImageFormat.PNG)


def _payload(image: Image.Image, fmt: ImageFormat = ImageFormat.PNG) -> ImagePayload:
    stream = BytesIO()
    image.save(stream, "HEIF" if fmt == ImageFormat.HEIC else fmt.name)
    return ImagePayload(stream.getvalue(), fmt)


def _exam(size: tuple[int, int] = (500, 760)) -> Image.Image:
    page = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(page)
    draw.rectangle((4, 4, 20, 20), fill="red")
    for y in range(50, size[1] - 40, 45):
        draw.text(
            (30, y),
            "12 + 23 = ____     42 - 15 = ____     3 x 7 = ____",
            fill="black",
            font_size=16,
        )
    return page


class TestOpenCVPreprocessor(unittest.TestCase):
    def process(self, payload: ImagePayload, options: PreprocessOptions = PNG) -> PreprocessResult:
        result = OpenCVPreprocessor().preprocess(payload, options)
        space = result.coordinate_space
        self.assertIn(space.rotation_applied_degrees, (0, 90, 180, 270))
        self.assertEqual(result.image.image_format, options.target_format)
        with Image.open(BytesIO(result.image.content)) as decoded:
            decoded.load()
            self.assertEqual(decoded.format, options.target_format.name)
            self.assertEqual(decoded.size, (result.image.width, result.image.height))
            self.assertEqual(decoded.size, (space.width, space.height))
            self.assertNotIn(274, decoded.getexif())
        return result

    def test_exif_clockwise_rotations_and_opt_out(self) -> None:
        for tag, degrees, marker in ((6, 90, (227, 12)), (3, 180, (307, 227)), (8, 270, (12, 307))):
            with self.subTest(tag=tag):
                page = _exam((320, 240))
                page.getexif()[274] = tag
                stream = BytesIO()
                page.save(stream, "JPEG", exif=page.getexif())
                payload = ImagePayload(stream.getvalue(), ImageFormat.JPEG)
                result = self.process(payload)
                self.assertEqual(result.coordinate_space.rotation_applied_degrees, degrees)
                with Image.open(BytesIO(result.image.content)) as corrected:
                    self.assertEqual(corrected.size, (320, 240) if degrees == 180 else (240, 320))
                    self.assertGreater(np.asarray(corrected)[marker[1], marker[0], 0], 220)
                    self.assertLess(np.asarray(corrected)[marker[1], marker[0], 1], 40)
                disabled = self.process(payload, PreprocessOptions(auto_orient=False))
                self.assertEqual(disabled.coordinate_space.rotation_applied_degrees, 0)
                self.assertEqual(disabled.image.width, 320)

    def test_manual_rotation_overrides_sideways_detection_including_zero(self) -> None:
        page = _exam().transpose(Image.Transpose.ROTATE_90)
        payload = _payload(page)
        with patch("paper_eraser.adapters.preprocessing.opencv_preprocessor._is_sideways") as detect:
            for angle in (0, 90, 180, 270):
                with self.subTest(angle=angle):
                    result = self.process(payload, replace(PNG, manual_rotation_degrees=angle))
                    self.assertEqual(result.coordinate_space.rotation_applied_degrees, angle)
                    with Image.open(BytesIO(result.image.content)) as decoded:
                        expected = page.rotate(-angle, expand=True)
                        self.assertEqual(decoded.size, expected.size)
                        self.assertEqual(decoded.tobytes(), expected.tobytes())
            detect.assert_not_called()

    def test_manual_rotation_follows_optional_exif(self) -> None:
        page = _exam((320, 240))
        page.getexif()[274] = 6
        stream = BytesIO()
        page.save(stream, "PNG", exif=page.getexif())
        payload = ImagePayload(stream.getvalue(), ImageFormat.PNG)
        for orient, total in ((True, 0), (False, 270)):
            options = replace(PNG, auto_orient=orient, manual_rotation_degrees=270)
            result = self.process(payload, options)
            self.assertEqual(result.coordinate_space.rotation_applied_degrees, total)
            with Image.open(BytesIO(result.image.content)) as decoded:
                self.assertEqual(decoded.tobytes(), page.rotate(-total, expand=True).tobytes())

    def test_manual_crop_uses_oriented_pixel_bounds_without_dewarp(self) -> None:
        page = _exam()
        options = replace(PNG, manual_crop_rect=NormalizedCropRect(0.1, 0.25, 0.9, 1))
        with patch("paper_eraser.adapters.preprocessing.opencv_preprocessor._dewarp") as dewarp:
            result = self.process(_payload(page), options)
            dewarp.assert_not_called()
        space = result.coordinate_space
        self.assertTrue(space.cropped)
        self.assertFalse(space.dewarped)
        self.assertEqual((space.width, space.height), (400, 570))
        self.assertEqual(space.scale_factor, 1)
        self.assertEqual(
            space.crop_quad,
            (Point2D(50, 190), Point2D(450, 190), Point2D(450, 760), Point2D(50, 760)),
        )
        with Image.open(BytesIO(result.image.content)) as decoded:
            self.assertEqual(decoded.tobytes(), page.crop((50, 190, 450, 760)).tobytes())

    def test_manual_crop_before_long_edge_downscale(self) -> None:
        payload = _payload(Image.new("RGB", (5000, 800), "white"))
        options = replace(
            PNG,
            auto_orient=False,
            auto_crop_dewarp=False,
            manual_rotation_degrees=90,
            manual_crop_rect=NormalizedCropRect(0.25, 0.1, 1, 0.5),
            max_long_edge_px=500,
        )
        space = self.process(payload, options).coordinate_space
        self.assertEqual((space.width, space.height), (150, 500))
        self.assertEqual(space.scale_factor, 0.25)
        self.assertEqual(
            space.crop_quad,
            (Point2D(200, 500), Point2D(800, 500), Point2D(800, 2500), Point2D(200, 2500)),
        )

    def test_manual_crop_preserves_one_pixel_at_half_pixel_boundaries(self) -> None:
        options = replace(PNG, manual_crop_rect=NormalizedCropRect(0.375, 0.125, 0.625, 0.375))
        result = self.process(_payload(Image.new("RGB", (4, 4))), options)
        self.assertEqual((result.image.width, result.image.height), (1, 1))
        exact_100 = replace(PNG, manual_crop_rect=NormalizedCropRect(0.135, 0.0, 0.145, 0.01))
        result_100 = self.process(_payload(Image.new("RGB", (100, 100))), exact_100)
        self.assertEqual((result_100.image.width, result_100.image.height), (1, 1))

    def test_heif_irot_with_auto_orient_false_and_manual_rotation_tracks_total(self) -> None:
        page = _exam((320, 240))
        exif = Image.Exif()
        exif[274] = 6
        stream = BytesIO()
        page.save(stream, "HEIF", exif=exif.tobytes())
        result = self.process(
            ImagePayload(stream.getvalue(), ImageFormat.HEIC),
            replace(PNG, auto_orient=False, manual_rotation_degrees=90),
        )
        self.assertEqual(result.coordinate_space.rotation_applied_degrees, 180)
        self.assertEqual((result.image.width, result.image.height), (320, 240))

    def test_invalid_manual_options(self) -> None:
        payload = _payload(Image.new("RGB", (100, 100)))
        for angle in (-90, 45, 360, False):
            with self.subTest(angle=angle), self.assertRaises(InvalidImageError):
                self.process(payload, replace(PNG, manual_rotation_degrees=angle))
        for rect in (
            NormalizedCropRect(left=-0.1),
            NormalizedCropRect(bottom=1.01),
            NormalizedCropRect(top=0.6, bottom=0.5),
            NormalizedCropRect(right=0),
            NormalizedCropRect(left=float("nan")),
            NormalizedCropRect(right=float("inf")),
            NormalizedCropRect(top=False),
            NormalizedCropRect(left=0.004, right=0.006),
            NormalizedCropRect(bottom=0.001),
        ):
            with self.subTest(rect=rect), self.assertRaises(InvalidImageError):
                self.process(payload, replace(PNG, manual_crop_rect=rect))

    def test_heif_exif_orientation_is_applied_exactly_once(self) -> None:
        page = _exam((320, 240))
        exif = Image.Exif()
        exif[274] = 6
        for metadata in (exif, exif.tobytes()):
            with self.subTest(metadata_type=type(metadata).__name__):
                stream = BytesIO()
                page.save(stream, "HEIF", exif=metadata)
                result = self.process(ImagePayload(stream.getvalue(), ImageFormat.HEIC))
                self.assertEqual(result.coordinate_space.rotation_applied_degrees, 90)
                self.assertEqual((result.image.width, result.image.height), (240, 320))
                with Image.open(BytesIO(result.image.content)) as decoded:
                    self.assertLess(np.asarray(decoded)[12, 227, 1], 50)

    def test_sideways_exam_is_restored_pixel_for_pixel(self) -> None:
        page = _exam()
        payload = _payload(page.transpose(Image.Transpose.ROTATE_90))
        result = self.process(payload)
        self.assertEqual(result.coordinate_space.rotation_applied_degrees, 90)
        with Image.open(BytesIO(result.image.content)) as decoded:
            self.assertEqual(decoded.tobytes(), page.tobytes())
        disabled = self.process(payload, PreprocessOptions(auto_orient=False))
        self.assertEqual(disabled.coordinate_space.rotation_applied_degrees, 0)

    def test_exif_and_content_rotation_wrap_to_zero(self) -> None:
        page = _exam()
        page.getexif()[274] = 8
        stream = BytesIO()
        page.save(stream, "JPEG", exif=page.getexif())
        result = self.process(ImagePayload(stream.getvalue(), ImageFormat.JPEG))
        self.assertEqual(result.coordinate_space.rotation_applied_degrees, 0)
        self.assertEqual((result.image.width, result.image.height), page.size)

    def test_upright_landscape_blank_and_sparse_pages_keep_orientation(self) -> None:
        sparse = Image.new("RGB", (760, 500), "white")
        ImageDraw.Draw(sparse).line((80, 30, 80, 470), fill="black", width=4)
        for page in (_exam((760, 500)), Image.new("RGB", (760, 500), "white"), sparse):
            result = self.process(_payload(page))
            self.assertEqual(result.coordinate_space.rotation_applied_degrees, 0)
            self.assertEqual(result.image.width, 760)

    def test_dewarp_reports_ordered_corners_after_exif_before_scaling(self) -> None:
        photo = Image.new("RGB", (1400, 1800), "#363535")
        draw = ImageDraw.Draw(photo)
        corners = [(190, 100), (1250, 180), (1150, 1680), (130, 1560)]
        draw.polygon(corners, fill="white")
        draw.rectangle((240, 180, 320, 260), fill="red")
        for y in range(320, 1500, 100):
            draw.text((270, y), "12 + 23 = ____   42 - 15 = ____", fill="black", font_size=32)
        raw = photo.transpose(Image.Transpose.ROTATE_90)
        exif = Image.Exif()
        exif[274] = 6
        stream = BytesIO()
        raw.save(stream, "JPEG", exif=exif)
        payload = ImagePayload(stream.getvalue(), ImageFormat.JPEG)
        result = self.process(payload, PreprocessOptions(max_long_edge_px=800))
        space = result.coordinate_space
        self.assertTrue(space.cropped)
        self.assertTrue(space.dewarped)
        self.assertEqual(space.rotation_applied_degrees, 90)
        self.assertEqual(space.height, 800)
        self.assertAlmostEqual(space.width / space.height, 1063 / 1503, delta=0.01)
        self.assertAlmostEqual(space.scale_factor, 800 / 1504, delta=0.005)
        assert space.crop_quad is not None
        for point, (x, y) in zip(space.crop_quad, corners, strict=True):
            self.assertAlmostEqual(point.x, x, delta=5)
            self.assertAlmostEqual(point.y, y, delta=5)
        with Image.open(BytesIO(result.image.content)) as decoded:
            pixels = np.asarray(decoded)
            self.assertLess(pixels[60, 50, 1], 40)
            self.assertTrue(np.all(pixels[10, 10] > 230))
        disabled = self.process(payload, PreprocessOptions(auto_crop_dewarp=False))
        self.assertFalse(disabled.coordinate_space.cropped)
        self.assertEqual(disabled.image.width, 1400)

    def test_full_bleed_printed_frame_and_edge_content_are_preserved(self) -> None:
        page = _exam()
        draw = ImageDraw.Draw(page)
        draw.rectangle((45, 90, 435, 690), outline="black", width=9)
        draw.rectangle((0, 735, 499, 759), fill="blue")
        result = self.process(_payload(page))
        self.assertFalse(result.coordinate_space.cropped)
        self.assertFalse(result.coordinate_space.dewarped)
        self.assertIsNone(result.coordinate_space.crop_quad)
        with Image.open(BytesIO(result.image.content)) as decoded:
            self.assertEqual(decoded.tobytes(), page.tobytes())

    def test_small_or_low_contrast_rectangles_do_not_trigger_crop(self) -> None:
        for background, inset in (("black", 180), ("#eeeeee", 40)):
            page = Image.new("RGB", (500, 760), background)
            ImageDraw.Draw(page).rectangle((inset, inset, 500 - inset, 760 - inset), fill="white")
            self.assertIsNone(self.process(_payload(page)).coordinate_space.crop_quad)

    def test_long_edge_normalization_and_opt_out(self) -> None:
        payload = _payload(_exam())
        result = self.process(payload, PreprocessOptions(max_long_edge_px=380))
        self.assertEqual((result.image.width, result.image.height), (250, 380))
        self.assertEqual(result.coordinate_space.scale_factor, 0.5)
        skipped = self.process(
            payload, PreprocessOptions(normalize_size=False, max_long_edge_px=380)
        )
        self.assertEqual(skipped.image.height, 760)
        self.assertEqual(skipped.coordinate_space.scale_factor, 1.0)

    def test_transcode_all_input_formats_to_jpeg(self) -> None:
        for fmt in ImageFormat:
            with self.subTest(fmt=fmt):
                result = self.process(_payload(_exam(), fmt), PreprocessOptions())
                self.assertEqual((result.image.width, result.image.height), (500, 760))

    def test_alpha_and_palette_transparency_are_composited_on_white(self) -> None:
        palette = Image.new("P", (100, 150), 0)
        palette.putpalette([0, 0, 0, 255, 0, 0])
        palette.info["transparency"] = 0
        for page in (palette, Image.new("RGBA", palette.size), Image.new("LA", palette.size)):
            with self.subTest(mode=page.mode):
                result = self.process(_payload(page))
                with Image.open(BytesIO(result.image.content)) as decoded:
                    self.assertEqual(decoded.getpixel((0, 0)), (255, 255, 255))
        half = self.process(_payload(Image.new("RGBA", (40, 40), (255, 0, 0, 128))))
        with Image.open(BytesIO(half.image.content)) as decoded:
            self.assertEqual(decoded.getpixel((0, 0)), (255, 127, 127))

    def test_jpeg_budget_reduces_quality_then_resolution(self) -> None:
        noise = np.random.default_rng(7).integers(0, 256, (400, 300, 3), dtype=np.uint8)
        payload = _payload(Image.fromarray(noise))
        full = self.process(payload, PreprocessOptions())
        self.assertGreater(full.image.size_bytes, 80_000)
        reduced = self.process(payload, PreprocessOptions(max_payload_bytes=80_000))
        self.assertLessEqual(reduced.image.size_bytes, 80_000)
        self.assertEqual(reduced.coordinate_space.scale_factor, 1)
        for fmt in (ImageFormat.JPEG, ImageFormat.PNG):
            result = self.process(
                payload, PreprocessOptions(max_payload_bytes=12_000, target_format=fmt)
            )
            self.assertLessEqual(result.image.size_bytes, 12_000)
            self.assertLess(result.coordinate_space.scale_factor, 1)
            self.assertEqual(
                result.coordinate_space.scale_factor, result.coordinate_space.height / 400
            )
        with self.assertRaises(InvalidImageError) as caught:
            self.process(payload, PreprocessOptions(normalize_size=False, max_payload_bytes=1_000))
        self.assertEqual(caught.exception.code, ErrorCode.IMAGE_TOO_LARGE)

    def test_very_long_png_cannot_bypass_jpeg_dimension_limit(self) -> None:
        payload = _payload(Image.new("RGB", (66_000, 2), "white"))
        with self.assertRaises(InvalidImageError) as caught:
            self.process(payload, PreprocessOptions(normalize_size=False))
        self.assertEqual(caught.exception.code, ErrorCode.IMAGE_TOO_LARGE)
        result = self.process(payload, PreprocessOptions(max_long_edge_px=70_000))
        self.assertEqual(result.image.width, 65_500)

    def test_impossible_budget_and_noncanonical_format(self) -> None:
        payload = _payload(Image.new("RGB", (16, 16)))
        with self.assertRaises(InvalidImageError) as caught:
            self.process(payload, PreprocessOptions(max_payload_bytes=1))
        self.assertEqual(caught.exception.code, ErrorCode.IMAGE_TOO_LARGE)
        with self.assertRaises(InvalidImageError):
            self.process(payload, PreprocessOptions(target_format=ImageFormat.WEBP))

    def test_reject_empty_corrupt_and_truncated_images(self) -> None:
        valid = _payload(_exam()).content
        for content in (b"", b"not an image", valid[: len(valid) // 2]):
            with self.assertRaises(InvalidImageError) as caught:
                self.process(ImagePayload(content, ImageFormat.PNG))
            self.assertEqual(caught.exception.code, ErrorCode.INVALID_IMAGE)

    def test_pixel_limit_rejects_before_loading_and_maps_pillow_bombs(self) -> None:
        valid = _payload(Image.new("RGB", (32, 32)))
        data = bytearray(valid.content)
        data[16:24] = struct.pack(">II", 8000, 5001)
        data[29:33] = struct.pack(">I", zlib.crc32(data[12:29]))
        with self.assertRaises(InvalidImageError) as caught:
            self.process(ImagePayload(bytes(data), ImageFormat.PNG))
        self.assertEqual(caught.exception.code, ErrorCode.IMAGE_TOO_LARGE)
        with (
            patch.object(Image, "MAX_IMAGE_PIXELS", 100),
            self.assertRaises(InvalidImageError) as bomb,
        ):
            self.process(valid)
        self.assertEqual(bomb.exception.code, ErrorCode.IMAGE_TOO_LARGE)

    def test_webp_pixel_limit_rejects_before_pillow_open(self) -> None:
        oversized_webp = (
            b"RIFF\x18\x00\x00\x00WEBPVP8X\x0a\x00\x00\x00\x00\x00\x00\x00"
            + (10_000 - 1).to_bytes(3, "little")
            + (10_000 - 1).to_bytes(3, "little")
        )
        with (
            patch("paper_eraser.adapters.preprocessing.opencv_preprocessor.Image.open") as open_mock,
            self.assertRaises(InvalidImageError) as caught,
        ):
            OpenCVPreprocessor().preprocess(ImagePayload(oversized_webp, ImageFormat.WEBP), PNG)
        self.assertEqual(caught.exception.code, ErrorCode.IMAGE_TOO_LARGE)
        open_mock.assert_not_called()

    def test_gray_sheet_with_white_answer_box_and_outside_text_is_not_cropped(self) -> None:
        page = Image.new("RGB", (500, 760), "#b8b8b8")
        draw = ImageDraw.Draw(page)
        draw.text((35, 22), "1. Read and choose the correct answer:", fill="black", font_size=18)
        draw.rectangle((30, 70, 470, 690), fill="white")
        draw.text((35, 712), "2. Explain your reasoning below:", fill="black", font_size=18)
        result = self.process(_payload(page))
        self.assertFalse(result.coordinate_space.cropped)
        self.assertFalse(result.coordinate_space.dewarped)
        self.assertIsNone(result.coordinate_space.crop_quad)
        self.assertEqual((result.image.width, result.image.height), (500, 760))

    def test_landscape_exam_with_vertical_column_dividers_is_not_rotated(self) -> None:
        page = Image.new("RGB", (760, 500), "white")
        draw = ImageDraw.Draw(page)
        draw.text((40, 28), "Grade 3 Math Quiz", fill="black", font_size=22)
        for x in (190, 380, 570):
            draw.line((x, 80, x, 460), fill="black", width=3)
        result = self.process(_payload(page))
        self.assertEqual(result.coordinate_space.rotation_applied_degrees, 0)
        self.assertEqual((result.image.width, result.image.height), (760, 500))

    def test_portrait_frame_with_sideways_text_is_rotated(self) -> None:
        landscape_exam = _exam((760, 500))
        portrait_sideways = landscape_exam.transpose(Image.Transpose.ROTATE_90)
        result = self.process(_payload(portrait_sideways))
        self.assertEqual(result.coordinate_space.rotation_applied_degrees, 90)
        self.assertEqual((result.image.width, result.image.height), (760, 500))

    def test_tilted_portrait_quad_preserves_top_edge_orientation(self) -> None:
        photo = Image.new("RGB", (1000, 1000), "#303030")
        draw = ImageDraw.Draw(photo)
        corners = [(450, 60), (855, 390), (410, 930), (55, 420)]
        draw.polygon(corners, fill="white")
        result = self.process(_payload(photo))
        space = result.coordinate_space
        self.assertTrue(space.cropped)
        self.assertTrue(space.dewarped)
        self.assertGreater(space.height, space.width)
        assert space.crop_quad is not None
        self.assertAlmostEqual(space.crop_quad[0].x, 450, delta=8)
        self.assertAlmostEqual(space.crop_quad[0].y, 60, delta=8)

    def test_heif_container_irot_without_exif_orientation_reports_rotation(self) -> None:
        page = _exam((320, 240))
        exif = Image.Exif()
        exif[274] = 6
        stream = BytesIO()
        page.save(stream, "HEIF", exif=exif.tobytes())
        heic_bytes = stream.getvalue()
        from paper_eraser.adapters.preprocessing.image_probe import probe_heic_primary_transform

        self.assertEqual(probe_heic_primary_transform(heic_bytes), (90, False))

        # Test full preprocess when source.info lacks original_orientation (irot-only).
        raw_open = Image.open

        def open_without_original_orientation(*args: object, **kwargs: object) -> Image.Image:
            opened = raw_open(*args, **kwargs)  # type: ignore[arg-type]
            opened.info.pop("original_orientation", None)
            return opened

        with patch("paper_eraser.adapters.preprocessing.opencv_preprocessor.Image.open", side_effect=open_without_original_orientation):
            result = self.process(ImagePayload(heic_bytes, ImageFormat.HEIC))
        self.assertEqual(result.coordinate_space.rotation_applied_degrees, 90)
        self.assertEqual((result.image.width, result.image.height), (240, 320))

    def test_adapters_import_does_not_eagerly_load_cv2(self) -> None:
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys, paper_eraser.adapters; assert 'cv2' not in sys.modules",
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
