"""SQLite metadata and account-scoped, normalized photos."""

from __future__ import annotations

import hashlib
import logging
import os
import sqlite3
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
from threading import RLock
from uuid import uuid4

import pillow_heif
from PIL import Image, ImageOps

from paper_eraser.adapters.preprocessing.image_probe import (
    probe_heic_primary_transform,
    probe_image_dimensions,
)
from paper_eraser.domain.enums import ErrorCode, ImageFormat
from paper_eraser.domain.errors import (
    ConfigurationError,
    InvalidImageError,
    InvalidMistakeRequestError,
    MistakeConflictError,
    MistakeNotFoundError,
    MistakeQuotaExceededError,
)
from paper_eraser.domain.mistakes import (
    MAX_CUSTOM_CATEGORIES_PER_USER,
    MAX_CUSTOM_TAGS_PER_USER,
    MAX_MISTAKE_COUNT,
    PRESET_MISTAKE_CATEGORIES,
    PRESET_MISTAKE_TAGS,
    MistakeFields,
    MistakeList,
    MistakeMeta,
    MistakeQuery,
    MistakeRecord,
    MistakeUpdatePatch,
    validate_mistake_id,
)
from paper_eraser.domain.models import ClientUploadConstraints, ImagePayload

pillow_heif.register_heif_opener()
_MAX_PIXELS = 40_000_000
logger = logging.getLogger(__name__)
_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS mistakes (
    id               TEXT PRIMARY KEY,
    owner_user_id    TEXT NOT NULL,
    title            TEXT NOT NULL DEFAULT '',
    category         TEXT NOT NULL,
    practice_count   INTEGER NOT NULL DEFAULT 0,
    correct_count    INTEGER NOT NULL DEFAULT 0,
    image_rel_path   TEXT NOT NULL,
    image_format     TEXT NOT NULL CHECK (image_format IN ('jpeg', 'png')),
    width            INTEGER NOT NULL CHECK (width > 0),
    height           INTEGER NOT NULL CHECK (height > 0),
    file_size_bytes  INTEGER NOT NULL CHECK (file_size_bytes > 0),
    created_at       INTEGER NOT NULL,
    updated_at       INTEGER NOT NULL,
    deleted_at       INTEGER,
    CHECK (correct_count >= 0 AND practice_count >= correct_count AND practice_count <= {MAX_MISTAKE_COUNT})
);

CREATE TABLE IF NOT EXISTS mistake_tags (
    mistake_id TEXT NOT NULL REFERENCES mistakes(id) ON DELETE CASCADE,
    tag        TEXT NOT NULL,
    PRIMARY KEY (mistake_id, tag)
);

CREATE TABLE IF NOT EXISTS user_categories (
    owner_user_id TEXT NOT NULL,
    name          TEXT NOT NULL,
    created_at    INTEGER NOT NULL,
    PRIMARY KEY (owner_user_id, name)
);

CREATE TABLE IF NOT EXISTS user_tags (
    owner_user_id TEXT NOT NULL,
    name          TEXT NOT NULL,
    created_at    INTEGER NOT NULL,
    PRIMARY KEY (owner_user_id, name)
);

CREATE INDEX IF NOT EXISTS idx_mistakes_owner_active
    ON mistakes(owner_user_id, deleted_at, created_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_mistakes_owner_category
    ON mistakes(owner_user_id, deleted_at, category);
CREATE INDEX IF NOT EXISTS idx_mistake_tags_tag
    ON mistake_tags(tag, mistake_id);
"""


def _resolve_safe_media_path(media_root: Path, image_rel_path: str) -> Path:
    root = media_root.resolve()
    relative = Path(image_rel_path)
    if relative.is_absolute() or ".." in relative.parts or len(relative.parts) != 2:
        raise ConfigurationError("Invalid mistake media path.")
    candidate = root / relative
    resolved = candidate.resolve()
    if not resolved.is_relative_to(root) or candidate != resolved:
        raise ConfigurationError("Unsafe mistake media path.")
    return resolved


def _relative_path(owner: str, mistake_id: str, fmt: ImageFormat) -> str:
    directory = hashlib.sha256(owner.encode("utf-8")).hexdigest()[:24]
    suffix = "png" if fmt == ImageFormat.PNG else "jpg"
    return f"{directory}/{mistake_id}.{suffix}"


def _normalize(content: bytes, constraints: ClientUploadConstraints, edge: int) -> ImagePayload:
    if len(content) > constraints.max_upload_bytes:
        raise InvalidImageError("Upload too large.", code=ErrorCode.IMAGE_TOO_LARGE)
    formats = [
        "HEIF" if fmt == ImageFormat.HEIC else fmt.value.upper()
        for fmt in constraints.accepted_input_formats
    ]
    try:
        # Restrict Pillow's signature-based dispatch to the accepted input plugins.
        with Image.open(BytesIO(content), formats=formats) as source:
            fmt = (
                ImageFormat.HEIC
                if source.format == "HEIF"
                else ImageFormat(str(source.format).lower())
            )
            size = probe_image_dimensions(content, fmt)
            if size is None and fmt != ImageFormat.HEIC:
                raise InvalidImageError("Invalid image header.")
            if (
                size and size[0] * size[1] > _MAX_PIXELS
            ) or source.width * source.height > _MAX_PIXELS:
                raise InvalidImageError("Too many pixels.", code=ErrorCode.IMAGE_TOO_LARGE)
            if (
                fmt == ImageFormat.HEIC
                and probe_heic_primary_transform(content) is None
                and (orientation := source.info.get("original_orientation"))
            ):
                source.getexif()[274] = orientation
            ImageOps.exif_transpose(source, in_place=True)
            source.thumbnail((edge, edge), Image.Resampling.LANCZOS)
            if source.has_transparency_data:
                rgba = source.convert("RGBA")
                rgb = Image.new("RGB", source.size, "white")
                rgb.paste(rgba, mask=rgba.getchannel("A"))
            else:
                rgb = source.convert("RGB")
            rgb.info.clear()
            buf = BytesIO()
            if fmt == ImageFormat.PNG:
                rgb.save(buf, "PNG")
                if buf.tell() <= constraints.max_upload_bytes:
                    return ImagePayload(buf.getvalue(), ImageFormat.PNG, *rgb.size)
                buf = BytesIO()
            rgb.save(buf, "JPEG", quality=90)
            return ImagePayload(buf.getvalue(), ImageFormat.JPEG, *rgb.size)
    except Image.DecompressionBombError as exc:
        raise InvalidImageError("Too many pixels.", code=ErrorCode.IMAGE_TOO_LARGE) from exc
    except (OSError, ValueError, SyntaxError, EOFError, IndexError, OverflowError) as exc:
        raise InvalidImageError("Unreadable mistake image.") from exc


class SqliteMistakeStore:
    def __init__(
        self,
        db_path: Path | str,
        media_dir: Path | str,
        *,
        constraints: ClientUploadConstraints | None = None,
        max_long_edge_px: int = 2400,
        max_items_per_user: int = 500,
        max_media_total_bytes: int = 1024**3,
        max_pdf_items: int = 50,
        max_custom_categories_per_user: int = MAX_CUSTOM_CATEGORIES_PER_USER,
        max_custom_tags_per_user: int = MAX_CUSTOM_TAGS_PER_USER,
    ) -> None:
        if not str(db_path).strip() or not str(media_dir).strip() or max_long_edge_px < 1:
            raise ConfigurationError("Invalid mistake storage settings.")
        if str(db_path) != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._root = Path(media_dir).resolve()
        self._root.mkdir(parents=True, exist_ok=True)
        self._constraints = constraints or ClientUploadConstraints()
        self._edge = max_long_edge_px
        self._max_categories = max_custom_categories_per_user
        self._max_tags = max_custom_tags_per_user
        self._max_items = max_items_per_user
        self._max_bytes = max_media_total_bytes
        self._max_pdf_items = max_pdf_items
        self._lock = RLock()
        self._db = sqlite3.connect(db_path, isolation_level=None, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        try:
            self._db.executescript(
                """
                PRAGMA busy_timeout = 5000;
                PRAGMA journal_mode = WAL;
                PRAGMA synchronous = NORMAL;
                PRAGMA foreign_keys = ON;
            """
                + _SCHEMA
            )
            self.sweep_pending_deletes()
        except BaseException:
            self._db.close()
            raise

    def close(self) -> None:
        with self._lock:
            self._db.close()

    @contextmanager
    def _transaction(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        with self._lock, self._db:
            self._db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield self._db

    def _save_labels(self, owner: str, key: str, fields: MistakeFields, now: int) -> None:
        for table, names, presets, limit in (
            (
                "user_categories",
                (fields.category,),
                PRESET_MISTAKE_CATEGORIES,
                self._max_categories,
            ),
            ("user_tags", fields.tags, PRESET_MISTAKE_TAGS, self._max_tags),
        ):
            inserted = self._db.executemany(
                f"INSERT OR IGNORE INTO {table} VALUES (?, ?, ?)",
                [(owner, name, now) for name in names if name not in presets],
            )
            # The enclosing write transaction rolls back the entire batch on overflow.
            if inserted.rowcount > 0:
                count = self._db.execute(
                    f"SELECT COUNT(*) FROM {table} WHERE owner_user_id = ?", (owner,)
                ).fetchone()[0]
                if count > limit:
                    raise MistakeQuotaExceededError("Custom category or tag limit reached.")
        self._db.execute("DELETE FROM mistake_tags WHERE mistake_id = ?", (key,))
        self._db.executemany(
            "INSERT INTO mistake_tags VALUES (?, ?)", [(key, t) for t in fields.tags]
        )

    def get_meta(self, owner_user_id: str) -> MistakeMeta:
        with self._transaction() as db:

            def names(table: str) -> tuple[str, ...]:
                return tuple(
                    r[0]
                    for r in db.execute(
                        f"SELECT name FROM {table} WHERE owner_user_id = ? ORDER BY created_at, rowid",
                        (owner_user_id,),
                    )
                )

            return MistakeMeta(
                PRESET_MISTAKE_CATEGORIES + names("user_categories"),
                PRESET_MISTAKE_TAGS + names("user_tags"),
                self._max_pdf_items,
            )

    def create(
        self, owner_user_id: str, image_bytes: bytes, fields: MistakeFields
    ) -> MistakeRecord:
        fields = fields.normalized()
        image = _normalize(image_bytes, self._constraints, self._edge)
        key = uuid4().hex
        rel = _relative_path(owner_user_id, key, image.image_format)
        target = _resolve_safe_media_path(self._root, rel)
        temp = _resolve_safe_media_path(self._root, str(Path(rel).with_suffix(".tmp")))
        written: Path | None = None
        try:
            with self._transaction(write=True) as db:
                count = db.execute(
                    "SELECT COUNT(*) FROM mistakes WHERE owner_user_id = ?", (owner_user_id,)
                ).fetchone()[0]
                if count >= self._max_items:
                    raise MistakeQuotaExceededError("Account item limit reached.")
                used = db.execute(
                    "SELECT COALESCE(SUM(file_size_bytes), 0) FROM mistakes"
                ).fetchone()[0]
                if used + image.size_bytes > self._max_bytes:
                    raise MistakeQuotaExceededError("Mistake media storage limit reached.")
                now = int(time.time())
                db.execute(
                    """INSERT INTO mistakes
                    (id, owner_user_id, title, category, practice_count, correct_count,
                     image_rel_path, image_format, width, height, file_size_bytes, created_at, updated_at)
                     VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        key,
                        owner_user_id,
                        fields.title,
                        fields.category,
                        fields.practice_count,
                        fields.correct_count,
                        rel,
                        image.image_format,
                        image.width,
                        image.height,
                        image.size_bytes,
                        now,
                        now,
                    ),
                )
                self._save_labels(owner_user_id, key, fields, now)
                target.parent.mkdir(exist_ok=True)
                with temp.open("xb") as out:
                    written = temp
                    out.write(image.content)
                os.replace(temp, target)
                written = target
                return self.get(owner_user_id, key)
        except BaseException:
            if written is not None:
                _resolve_safe_media_path(self._root, str(written.relative_to(self._root))).unlink(
                    missing_ok=True
                )
            raise

    def _record(self, row: sqlite3.Row) -> MistakeRecord:
        tags = tuple(
            r[0]
            for r in self._db.execute(
                "SELECT tag FROM mistake_tags WHERE mistake_id = ? ORDER BY rowid", (row["id"],)
            )
        )
        return MistakeRecord(
            row["id"],
            row["owner_user_id"],
            row["title"],
            row["category"],
            tags,
            row["practice_count"],
            row["correct_count"],
            row["image_rel_path"],
            ImageFormat(row["image_format"]),
            row["width"],
            row["height"],
            row["file_size_bytes"],
            row["created_at"],
            row["updated_at"],
            row["deleted_at"],
        )

    def get(self, owner_user_id: str, mistake_id: str) -> MistakeRecord:
        validate_mistake_id(mistake_id)
        with self._lock:
            row = self._db.execute(
                "SELECT * FROM mistakes WHERE owner_user_id = ? AND id = ?",
                (owner_user_id, mistake_id),
            ).fetchone()
            if row is None:
                raise MistakeNotFoundError()
            return self._record(row)

    def _image_path(self, record: MistakeRecord) -> Path:
        if record.image_rel_path != _relative_path(
            record.owner_user_id, record.id, record.image_format
        ):
            raise ConfigurationError("Unexpected mistake image location.")
        return _resolve_safe_media_path(self._root, record.image_rel_path)

    def read_image(self, owner_user_id: str, mistake_id: str) -> ImagePayload:
        with self._lock:
            record = self.get(owner_user_id, mistake_id)
            try:
                content = self._image_path(record).read_bytes()
            except FileNotFoundError as exc:
                raise MistakeNotFoundError() from exc
            return ImagePayload(content, record.image_format, record.width, record.height)

    def list_mistakes(self, owner_user_id: str, query: MistakeQuery | None = None) -> MistakeList:
        q = (query or MistakeQuery()).normalized()
        where = [
            "m.owner_user_id = ?",
            "m.deleted_at IS NOT NULL" if q.trashed else "m.deleted_at IS NULL",
        ]
        args: list[str | int] = [owner_user_id]
        for expression, value in (
            ("m.category = ?", q.category),
            ("m.practice_count >= ?", q.min_practice_count),
            ("m.practice_count <= ?", q.max_practice_count),
            ("m.correct_count >= ?", q.min_correct_count),
            ("m.correct_count <= ?", q.max_correct_count),
        ):
            if value is not None:
                where.append(expression)
                args.append(value)
        for tag in q.tags:
            where.append(
                "EXISTS (SELECT 1 FROM mistake_tags t WHERE t.mistake_id = m.id AND t.tag = ?)"
            )
            args.append(tag)
        clause = " FROM mistakes m WHERE " + " AND ".join(where)
        order = "deleted_at" if q.trashed else "created_at"
        with self._transaction() as db:
            total = db.execute("SELECT COUNT(*)" + clause, args).fetchone()[0]
            rows = db.execute(
                "SELECT m.*" + clause + f" ORDER BY m.{order} DESC, m.id DESC LIMIT ? OFFSET ?",
                (*args, q.limit, q.offset),
            )
            return MistakeList(tuple(self._record(row) for row in rows), total, q.trashed)

    def update(
        self, owner_user_id: str, mistake_id: str, patch: MistakeUpdatePatch
    ) -> MistakeRecord:
        with self._transaction(write=True) as db:
            old = self.get(owner_user_id, mistake_id)
            if old.deleted_at_epoch_s is not None:
                raise MistakeConflictError("Restore the mistake before editing.")
            fields = patch.apply(old)
            now = int(time.time())
            db.execute(
                """UPDATE mistakes SET title=?, category=?, practice_count=?, correct_count=?, updated_at=?
                          WHERE owner_user_id=? AND id=?""",
                (
                    fields.title,
                    fields.category,
                    fields.practice_count,
                    fields.correct_count,
                    now,
                    owner_user_id,
                    mistake_id,
                ),
            )
            self._save_labels(owner_user_id, mistake_id, fields, now)
            return self.get(owner_user_id, mistake_id)

    def _set_trashed(self, owner: str, key: str, trashed: bool) -> MistakeRecord:
        with self._transaction(write=True) as db:
            old = self.get(owner, key)
            if (old.deleted_at_epoch_s is not None) == trashed:
                return old
            now = int(time.time())
            db.execute(
                "UPDATE mistakes SET deleted_at=?, updated_at=? WHERE owner_user_id=? AND id=?",
                (now if trashed else None, now, owner, key),
            )
            return self.get(owner, key)

    def trash(self, owner_user_id: str, mistake_id: str) -> MistakeRecord:
        return self._set_trashed(owner_user_id, mistake_id, True)

    def restore(self, owner_user_id: str, mistake_id: str) -> MistakeRecord:
        return self._set_trashed(owner_user_id, mistake_id, False)

    def sweep_pending_deletes(self) -> None:
        """Serialize with writers and recover moves interrupted before SQLite commit."""
        with self._transaction(write=True) as db:
            directory = self._root / "_pending_delete"
            if directory.is_symlink():
                raise ConfigurationError("Unsafe mistake quarantine directory.")
            directory.mkdir(exist_ok=True)
            for pending in directory.iterdir():
                try:
                    if pending.is_symlink() or not pending.is_file():
                        continue
                    key = pending.stem.rpartition("-")[0]
                    row = db.execute("SELECT * FROM mistakes WHERE id = ?", (key,)).fetchone()
                    if row is not None:
                        original = self._image_path(self._record(row))
                        if not original.exists():
                            os.replace(pending, original)
                            continue
                    pending.unlink(missing_ok=True)
                except OSError:
                    logger.warning("Could not reconcile a pending mistake deletion.", exc_info=True)

    def delete_permanently(self, owner_user_id: str, mistake_id: str) -> None:
        pending: Path | None = None
        with self._lock:
            try:
                with self._transaction(write=True) as db:
                    record = self.get(owner_user_id, mistake_id)
                    if record.deleted_at_epoch_s is None:
                        raise MistakeConflictError("Move the mistake to trash before deleting.")
                    original = self._image_path(record)
                    if original.exists():
                        target = _resolve_safe_media_path(
                            self._root,
                            f"_pending_delete/{mistake_id}-{uuid4().hex}{original.suffix}",
                        )
                        os.replace(original, target)
                        pending = target
                    deleted = db.execute(
                        "DELETE FROM mistakes WHERE id=? AND owner_user_id=? AND deleted_at IS NOT NULL",
                        (mistake_id, owner_user_id),
                    )
                    if deleted.rowcount != 1:
                        raise MistakeConflictError("Mistake could not be deleted.")
            except BaseException:
                if pending is not None:
                    os.replace(pending, original)
                raise
            if pending is not None:
                try:
                    pending.unlink(missing_ok=True)
                except OSError:
                    logger.warning("Could not remove quarantined mistake image.", exc_info=True)

    def get_many_active_in_order(
        self, owner_user_id: str, mistake_ids: Sequence[str]
    ) -> tuple[MistakeRecord, ...]:
        if isinstance(mistake_ids, str) or not 1 <= len(mistake_ids) <= self._max_pdf_items:
            raise InvalidMistakeRequestError("Invalid number of selected mistakes.")
        with self._transaction():
            records = tuple(self.get(owner_user_id, key) for key in mistake_ids)
            if any(item.deleted_at_epoch_s is not None for item in records):
                raise MistakeConflictError("Cannot export trashed mistakes.")
            return records
