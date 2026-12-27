"""Stdlib-only binary image header probe for format & pixel dimension inspection."""

from __future__ import annotations

import struct
from collections.abc import Iterator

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


def _iter_isobmff_boxes(data: bytes, start: int, end: int) -> Iterator[tuple[bytes, int, int]]:
    pos = start
    while pos + 8 <= end:
        size, btype = struct.unpack(">I4s", data[pos : pos + 8])
        hdr = 8
        if size == 1 and pos + 16 <= end:
            size = struct.unpack(">Q", data[pos + 8 : pos + 16])[0]
            hdr = 16
        elif size == 0:
            size = end - pos
        if size < hdr or pos + size > end:
            break
        yield btype, pos + hdr, pos + size
        pos += size


def _parse_heif_primary_properties(content: bytes) -> tuple[int, list[tuple[bytes, bytes]], list[int]]:
    if len(content) < 16 or content[4:8] != b"ftyp":
        return 0, [], []
    meta_range: tuple[int, int] | None = None
    for btype, start, end in _iter_isobmff_boxes(content, 0, len(content)):
        if btype == b"meta" and start + 4 <= end:
            meta_range = (start + 4, end)
            break
    if meta_range is None:
        return 0, [], []

    primary_item_id = 0
    properties: list[tuple[bytes, bytes]] = []
    associations: dict[int, list[int]] = {}

    for sb, ss, se in _iter_isobmff_boxes(content, meta_range[0], meta_range[1]):
        if sb == b"pitm" and ss + 6 <= se:
            version = content[ss]
            if version == 0:
                primary_item_id = struct.unpack(">H", content[ss + 4 : ss + 6])[0]
            elif ss + 8 <= se:
                primary_item_id = struct.unpack(">I", content[ss + 4 : ss + 8])[0]
        elif sb == b"iprp":
            for ib, is_, ie in _iter_isobmff_boxes(content, ss, se):
                if ib == b"ipco":
                    for pb, ps, pe in _iter_isobmff_boxes(content, is_, ie):
                        properties.append((pb, content[ps:pe]))
                elif ib == b"ipma" and is_ + 8 <= ie:
                    associations = _parse_ipma(content[is_:ie])

    return primary_item_id, properties, associations.get(primary_item_id, [])


def _parse_ipma(data: bytes) -> dict[int, list[int]]:
    version = data[0]
    flags = int.from_bytes(data[1:4], "big")
    entry_count = struct.unpack(">I", data[4:8])[0]
    pos = 8
    id_fmt = ">I" if version >= 1 else ">H"
    id_size = 4 if version >= 1 else 2
    idx_size = 2 if (flags & 1) else 1
    result: dict[int, list[int]] = {}
    for _ in range(entry_count):
        if pos + id_size + 1 > len(data):
            break
        item_id = struct.unpack(id_fmt, data[pos : pos + id_size])[0]
        pos += id_size
        assoc_count = data[pos]
        pos += 1
        indices: list[int] = []
        for _ in range(assoc_count):
            if pos + idx_size > len(data):
                return result
            raw_idx = int.from_bytes(data[pos : pos + idx_size], "big")
            prop_idx = raw_idx & (0x7FFF if idx_size == 2 else 0x7F)
            if prop_idx > 0:
                indices.append(prop_idx)
            pos += idx_size
        result[item_id] = indices
    return result


def probe_heic_primary_transform(content: bytes) -> tuple[int, bool] | None:
    """Return ``(clockwise_irot_degrees, has_imir)`` for the primary HEIC item, if any."""
    primary_id, properties, prop_indices = _parse_heif_primary_properties(content)
    if primary_id == 0 or not properties or not prop_indices:
        return None
    irot_cw: int | None = None
    has_imir = False
    for idx in prop_indices:
        if 1 <= idx <= len(properties):
            ptype, payload = properties[idx - 1]
            if ptype == b"irot" and len(payload) >= 1:
                ccw_quarters = payload[0] & 0x03
                irot_cw = (360 - ccw_quarters * 90) % 360
            elif ptype == b"imir":
                has_imir = True
    if irot_cw is None and not has_imir:
        return None
    return (0 if irot_cw is None else irot_cw, has_imir)


def _probe_heic(content: bytes) -> tuple[int, int] | None:
    if len(content) < 16 or content[4:8] != b"ftyp":
        return None
    primary_id, properties, prop_indices = _parse_heif_primary_properties(content)
    if primary_id != 0 and properties and prop_indices:
        width_height: tuple[int, int] | None = None
        irot_cw = 0
        for idx in prop_indices:
            if 1 <= idx <= len(properties):
                ptype, payload = properties[idx - 1]
                if ptype == b"ispe" and len(payload) >= 12:
                    w, h = struct.unpack(">II", payload[4:12])
                    if w > 0 and h > 0:
                        width_height = (w, h)
                elif ptype == b"irot" and len(payload) >= 1:
                    irot_cw = (360 - (payload[0] & 0x03) * 90) % 360
        if width_height is not None:
            return (width_height[1], width_height[0]) if irot_cw in {90, 270} else width_height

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
