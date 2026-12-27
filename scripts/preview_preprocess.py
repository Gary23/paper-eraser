#!/usr/bin/env python3
"""Build a self-contained, offline comparison of OpenCV preprocessing results."""

from __future__ import annotations

import argparse
from base64 import b64encode
from collections.abc import Iterator
from html import escape
from io import BytesIO
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from paper_eraser.adapters.preprocessing.opencv_preprocessor import (
    _CLOCKWISE_TRANSPOSE,
    OpenCVPreprocessor,
    _apply_orientation,
)
from paper_eraser.domain.enums import ImageFormat
from paper_eraser.domain.errors import InvalidImageError
from paper_eraser.domain.models import ImagePayload, NormalizedCropRect, Point2D, PreprocessOptions

_FORMATS = {
    ".jpg": ImageFormat.JPEG,
    ".jpeg": ImageFormat.JPEG,
    ".png": ImageFormat.PNG,
    ".webp": ImageFormat.WEBP,
    ".bmp": ImageFormat.BMP,
    ".heic": ImageFormat.HEIC,
    ".heif": ImageFormat.HEIC,
}
_METRICS = (
    "Input (format · bytes · W×H)",
    "Output (format · bytes · W×H)",
    "rotation_applied_degrees",
    "cropped",
    "dewarped",
    "scale_factor",
    "duration_ms",
)
_PREVIEW_EDGE = 760
_HTML_START = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Offline preprocessing comparison</title>
<style>
  body { margin: 2rem auto; padding: 0 1rem; max-width: 82rem; font: 1rem system-ui;
         color: #232923; background: #f7f8f4; overflow-wrap: anywhere; }
  .table { overflow-x: auto; }
  table { width: 100%; border-collapse: collapse; background: white; }
  th, td { padding: .6rem; border-bottom: 1px solid #d8ddd4; text-align: left; }
  section { margin-top: 2rem; padding: 1rem; background: white; border: 1px solid #d8ddd4; }
  dl { display: flex; flex-wrap: wrap; gap: .75rem 1.5rem; }
  dt, figcaption { font-weight: 600; }
  dd { margin: .2rem 0 0; }
  .previews { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 16rem), 1fr));
              gap: 1rem; }
  figure { margin: 0; text-align: center; background: #edf0e9; padding: .75rem; }
  img { display: block; margin: .5rem auto 0; max-width: 100%; max-height: 32rem; }
</style>
</head>
<body>
<h1>Offline preprocessing comparison</h1>
"""


def _exam() -> Image.Image:
    page = Image.new("RGB", (780, 1100), "#fffdf7")
    draw = ImageDraw.Draw(page)
    draw.text((60, 50), "MATHEMATICS   /   PRACTICE SHEET", fill="#18324d", font_size=28)
    draw.line((60, 94, 720, 94), fill="#477695", width=3)
    for number, y in enumerate(range(135, 1000, 60), 1):
        draw.text(
            (65, y),
            f"{number:02}.   12 + 23 = ____       42 - 15 = ____       3 x 7 = ____",
            fill="#252525",
            font_size=23,
        )
    draw.text((65, 1040), "Name: _________________________", fill="#18324d", font_size=22)
    return page


def _synthetic_samples() -> Iterator[tuple[str, ImagePayload]]:
    page = _exam()
    corners = np.array([[0, 0], [779, 0], [779, 1099], [0, 1099]], dtype=np.float32)
    tilted = np.array([[175, 90], [970, 155], [900, 1280], [100, 1190]], dtype=np.float32)
    transform = cv2.getPerspectiveTransform(corners, tilted)
    photo = Image.fromarray(
        cv2.warpPerspective(np.asarray(page), transform, (1100, 1380), borderValue=(45, 40, 35))
    )
    sideways = Image.Transpose.ROTATE_90
    exif_photo = photo.transpose(sideways)
    exif_photo.getexif()[274] = 6
    for name, frame, fmt in (
        ("tilted-paper-on-dark-desk.jpg", photo, ImageFormat.JPEG),
        ("sideways-sheet.png", page.transpose(sideways), ImageFormat.PNG),
        ("exif-rotated-photo.jpg", exif_photo, ImageFormat.JPEG),
        ("full-bleed-high-res.png", page.resize((3120, 4400)), ImageFormat.PNG),
    ):
        with BytesIO() as content:
            if fmt == ImageFormat.JPEG:
                frame.save(content, fmt.name, quality=93, exif=frame.getexif())
            else:
                frame.save(content, fmt.name)
            yield name, ImagePayload(content.getvalue(), fmt)


def _preview(source: Image.Image) -> Image.Image:
    rgba = source.convert("RGBA")
    rgba.thumbnail((_PREVIEW_EDGE, _PREVIEW_EDGE), Image.Resampling.LANCZOS)
    preview = Image.new("RGB", rgba.size, "white")
    preview.paste(rgba, mask=rgba.getchannel("A"))
    return preview


def _quad_preview(
    source: Image.Image, payload: ImagePayload, rotation: int, quad: tuple[Point2D, ...]
) -> Image.Image:
    # Replay the adapter's EXIF transform (including reflection) before the content rotation.
    exif_rotation = _apply_orientation(source, payload.content)
    preview = _preview(source)
    width, height = source.size
    angle = (rotation - exif_rotation) % 360
    if angle:
        preview = preview.transpose(_CLOCKWISE_TRANSPOSE[angle])
    if angle in (90, 270):
        width, height = height, width

    points = [
        (round(point.x * preview.width / width), round(point.y * preview.height / height))
        for point in quad
    ]
    draw = ImageDraw.Draw(preview)
    draw.line([*points, points[0]], fill="#102e24", width=7)
    draw.line([*points, points[0]], fill="#33f5a6", width=3)
    font = ImageFont.load_default(size=17)
    for (x, y), label in zip(points, ("TL", "TR", "BR", "BL"), strict=True):
        draw.ellipse((x - 4, y - 4, x + 4, y + 4), fill="#33f5a6", outline="#102e24")
        label_x = min(max(x + 8, 2), preview.width - 28)
        label_y = min(max(y - 21, 2), preview.height - 20)
        draw.text(
            (label_x, label_y),
            label,
            font=font,
            fill="white",
            stroke_width=2,
            stroke_fill="#102e24",
        )
    return preview


def _figure(caption: str, image: Image.Image, *, png: bool = False) -> str:
    fmt = "png" if png else "jpeg"
    with BytesIO() as content:
        image.save(content, fmt.upper())
        data = b64encode(content.getvalue()).decode("ascii")
    label = escape(caption)
    return (
        f"<figure><figcaption>{label}</figcaption>"
        f'<img alt="{label}" src="data:image/{fmt};base64,{data}"></figure>'
    )


def _sample_html(
    name: str, payload: ImagePayload, preprocessor: OpenCVPreprocessor, options: PreprocessOptions
) -> tuple[str, str]:
    result = preprocessor.preprocess(payload, options)
    space = result.coordinate_space
    with Image.open(BytesIO(payload.content)) as source:
        input_size = source.size
        figures = [_figure("Original · decoded pixels", _preview(source))]
        if space.crop_quad is not None:
            overlay = _quad_preview(
                source, payload, space.rotation_applied_degrees, space.crop_quad
            )
            figures.append(
                _figure("Oriented frame · crop_quad (TL / TR / BR / BL)", overlay, png=True)
            )
    with Image.open(BytesIO(result.image.content)) as canonical:
        figures.append(
            _figure("preprocessed", _preview(canonical), png=options.target_format == "png")
        )
    values = (
        f"{payload.image_format} · {payload.size_bytes:,} B · {input_size[0]}×{input_size[1]}",
        f"{result.image.image_format} · {result.image.size_bytes:,} B · {space.width}×{space.height}",
        f"{space.rotation_applied_degrees}°",
        str(space.cropped),
        str(space.dewarped),
        f"{space.scale_factor:.4f}",
        str(result.duration_ms),
    )
    title = escape(name)
    cells = "".join(f"<td>{escape(value)}</td>" for value in values)
    details = "".join(
        f"<div><dt>{escape(label)}</dt><dd>{escape(value)}</dd></div>"
        for label, value in zip(_METRICS, values, strict=True)
    )
    section = (
        f"<section><h2>{title}</h2><dl>{details}</dl>"
        f'<div class="previews">{"".join(figures)}</div></section>'
    )
    return f'<tr><th scope="row">{title}</th>{cells}</tr>', section


def _positive_int(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return number


def _manual_crop(value: str) -> NormalizedCropRect:
    try:
        left, top, right, bottom = map(float, value.split(","))
        rect = NormalizedCropRect(left, top, right, bottom)
        rect.validate()
    except (ValueError, InvalidImageError):
        raise argparse.ArgumentTypeError("expected normalized left,top,right,bottom") from None
    return rect


def main() -> int:
    defaults = PreprocessOptions()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--input-dir", type=Path, help="Scan supported images directly in this directory"
    )
    parser.add_argument(
        "--synthetic", action="store_true", help="Include four generated exam photos"
    )
    parser.add_argument("--output", type=Path, default=Path("tmp/preprocess-report.html"))
    parser.add_argument("--max-long-edge-px", type=_positive_int, default=defaults.max_long_edge_px)
    parser.add_argument(
        "--target-format", choices=("jpeg", "png"), default=defaults.target_format.value
    )
    parser.add_argument(
        "--manual-rotation",
        type=int,
        choices=(0, 90, 180, 270),
        help="Clockwise rotation after EXIF, overriding automatic text orientation",
    )
    parser.add_argument(
        "--manual-crop",
        type=_manual_crop,
        metavar="left,top,right,bottom",
        help="Normalized bounds in the rotated image, overriding paper detection",
    )
    args = parser.parse_args()
    input_dir: Path | None = args.input_dir
    output: Path = args.output
    if input_dir is None and not args.synthetic:
        parser.error("specify --input-dir, --synthetic, or both")

    paths: list[Path] = []
    if input_dir is not None:
        try:
            paths = sorted(
                path
                for path in input_dir.iterdir()
                if path.suffix.lower() in _FORMATS and path.is_file()
            )
        except OSError as error:
            parser.error(str(error))
        if not paths and not args.synthetic:
            parser.error(f"no supported images in {input_dir}")

    options = PreprocessOptions(
        max_long_edge_px=args.max_long_edge_px,
        target_format=ImageFormat(args.target_format),
        manual_rotation_degrees=args.manual_rotation,
        manual_crop_rect=args.manual_crop,
    )
    preprocessor = OpenCVPreprocessor()
    rows: list[str] = []
    sections: list[str] = []
    failures: list[str] = []
    if args.synthetic:
        for name, payload in _synthetic_samples():
            try:
                row, section = _sample_html(name, payload, preprocessor, options)
            except InvalidImageError as error:
                failures.append(f"<li>{escape(name)} · {escape(str(error))}</li>")
            else:
                rows.append(row)
                sections.append(section)
    for path in paths:
        try:
            payload = ImagePayload(path.read_bytes(), _FORMATS[path.suffix.lower()])
            row, section = _sample_html(path.name, payload, preprocessor, options)
        except (OSError, InvalidImageError) as error:
            failures.append(f"<li>{escape(path.name)} · {escape(str(error))}</li>")
        else:
            rows.append(row)
            sections.append(section)

    headers = "".join(f'<th scope="col">{escape(label)}</th>' for label in ("Sample", *_METRICS))
    errors = f"<h2>Failed samples</h2><ul>{''.join(failures)}</ul>" if failures else ""
    report = (
        f"{_HTML_START}<h2>Summary</h2><p>{len(rows)} processed · {len(failures)} failed</p>"
        f'<div class="table"><table><thead><tr>{headers}</tr></thead>'
        f"<tbody>{''.join(rows)}</tbody></table></div>"
        f"{errors}{''.join(sections)}</body></html>\n"
    )
    try:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(report, encoding="utf-8", errors="backslashreplace")
    except OSError as error:
        parser.error(str(error))
    print(f"Wrote {output} ({len(rows)} processed, {len(failures)} failed)")
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
