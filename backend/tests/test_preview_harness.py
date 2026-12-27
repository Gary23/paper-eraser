"""Exercise the offline HTML preview through its command-line entry point."""

from __future__ import annotations

import re
import subprocess
import sys
import tempfile
import unittest
from base64 import b64decode
from io import BytesIO
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "preview_preprocess.py"


class TestPreviewHarness(unittest.TestCase):
    def test_synthetic_report_contains_metrics_and_embedded_previews(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory) / "nested" / "report.html"
            subprocess.run(
                [sys.executable, str(SCRIPT), "--synthetic", "--output", str(report)],
                cwd=ROOT,
                check=True,
                capture_output=True,
            )
            html = report.read_text(encoding="utf-8")

        self.assertIn("4 processed · 0 failed", html)
        self.assertIn("<table>", html)
        for label in (
            "rotation_applied_degrees",
            "cropped",
            "dewarped",
            "scale_factor",
            "duration_ms",
        ):
            self.assertIn(f"<dt>{label}</dt>", html)
        for name, rotation, cropped in (
            ("tilted-paper-on-dark-desk.jpg", 0, True),
            ("sideways-sheet.png", 90, False),
            ("exif-rotated-photo.jpg", 90, True),
            ("full-bleed-high-res.png", 0, False),
        ):
            with self.subTest(sample=name):
                row = html.split(f'<th scope="row">{name}</th>', 1)[1].split("</tr>", 1)[0]
                self.assertIn(f"<td>{rotation}°</td><td>{cropped}</td><td>{cropped}</td>", row)
                self.assertRegex(row, r" · [\d,]+ B · \d+×\d+</td>")
        self.assertIn("1702×2400</td>", html)
        self.assertEqual(html.count("crop_quad (TL / TR / BR / BL)</figcaption>"), 2)
        previews = re.findall(r'<img [^>]*src="data:image/(jpeg|png);base64,([^"]+)"', html)
        self.assertEqual(len(previews), 10)
        for fmt, data in previews:
            with Image.open(BytesIO(b64decode(data, validate=True))) as image:
                image.load()
                self.assertEqual(image.format, fmt.upper())
                self.assertLessEqual(max(image.size), 760)

    def test_manual_overrides_rotate_overlay_and_crop_output(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            page = Image.new("RGB", (160, 120), "white")
            page.paste("red", (0, 0, 80, 60))
            page.getexif()[274] = 6
            page.save(root / "photo.png", exif=page.getexif())
            report = root / "report.html"
            for angle, total in ((180, 270), (270, 0)):
                with self.subTest(angle=angle):
                    subprocess.run(
                        [
                            sys.executable,
                            str(SCRIPT),
                            "--input-dir",
                            str(root),
                            "--output",
                            str(report),
                            "--target-format",
                            "png",
                            "--manual-rotation",
                            str(angle),
                            "--manual-crop",
                            "0,0,0.5,0.5",
                        ],
                        cwd=ROOT,
                        check=True,
                        capture_output=True,
                    )
                    html = report.read_text(encoding="utf-8")
                    self.assertIn(f"<td>{total}°</td><td>True</td><td>False</td>", html)
                    overlay, output = re.findall(r'data:image/png;base64,([^"]+)', html)
                    expected = page.rotate(-total, expand=True)
                    w, h = expected.size
                    with Image.open(BytesIO(b64decode(overlay))) as preview:
                        self.assertEqual(preview.size, expected.size)
                        for point in ((w // 4, h // 4), (w // 4, 3 * h // 4)):
                            self.assertEqual(preview.getpixel(point), expected.getpixel(point))
                        self.assertEqual(preview.getpixel((w // 2, h // 4)), (51, 245, 166))
                    with Image.open(BytesIO(b64decode(output))) as cropped:
                        self.assertEqual(cropped.size, (w // 2, h // 2))
                        self.assertEqual(
                            cropped.tobytes(), expected.crop((0, 0, w // 2, h // 2)).tobytes()
                        )

    def test_directory_report_escapes_names_and_handles_invalid_images(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            Image.new("RGB", (80, 120), "white").save(root / '<exam & "1">.WEBP')
            (root / "<bad>.jpg").write_bytes(b"broken")
            (root / "ignored.txt").write_text("ignored", encoding="utf-8")
            report = root / "report.html"
            result = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    "--input-dir",
                    str(root),
                    "--output",
                    str(report),
                    "--max-long-edge-px",
                    "60",
                    "--target-format",
                    "png",
                ],
                cwd=ROOT,
                check=False,
                capture_output=True,
            )
            html = report.read_text(encoding="utf-8")

        self.assertEqual(result.returncode, 1)
        self.assertIn("1 processed · 1 failed", html)
        self.assertIn("&lt;exam &amp; &quot;1&quot;&gt;.WEBP", html)
        self.assertIn("&lt;bad&gt;.jpg", html)
        self.assertNotIn("<bad>", html)
        self.assertNotIn("ignored.txt", html)
        self.assertRegex(html, r"png · [\d,]+ B · 40×60")
