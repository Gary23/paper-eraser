"""Normalize camera photos into the shared restore/erase pixel coordinate space."""

from __future__ import annotations

from io import BytesIO
from math import isclose
from time import perf_counter

import cv2
import numpy as np
import pillow_heif
from numpy.typing import NDArray
from PIL import Image, ImageOps

from paper_eraser.adapters.preprocessing.image_probe import (
    probe_heic_primary_transform,
    probe_image_dimensions,
)
from paper_eraser.domain.enums import ErrorCode, ImageFormat
from paper_eraser.domain.errors import InvalidImageError
from paper_eraser.domain.models import (
    CanonicalCoordinateSpace,
    ImagePayload,
    NormalizedCropRect,
    Point2D,
    PreprocessOptions,
    PreprocessResult,
)

pillow_heif.register_heif_opener()

_MAX_PIXELS = 40_000_000
_MAX_JPEG_EDGE = 65_500
_PREVIEW_EDGE = 1200
_MIN_WORKING_EDGE = 4000
# Clockwise rotation, with any horizontal reflection applied afterwards.
_EXIF_ROTATION = {3: 180, 4: 180, 5: 90, 6: 90, 7: 270, 8: 270}
_CLOCKWISE_TRANSPOSE = {
    90: Image.Transpose.ROTATE_270,
    180: Image.Transpose.ROTATE_180,
    270: Image.Transpose.ROTATE_90,
}
_Pixels = NDArray[np.uint8]
_Quad = tuple[Point2D, Point2D, Point2D, Point2D]


def _apply_orientation(source: Image.Image, content: bytes, *, orient: bool = True) -> int:
    exif = source.getexif()
    orientation = exif.get(274, 1)
    if source.format == "HEIF":
        container_transform = probe_heic_primary_transform(content)
        if container_transform is not None:
            # libheif already applied primary-item irot/imir on decode; reflect it even when auto_orient=False.
            irot_cw, _ = container_transform
            if not orient:
                return irot_cw
            exif_rot = _EXIF_ROTATION.get(orientation, 0)
            return irot_cw if orientation == 1 else (irot_cw or exif_rot)
        if not orient:
            return 0
        if source.info.get("original_orientation"):
            orientation = source.info["original_orientation"]
            exif[274] = orientation
    elif not orient:
        return 0
    ImageOps.exif_transpose(source, in_place=True)
    return _EXIF_ROTATION.get(orientation, 0)


def _decode(image: ImagePayload, orient: bool) -> tuple[Image.Image, int]:
    if not image.content:
        raise InvalidImageError("Empty image.")
    probed = probe_image_dimensions(image.content, image.image_format)
    if probed is not None and probed[0] * probed[1] > _MAX_PIXELS:
        raise InvalidImageError("Too many image pixels.", code=ErrorCode.IMAGE_TOO_LARGE)
    decoder = "HEIF" if image.image_format == ImageFormat.HEIC else image.image_format.name
    try:
        with Image.open(BytesIO(image.content), formats=[decoder]) as source:
            if source.width * source.height > _MAX_PIXELS:
                raise InvalidImageError("Too many image pixels.", code=ErrorCode.IMAGE_TOO_LARGE)
            source.load()
            rotation = _apply_orientation(source, image.content, orient=orient)
            if "A" in source.getbands() or "transparency" in source.info:
                rgba = source if source.mode == "RGBA" else source.convert("RGBA")
                rgb = Image.new("RGB", rgba.size, "white")
                rgb.paste(rgba, mask=rgba.getchannel("A"))
                if rgba is not source:
                    rgba.close()
            else:
                rgb = source.convert("RGB")
            rgb.info.clear()
            return rgb, rotation
    except Image.DecompressionBombError:
        raise InvalidImageError("Too many image pixels.", code=ErrorCode.IMAGE_TOO_LARGE) from None
    except (OSError, ValueError, SyntaxError, EOFError, TypeError, OverflowError):
        raise InvalidImageError("Cannot decode image.") from None


def _scaled_size(size: tuple[int, int], edge: int) -> tuple[int, int]:
    width, height = size
    ratio = edge / max(size)
    return max(1, round(width * ratio)), max(1, round(height * ratio))


def _preview(image: Image.Image) -> _Pixels:
    if max(image.size) > _PREVIEW_EDGE:
        image = image.resize(_scaled_size(image.size, _PREVIEW_EDGE), Image.Resampling.BILINEAR)
    return np.asarray(image.convert("L"))


def _line_score(ink: _Pixels) -> int:
    """Count horizontal text-like runs, ignoring solid divider lines and borders."""
    min_dim = min(ink.shape)
    gap = max(3, min_dim // 40)
    joined = cv2.morphologyEx(ink, cv2.MORPH_CLOSE, np.ones((1, gap), np.uint8))
    num_labels, _, stats, _ = cv2.connectedComponentsWithStats(joined)
    count = 0
    max_height = max(12, int(min_dim * 0.12))
    min_width = min_dim * 0.10
    for idx in range(1, num_labels):
        x, y, width, height, _ = (int(v) for v in stats[idx])
        if height < 5 or height > max_height or width < min_width or width < 5 * height:
            continue
        raw_patch = ink[y : y + height, x : x + width]
        fill_ratio = float(np.count_nonzero(raw_patch)) / float(width * height)
        if fill_ratio > 0.78:
            # Solid straight divider rules have near-100% density without character gaps.
            continue
        sub_count, _ = cv2.connectedComponents(raw_patch)
        if sub_count - 1 >= 3:
            count += 1
    return count


def _is_sideways(gray: _Pixels) -> bool:
    height, width = gray.shape
    if min(height, width) < 32:
        return False
    ink = cv2.adaptiveThreshold(
        gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 31, 12
    )
    ink = np.asarray(ink, dtype=np.uint8)
    vertical = _line_score(ink.T)
    return vertical >= 3 and vertical > 2 * _line_score(ink)


def _ordered_corners(points: NDArray[np.float32]) -> NDArray[np.float32]:
    """Order convex quad clockwise starting from the upper-left corner of the top edge."""
    if cv2.contourArea(points, oriented=True) < 0:
        points = points[::-1]
    best_idx = 0
    best_score = float("inf")
    any_top_lr = any(float(points[(i + 1) % 4][0] - points[i][0]) > 0 for i in range(4))
    for i in range(4):
        p0, p1 = points[i], points[(i + 1) % 4]
        if any_top_lr and float(p1[0] - p0[0]) <= 0:
            continue
        mid_y = (float(p0[1]) + float(p1[1])) * 0.5
        if mid_y < best_score:
            best_score = mid_y
            best_idx = i
    return np.roll(points, -best_idx, axis=0)


def _paper_shape(points: NDArray[np.float32]) -> tuple[int, int] | None:
    sides = np.roll(points, -1, axis=0) - points
    lengths = np.linalg.norm(sides, axis=1)
    if lengths.min() < 16 or lengths.max() > 3 * lengths.min():
        return None
    unit = sides / lengths[:, None]
    cosines = (unit * np.roll(unit, 1, axis=0)).sum(axis=1)
    if np.abs(cosines).max() > 0.6:
        return None
    return round(float(max(lengths[::2]))) + 1, round(float(max(lengths[1::2]))) + 1


def _has_outside_printed_text(gray: _Pixels, mask: _Pixels) -> bool:
    """Detect structured dark ink strokes outside the candidate crop to avoid clipping questions."""
    outside = cv2.erode(
        np.where(mask == 0, 255, 0).astype(np.uint8),
        np.ones((5, 5), np.uint8),
    )
    if not np.any(outside):
        return False
    local_bg = cv2.GaussianBlur(gray, (21, 21), 0)
    dark_contrast = (local_bg.astype(np.int16) - gray.astype(np.int16) > 22) & (outside > 0)
    num_labels, _, stats, _ = cv2.connectedComponentsWithStats(
        dark_contrast.astype(np.uint8) * 255
    )
    max_stroke_h = max(12, int(gray.shape[0] * 0.15))
    max_stroke_w = max(12, int(gray.shape[1] * 0.60))
    text_strokes = 0
    for idx in range(1, num_labels):
        _, _, w, h, area = (int(v) for v in stats[idx])
        if area >= 6 and 3 <= h <= max_stroke_h and 1 <= w <= max_stroke_w:
            text_strokes += 1
            if text_strokes >= 4:
                return True
    return False


def _find_paper(gray: _Pixels) -> NDArray[np.float32] | None:
    """Only consider the outermost bright sheet, never nested printed rectangles."""
    if min(gray.shape) < 32:
        return None
    blurred = cv2.GaussianBlur(gray, (5, 5), 0)
    _, bright = cv2.threshold(blurred, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)
    closed = cv2.morphologyEx(bright, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    contours, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None
    contour = max(contours, key=cv2.contourArea)
    approx = cv2.approxPolyDP(contour, 0.02 * cv2.arcLength(contour, True), True)
    if len(approx) != 4 or not cv2.isContourConvex(approx):
        return None
    area = cv2.contourArea(approx)
    if not 0.20 <= area / gray.size <= 0.96 or cv2.contourArea(contour) < 0.93 * area:
        return None
    points = approx.reshape(4, 2)
    if np.any(points < 2) or np.any(points >= np.array(gray.shape[::-1]) - 2):
        return None
    # Check for a contrasting desk beyond the entire sheet, and ensure no outside text is clipped.
    mask = np.asarray(cv2.fillConvexPoly(np.zeros_like(gray), points, 255), dtype=np.uint8)
    paper = float(np.median(gray[mask != 0]))
    if paper < 140 or float(np.percentile(gray[mask == 0], 80)) > paper - 30:
        return None
    if _has_outside_printed_text(gray, mask):
        return None
    return _ordered_corners(points.astype(np.float32))


def _dewarp(
    image: Image.Image,
    gray: _Pixels,
    *,
    quad_scale: tuple[float, float] = (1.0, 1.0),
) -> tuple[Image.Image, _Quad | None]:
    points = _find_paper(gray)
    if points is None:
        return image, None
    points *= np.array(image.size) / gray.shape[::-1]
    size = _paper_shape(points)
    if size is None or size[0] * size[1] > _MAX_PIXELS or max(image.size) >= 32767:
        return image, None
    width, height = size
    dest = np.array(
        [[0, 0], [width - 1, 0], [width - 1, height - 1], [0, height - 1]], dtype=np.float32
    )
    matrix = cv2.getPerspectiveTransform(points, dest)
    src_array = np.asarray(image)
    warped = cv2.warpPerspective(src_array, matrix, size)
    sx, sy = quad_scale
    tl, tr, br, bl = (Point2D(float(x) * sx, float(y) * sy) for x, y in points)
    return Image.fromarray(warped), (tl, tr, br, bl)


def _manual_crop(image: Image.Image, rect: NormalizedCropRect) -> tuple[Image.Image, _Quad]:
    left, right = rect.left * image.width, rect.right * image.width
    top, bottom = rect.top * image.height, rect.bottom * image.height
    # Reject subpixel selections even when rounding would span a pixel boundary.
    shortest = min(right - left, bottom - top)
    # Add tiny tolerance so exact half-pixel spans (e.g. 14.499999999999998) do not collapse.
    x0 = min(image.width, int(left + 0.5 + 1e-9))
    y0 = min(image.height, int(top + 0.5 + 1e-9))
    x1 = min(image.width, int(right + 0.5 + 1e-9))
    y1 = min(image.height, int(bottom + 0.5 + 1e-9))
    if (shortest < 1 and not isclose(shortest, 1)) or x0 >= x1 or y0 >= y1:
        raise InvalidImageError("Crop must span at least one pixel on each axis.")
    quad = (Point2D(x0, y0), Point2D(x1, y0), Point2D(x1, y1), Point2D(x0, y1))
    if (x0, y0, x1, y1) == (0, 0, image.width, image.height):
        return image, quad
    return image.crop((x0, y0, x1, y1)), quad


def _encode(image: Image.Image, options: PreprocessOptions) -> tuple[bytes, tuple[int, int], float]:
    """Prefer preserving resolution. Shrink only when quality adjustment is insufficient."""
    original_edge = max(image.size)
    edge = min(original_edge, options.max_long_edge_px) if options.normalize_size else original_edge
    jpeg = options.target_format == ImageFormat.JPEG
    if jpeg and edge > _MAX_JPEG_EDGE:
        if not options.normalize_size:
            raise InvalidImageError(
                "JPEG dimension limit exceeded.", code=ErrorCode.IMAGE_TOO_LARGE
            )
        edge = _MAX_JPEG_EDGE
    quality = max(1, min(100, options.jpeg_quality))
    min_quality = 40 if options.normalize_size else 1
    while True:
        frame = (
            image
            if edge == original_edge
            else image.resize(_scaled_size(image.size, edge), Image.Resampling.LANCZOS)
        )
        while True:
            stream = BytesIO()
            if jpeg:
                frame.save(stream, "JPEG", quality=quality)
            else:
                frame.save(stream, "PNG")
            if stream.tell() <= options.max_payload_bytes:
                return stream.getvalue(), frame.size, edge / original_edge
            if not jpeg or quality <= min_quality:
                break
            quality = max(min_quality, quality - 10)
        if not options.normalize_size or edge <= 1:
            raise InvalidImageError("Encoded image exceeds budget.", code=ErrorCode.IMAGE_TOO_LARGE)
        edge = max(1, int(edge * 0.85))


class OpenCVPreprocessor:
    @property
    def name(self) -> str:
        return "opencv-preprocessor"

    def preprocess(self, image: ImagePayload, options: PreprocessOptions) -> PreprocessResult:
        start = perf_counter()
        if not options.target_format.is_normalized_output_format:
            raise InvalidImageError("Output must be JPEG or PNG.")
        if options.normalize_size and options.max_long_edge_px <= 0:
            raise InvalidImageError("Long edge must be positive.")
        angle = options.manual_rotation_degrees
        if angle is not None and (type(angle) is not int or angle not in (0, 90, 180, 270)):
            raise InvalidImageError("Invalid manual rotation.")
        rect = options.manual_crop_rect
        if rect is not None:
            if not isinstance(rect, NormalizedCropRect):
                raise InvalidImageError("Invalid crop rectangle.")
            rect.validate()
        rgb, rotation = _decode(image, options.auto_orient)
        quad = None
        pre_scale = 1.0
        quad_scale = (1.0, 1.0)

        # Bound working resolution before heavy numpy/OpenCV perspective allocation on 2C2G hosts.
        if options.normalize_size and rect is None:
            working_edge = max(_MIN_WORKING_EDGE, options.max_long_edge_px * 2)
            if max(rgb.size) > working_edge:
                orig_w, orig_h = rgb.size
                resized = rgb.resize(_scaled_size(rgb.size, working_edge), Image.Resampling.BILINEAR)
                rgb.close()
                rgb = resized
                quad_scale = (orig_w / rgb.width, orig_h / rgb.height)
                pre_scale = rgb.width / orig_w

        gray = None
        if angle is None and options.auto_orient:
            gray = _preview(rgb)
            angle = 90 if _is_sideways(gray) else 0
        if angle:
            transposed = rgb.transpose(_CLOCKWISE_TRANSPOSE[angle])
            rgb.close()
            rgb = transposed
            if gray is not None:
                gray = np.rot90(gray, -(angle // 90))
            if angle in (90, 270):
                quad_scale = (quad_scale[1], quad_scale[0])
            rotation = (rotation + angle) % 360

        if rect is not None:
            cropped, quad = _manual_crop(rgb, rect)
            if cropped is not rgb:
                rgb.close()
                rgb = cropped
        elif options.auto_crop_dewarp:
            if gray is None:
                gray = _preview(rgb)
            warped, quad = _dewarp(rgb, gray, quad_scale=quad_scale)
            if warped is not rgb:
                rgb.close()
                rgb = warped
        content, (width, height), encode_scale = _encode(rgb, options)
        rgb.close()
        total_scale = encode_scale if quad is not None else pre_scale * encode_scale
        payload = ImagePayload(content, options.target_format, width, height)
        space = CanonicalCoordinateSpace(
            width=width,
            height=height,
            rotation_applied_degrees=rotation,
            cropped=quad is not None,
            dewarped=quad is not None and rect is None,
            crop_quad=quad,
            scale_factor=total_scale,
        )
        return PreprocessResult(payload, space, round((perf_counter() - start) * 1000))
