"""Offline SQLite and real image codec tests, isolated per test."""

import hashlib
import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PIL import Image

from paper_eraser.adapters.mistakes.sqlite_store import SqliteMistakeStore, _resolve_safe_media_path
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
    PRESET_MISTAKE_CATEGORIES,
    PRESET_MISTAKE_TAGS,
    MistakeFields,
    MistakeQuery,
    MistakeUpdatePatch,
)
from paper_eraser.domain.models import ClientUploadConstraints
from paper_eraser.ports.mistake_store import MistakeStore


def photo(fmt: str = "PNG") -> bytes:
    out = BytesIO()
    image = Image.new("RGB", (120, 60), "red")
    if fmt == "PNG":
        image.putalpha(0)
    if fmt == "JPEG":
        exif = Image.Exif()
        exif[274] = 6
        image.save(out, fmt, exif=exif)
    else:
        image.save(out, fmt)
    return out.getvalue()


class TestMistakeStore(unittest.TestCase):
    def setUp(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.media = self.root / "media"
        self.db = self.root / "book.db"
        self.store: MistakeStore = SqliteMistakeStore(self.db, self.media, max_long_edge_px=80)
        self.addCleanup(self.store.close)
        self.data = photo()
        self.fields = MistakeFields("数学", "试题", ("甲", "乙"), 3, 2)

    def test_formats_exif_dimensions_and_alpha(self) -> None:
        for fmt in ("PNG", "JPEG", "WEBP", "BMP", "HEIF"):
            with self.subTest(fmt=fmt):
                item = self.store.create("a", photo(fmt), self.fields)
                image = self.store.read_image("a", item.id)
                self.assertEqual(item.file_size_bytes, len(image.content))
                self.assertEqual(
                    item.image_format, ImageFormat.PNG if fmt == "PNG" else ImageFormat.JPEG
                )
                with Image.open(BytesIO(image.content)) as decoded:
                    self.assertEqual(decoded.format, item.image_format.value.upper())
                    self.assertEqual(decoded.size, (item.width, item.height))
                    self.assertEqual(decoded.size, (40, 80) if fmt == "JPEG" else (80, 40))
                    self.assertEqual(decoded.mode, "RGB")
                    if fmt == "PNG":
                        self.assertEqual(decoded.getpixel((0, 0)), (255, 255, 255))

    def test_bad_image_and_limits(self) -> None:
        for data in (b"", b"irrelevant", self.data[:30], photo("GIF")):
            with self.assertRaises(InvalidImageError):
                self.store.create("a", data, self.fields)
        limited = SqliteMistakeStore(
            ":memory:", self.media, constraints=ClientUploadConstraints(max_upload_bytes=10)
        )
        self.addCleanup(limited.close)
        with self.assertRaises(InvalidImageError) as exc:
            limited.create("a", self.data, self.fields)
        self.assertEqual(exc.exception.code, ErrorCode.IMAGE_TOO_LARGE)
        with patch("paper_eraser.adapters.mistakes.sqlite_store._MAX_PIXELS", 7199):
            with self.assertRaises(InvalidImageError) as exc:
                self.store.create("a", self.data, self.fields)
            self.assertEqual(exc.exception.code, ErrorCode.IMAGE_TOO_LARGE)
        self.assertEqual(list(self.media.iterdir()), [self.media / "_pending_delete"])

    def test_catalogs_persist_and_patch_preserves_unspecified_fields(self) -> None:
        item = self.store.create(
            "a", self.data, MistakeFields(" 编程 ", " A ", (" 丙 ", "甲", "丙", "难题"))
        )
        self.assertEqual(
            (item.title, item.category, item.tags), ("A", "编程", ("丙", "甲", "难题"))
        )
        changed = self.store.update(
            "a", item.id, MistakeUpdatePatch(category="美术", tags=("丁", "甲"), practice_count=2)
        )
        self.assertEqual(
            (changed.title, changed.tags, changed.practice_count), ("A", ("丁", "甲"), 2)
        )
        other = SqliteMistakeStore(self.db, self.media)
        self.addCleanup(other.close)
        self.assertEqual(other.get("a", item.id), changed)
        self.assertEqual(
            other.get_meta("a").categories, PRESET_MISTAKE_CATEGORIES + ("编程", "美术")
        )
        self.assertEqual(other.get_meta("a").tags, PRESET_MISTAKE_TAGS + ("丙", "甲", "丁"))
        self.assertEqual(other.get_meta("b").categories, PRESET_MISTAKE_CATEGORIES)
        self.assertEqual(other.get_meta("b").tags, PRESET_MISTAKE_TAGS)
        cleared = other.update(
            "a", item.id, MistakeUpdatePatch(title="", tags=(), practice_count=0)
        )
        self.assertEqual((cleared.title, cleared.tags, cleared.practice_count), ("", (), 0))

    def test_invalid_metadata_and_merged_counts(self) -> None:
        for fields in (
            MistakeFields(" "),
            MistakeFields("a" * 33),
            MistakeFields("a", "x" * 121),
            MistakeFields("a", tags=(" ",)),
            MistakeFields("a", tags=("a" * 25,)),
            MistakeFields("a", tags=tuple(map(str, range(11)))),
            MistakeFields("a", practice_count=-1),
            MistakeFields("a", correct_count=1),
            MistakeFields("a", correct_count=-1),
            MistakeFields("a", practice_count=2**64),
        ):
            with self.assertRaises(InvalidMistakeRequestError):
                self.store.create("a", self.data, fields)
        item = self.store.create("a", self.data, self.fields)
        for change in (MistakeUpdatePatch(practice_count=1), MistakeUpdatePatch(correct_count=4)):
            with self.assertRaises(InvalidMistakeRequestError):
                self.store.update("a", item.id, change)
        self.assertEqual(self.store.get("a", item.id), item)
        db = sqlite3.connect(self.db)
        self.addCleanup(db.close)
        with self.assertRaises(sqlite3.IntegrityError):
            db.execute("UPDATE mistakes SET correct_count=4")

    def test_filters_in_both_lists(self) -> None:
        q = MistakeQuery(
            category=" 数学 ",
            tags=("乙", "甲", "乙"),
            min_practice_count=3,
            max_practice_count=3,
            min_correct_count=2,
            max_correct_count=2,
        )
        self.store.create("b", self.data, self.fields)
        records = [
            self.store.create("a", self.data, f)
            for f in (
                self.fields,
                replace(self.fields, category="英语"),
                replace(self.fields, tags=("甲",)),
                replace(self.fields, tags=("乙",)),
                replace(self.fields, practice_count=2),
                replace(self.fields, practice_count=4),
                replace(self.fields, correct_count=1),
                replace(self.fields, correct_count=3),
            )
        ]
        self.assertEqual(self.store.list_mistakes("a", q).items, (records[0],))
        with patch("time.time", return_value=12345):
            trashed = [self.store.trash("a", r.id) for r in records]
        self.assertEqual(self.store.list_mistakes("a", q).total, 0)
        self.assertEqual(self.store.list_mistakes("a").items, ())
        self.store.create("a", self.data, self.fields)
        result = self.store.list_mistakes("a", replace(q, trashed=True))
        self.assertEqual(result.items, (trashed[0],))
        self.assertEqual(result.items[0].deleted_at_epoch_s, 12345)
        self.assertEqual(self.store.list_mistakes("b", MistakeQuery(trashed=True)).total, 0)
        page = self.store.list_mistakes("a", MistakeQuery(trashed=True, limit=2, offset=1))
        self.assertEqual(page.total, len(records))
        self.assertEqual(
            [r.id for r in page.items], sorted((r.id for r in records), reverse=True)[1:3]
        )

    def test_invalid_filters(self) -> None:
        for q in (
            MistakeQuery(offset=-1),
            MistakeQuery(limit=201),
            MistakeQuery(limit=0),
            MistakeQuery(min_practice_count=-1),
            MistakeQuery(max_correct_count=-2),
            MistakeQuery(min_correct_count=3, max_correct_count=2),
            MistakeQuery(min_practice_count=3, max_practice_count=2),
        ):
            with self.assertRaises(InvalidMistakeRequestError):
                self.store.list_mistakes("a", q)

    def test_account_isolation_and_ordered_export(self) -> None:
        one, two, foreign = [
            self.store.create(owner, self.data, self.fields) for owner in ("a", "a", "b")
        ]
        for method in (
            self.store.get,
            self.store.trash,
            self.store.restore,
            self.store.read_image,
            self.store.delete_permanently,
        ):
            with self.assertRaises(MistakeNotFoundError):
                method("b", one.id)
        with self.assertRaises(MistakeNotFoundError):
            self.store.update("b", one.id, MistakeUpdatePatch(title="b"))
        export = self.store.get_many_active_in_order
        self.assertEqual(export("a", [two.id, one.id]), (two, one))
        for key in ("missing", foreign.id):
            with self.assertRaises(MistakeNotFoundError):
                export("a", [one.id, key])
        self.store.trash("a", two.id)
        with self.assertRaises(MistakeConflictError):
            export("a", [one.id, two.id])
        with self.assertRaises(MistakeNotFoundError):
            self.store.delete_permanently("b", two.id)

    def test_trash_restore_and_permanent_delete(self) -> None:
        item = self.store.create("a", self.data, self.fields)
        path = self.media / item.image_rel_path
        with self.assertRaises(MistakeConflictError):
            self.store.delete_permanently("a", item.id)
        with patch("time.time", return_value=100):
            trashed = self.store.trash("a", item.id)
        self.assertEqual(self.store.trash("a", item.id), trashed)
        with self.assertRaises(MistakeConflictError):
            self.store.update("a", item.id, MistakeUpdatePatch(title="b"))
        self.assertEqual(self.store.read_image("a", item.id).content, path.read_bytes())
        restored = self.store.restore("a", item.id)
        self.assertIsNone(restored.deleted_at_epoch_s)
        self.assertEqual(self.store.restore("a", item.id), restored)
        self.store.trash("a", item.id)
        self.store.delete_permanently("a", item.id)
        self.assertFalse(path.exists())
        with self.assertRaises(MistakeNotFoundError):
            self.store.read_image("a", item.id)
        db = sqlite3.connect(self.db)
        self.addCleanup(db.close)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM mistake_tags").fetchone()[0], 0)

    def test_path_guard_and_tampering(self) -> None:
        owner = "../../somewhere"
        item = self.store.create(owner, self.data, self.fields)
        prefix = hashlib.sha256(owner.encode()).hexdigest()[:24]
        self.assertEqual(item.image_rel_path, f"{prefix}/{item.id}.png")
        for rel in ("../book.db", str(self.db), "a/../../book.db"):
            with self.assertRaises(ConfigurationError):
                _resolve_safe_media_path(self.media, rel)
        with self.assertRaises(InvalidMistakeRequestError):
            self.store.get(owner, "../bad")
        self.store.trash(owner, item.id)
        path = self.media / item.image_rel_path
        path.unlink()
        path.symlink_to(self.db)
        with self.assertRaises(ConfigurationError):
            self.store.read_image(owner, item.id)
        with self.assertRaises(ConfigurationError):
            self.store.delete_permanently(owner, item.id)
        self.assertTrue(self.db.exists())
        self.assertEqual(self.store.list_mistakes(owner, MistakeQuery(trashed=True)).total, 1)

    def test_quotas_include_trash_and_all_users(self) -> None:
        item = self.store.create("a", self.data, self.fields)
        self.store.trash("a", item.id)
        store = SqliteMistakeStore(
            self.db,
            self.media,
            max_items_per_user=1,
            max_media_total_bytes=item.file_size_bytes,
            max_long_edge_px=80,
        )
        self.addCleanup(store.close)
        for owner in ("a", "b"):
            with self.assertRaises(MistakeQuotaExceededError):
                store.create(owner, self.data, self.fields)
        self.assertEqual(list(self.media.glob("*/*")), [self.media / item.image_rel_path])
        store.delete_permanently("a", item.id)
        self.assertEqual(
            store.create("b", self.data, self.fields).file_size_bytes, item.file_size_bytes
        )

    def test_concurrent_writes_respect_quota(self) -> None:
        store = SqliteMistakeStore(self.db, self.media, max_items_per_user=1)
        self.addCleanup(store.close)

        def attempt(_: int) -> bool:
            try:
                store.create("a", self.data, self.fields)
                return True
            except MistakeQuotaExceededError:
                return False

        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(sum(pool.map(attempt, range(6))), 1)
        self.assertEqual(len(list(self.media.glob("*/*"))), 1)

    def test_failed_writes_and_deletes_roll_back(self) -> None:
        with patch("os.replace", side_effect=OSError), self.assertRaises(OSError):
            self.store.create("a", self.data, self.fields)
        db = sqlite3.connect(self.db)
        self.addCleanup(db.close)
        db.execute(
            "CREATE TRIGGER fail BEFORE INSERT ON mistake_tags BEGIN SELECT RAISE(ABORT,'test'); END"
        )
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.create("a", self.data, self.fields)
        self.assertEqual(self.store.list_mistakes("a").total, 0)
        self.assertEqual(self.store.get_meta("a").tags, PRESET_MISTAKE_TAGS)
        self.assertEqual(list(self.media.glob("*/*")), [])
        db.execute("DROP TRIGGER fail")
        item = self.store.create("a", self.data, self.fields)
        trashed = self.store.trash("a", item.id)
        original = self.media / item.image_rel_path
        data = original.read_bytes()
        db.execute(
            "CREATE TRIGGER fail BEFORE DELETE ON mistakes BEGIN SELECT RAISE(ABORT,'test'); END"
        )
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.delete_permanently("a", item.id)
        self.assertEqual(self.store.get("a", item.id), trashed)
        self.assertEqual(original.read_bytes(), data)
        self.assertEqual(list((self.media / "_pending_delete").iterdir()), [])

        db.executescript("""
            DROP TRIGGER fail;
            CREATE TABLE dependent (
                id TEXT REFERENCES mistakes(id) DEFERRABLE INITIALLY DEFERRED
            );
            INSERT INTO dependent SELECT id FROM mistakes;
        """)
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.delete_permanently("a", item.id)
        self.assertEqual(self.store.get("a", item.id), trashed)
        self.assertEqual(original.read_bytes(), data)

    def test_pending_delete_retries_after_unlink_failure(self) -> None:
        item = self.store.create("a", self.data, self.fields)
        self.store.trash("a", item.id)
        pending = self.media / "_pending_delete"
        with (
            patch.object(Path, "unlink", side_effect=PermissionError),
            self.assertLogs("paper_eraser.adapters.mistakes.sqlite_store", level="WARNING"),
        ):
            self.store.delete_permanently("a", item.id)
            reopened = SqliteMistakeStore(self.db, self.media)
            self.addCleanup(reopened.close)
        self.assertFalse((self.media / item.image_rel_path).exists())
        with self.assertRaises(MistakeNotFoundError):
            reopened.get("a", item.id)
        self.assertEqual(len(list(pending.glob(f"{item.id}-*.png"))), 1)
        reopened.sweep_pending_deletes()
        self.assertEqual(list(pending.iterdir()), [])

    def test_startup_recovers_interrupted_move(self) -> None:
        item = self.store.create("a", self.data, self.fields)
        self.store.trash("a", item.id)
        path = self.media / item.image_rel_path
        data = path.read_bytes()
        path.rename(self.media / "_pending_delete" / f"{item.id}-{'a' * 32}.png")
        reopened = SqliteMistakeStore(self.db, self.media)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.read_image("a", item.id).content, data)

    def test_counts_fit_signed_int(self) -> None:
        maximum = 2_147_483_647
        fields = replace(self.fields, practice_count=maximum, correct_count=maximum)
        item = self.store.create("a", self.data, fields)
        query = MistakeQuery(
            min_practice_count=maximum,
            max_practice_count=maximum,
            min_correct_count=maximum,
            max_correct_count=maximum,
        )
        self.assertEqual(self.store.list_mistakes("a", query).items, (item,))
        with self.assertRaises(InvalidMistakeRequestError):
            self.store.create("a", self.data, replace(fields, practice_count=maximum + 1))
        db = sqlite3.connect(self.db)
        self.addCleanup(db.close)
        with self.assertRaises(sqlite3.IntegrityError):
            db.execute("UPDATE mistakes SET practice_count=?", (maximum + 1,))

    def test_custom_catalog_limits_are_atomic_and_per_owner(self) -> None:
        store = SqliteMistakeStore(
            self.db, self.media, max_custom_categories_per_user=1, max_custom_tags_per_user=2
        )
        self.addCleanup(store.close)
        fields = MistakeFields("奥数", tags=("甲", "难题"))
        item = store.create("a", self.data, fields)
        before = store.get_meta("a")
        with self.assertRaises(MistakeQuotaExceededError):
            store.update("a", item.id, MistakeUpdatePatch(tags=("乙", "丙")))
        self.assertEqual(store.get_meta("a"), before)
        self.assertEqual(store.get("a", item.id), item)
        store.update("a", item.id, MistakeUpdatePatch(tags=("甲", "乙", "难题")))
        for extra in (MistakeFields("编程"), MistakeFields("数学", tags=("丙",))):
            with self.assertRaises(MistakeQuotaExceededError):
                store.create("a", self.data, extra)
        with self.assertRaises(MistakeQuotaExceededError):
            store.update("a", item.id, MistakeUpdatePatch(category="编程"))
        self.assertEqual(store.list_mistakes("a").total, 1)
        store.create("a", self.data, fields)
        store.create("a", self.data, MistakeFields("数学", tags=("难题",)))
        store.create("b", self.data, MistakeFields("编程", tags=("丙",)))
        self.assertEqual(store.get_meta("a").tags, PRESET_MISTAKE_TAGS + ("甲", "乙"))
