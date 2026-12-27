"""Stdlib-only binary image header probe for format & pixel dimension inspection."""

from __future__ import annotations

import struct

from paper_eraser.domain.enums import ImageFormat

_JPEG_SOF_MARKERS = {
    0xC0,
    0xC1,
    0xC2,
    0xC3,
    0xC5,
    0xC6,
    0xC7,
    0xC9,
    0xCA,
    0xCB,
    0xCD,
    0xCE,
    0xCF,
}


def probe_image_dimensions(content: bytes, image_format: ImageFormat) -> tuple[int, int] | None:
    """Return ``(width, height)`` parsed from image headers, or ``None`` if unavailable."""
    if image_format is ImageFormat.PNG:
        return _probe_png(content)
    if image_format is ImageFormat.JPEG:
        return _probe_jpeg(content)
    if image_format is ImageFormat.BMP:
        return _probe_bmp(content)
    if image_format is ImageFormat.WEBP:
        return _probe_webp(content)
    if image_format is ImageFormat.HEIC:
        return _probe_heic(content)
    return None


def _probe_png(content: bytes) -> tuple[int, int] | None:
    if len(content) < 24 or not content.startswith(b"\x89PNG\r\n\x1a\n"):
        return None
    if content[12:16] != b"IHDR":
        return None
    width, height = struct.unpack(">II", content[16:24])
    return (width, height) if width > 0 and height > 0 else None


def _probe_bmp(content: bytes) -> tuple[int, int] | None:
    if len(content) < 22 or not content.startswith(b"BM"):
        return None
    header_size = struct.unpack("<I", content[14:18])[0]
    if header_size == 12:
        width, height = struct.unpack("<HH", content[18:22])
        return (width, height) if width > 0 and height > 0 else None
    if len(content) < 26:
        return None
    raw_width, raw_height = struct.unpack("<ii", content[18:26])
    width, height = raw_width, abs(raw_height)
    return (width, height) if width > 0 and height > 0 else None


def _probe_webp(content: bytes) -> tuple[int, int] | None:
    if len(content) < 30 or not content.startswith(b"RIFF") or content[8:12] != b"WEBP":
        return None
    chunk = content[12:16]
    if chunk == b"VP8X":
        width = int.from_bytes(content[24:27], "little") + 1
        height = int.from_bytes(content[27:30], "little") + 1
        return (width, height) if width > 0 and height > 0 else None
    if chunk == b"VP8 " and content[23:26] == b"\x9d\x01\x2a":
        width = int.from_bytes(content[26:28], "little") & 0x3FFF
        height = int.from_bytes(content[28:30], "little") & 0x3FFF
        return (width, height) if width > 0 and height > 0 else None
    if chunk == b"VP8L" and content[20] == 0x2F:
        packed = int.from_bytes(content[21:25], "little")
        width = (packed & 0x3FFF) + 1
        height = ((packed >> 14) & 0x3FFF) + 1
        return (width, height) if width > 0 and height > 0 else None
    return None


def _probe_jpeg(content: bytes) -> tuple[int, int] | None:
    if len(content) < 4 or not content.startswith(b"\xff\xd8"):
        return None
    pos = 2
    limit = len(content)
    while pos < limit:
        while pos < limit and content[pos] != 0xFF:
            pos += 1
        while pos < limit and content[pos] == 0xFF:
            pos += 1
        if pos >= limit:
            return None
        marker = content[pos]
        pos += 1
        if marker in {0x00, 0x01} or 0xD0 <= marker <= 0xD8:
            continue
        if marker in {0xD9, 0xDA}:
            return None
        if pos + 2 > limit:
            return None
        seg_len = struct.unpack(">H", content[pos : pos + 2])[0]
        if seg_len < 2 or pos + seg_len > limit:
            return None
        if marker in _JPEG_SOF_MARKERS:
            if seg_len < 7:
                return None
            height, width = struct.unpack(">HH", content[pos + 3 : pos + 7])
            return (width, height) if width > 0 and height > 0 else None
        pos += seg_len
    return None


def _probe_heic(content: bytes) -> tuple[int, int] | None:
    if len(content) < 16 or content[4:8] != b"ftyp":
        return None
    idx = content.find(b"ispe")
    while idx != -1:
        if idx >= 4 and idx + 16 <= len(content):
            box_size = int.from_bytes(content[idx - 4 : idx], "big")
            if box_size == 20:
                width, height = struct.unpack(">II", content[idx + 8 : idx + 16])
                if width > 0 and height > 0:
                    return (width, height)
        idx = content.find(b"ispe", idx + 4)
    return None
