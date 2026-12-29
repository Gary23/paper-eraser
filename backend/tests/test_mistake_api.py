"""Offline mistake API tests using real SQLite, sessions and image codecs."""

import asyncio
import json
import secrets
import subprocess
import sys
import threading
import time
import unittest
from collections.abc import AsyncIterator
from dataclasses import replace
from functools import partial
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest.mock import patch

import httpx
from PIL import Image
from starlette.types import Message, Receive, Scope, Send

from paper_eraser.adapters.auth.sqlite_store import SqliteAuthStore
from paper_eraser.adapters.mistakes.pdf_renderer import render_mistake_pdf
from paper_eraser.adapters.mistakes.sqlite_store import SqliteMistakeStore
from paper_eraser.api.app import create_app
from paper_eraser.api.routes import ROUTE_MISTAKES as BASE
from paper_eraser.config.settings import AppSettings, PreprocessSettings
from paper_eraser.domain.errors import ConfigurationError, InvalidMistakeRequestError
from paper_eraser.domain.mistakes import (
    PRESET_MISTAKE_CATEGORIES,
    PRESET_MISTAKE_TAGS,
    MistakeFields,
    MistakeRecord,
)

PDF = f"{BASE}/export-pdf"
META = f"{BASE}/meta"


async def chunks(data: bytes) -> AsyncIterator[bytes]:
    for start in range(0, len(data), 16384):
        yield data[start : start + 16384]


class TestMistakeSettings(unittest.TestCase):
    def test_api_factory_with_injected_adapters_requires_no_cv_packages(self) -> None:
        subprocess.run(
            [
                sys.executable,
                "-c",
                """
import sys
from unittest.mock import Mock
for package in ("cv2", "PIL", "pillow_heif", "numpy"):
    sys.modules[package] = None
from paper_eraser.api.app import create_app
from paper_eraser.adapters.preprocessing import NoopPreprocessor
from paper_eraser.config import AppSettings
from paper_eraser.ports.mistake_store import MistakeStore
create_app(AppSettings(), preprocessor=NoopPreprocessor(),
           auth_store=Mock(), mistake_store=Mock(spec=MistakeStore))
""",
            ],
            check=True,
        )

    def test_defaults_overrides_and_bounds(self) -> None:
        defaults = AppSettings.from_env({})
        self.assertEqual(defaults.mistake_db_path, "tmp/paper_eraser_mistakes.db")
        self.assertEqual(defaults.mistake_media_dir, "tmp/mistakes_media")
        self.assertEqual(defaults.mistake_max_items_per_user, 500)
        self.assertEqual(defaults.mistake_max_media_total_mb, 1024)
        self.assertEqual(defaults.mistake_pdf_max_items, 50)
        self.assertEqual(defaults.mistake_pdf_font_path, "")
        env = {
            "MISTAKE_DB_PATH": "book.db",
            "MISTAKE_MEDIA_DIR": "media",
            "MISTAKE_MAX_ITEMS_PER_USER": "10",
            "MISTAKE_MAX_MEDIA_TOTAL_MB": "32",
            "MISTAKE_PDF_MAX_ITEMS": "100",
            "MISTAKE_PDF_FONT_PATH": "/font.ttc",
        }
        settings = AppSettings.from_env(env)
        for key, value in env.items():
            self.assertEqual(str(getattr(settings, key.lower())), value)
        for key, value in (
            ("MISTAKE_DB_PATH", " "),
            ("MISTAKE_MEDIA_DIR", ""),
            ("MISTAKE_MAX_ITEMS_PER_USER", "9"),
            ("MISTAKE_MAX_MEDIA_TOTAL_MB", "31"),
            ("MISTAKE_PDF_MAX_ITEMS", "0"),
            ("MISTAKE_PDF_MAX_ITEMS", "101"),
            ("MISTAKE_PDF_MAX_ITEMS", "1.5"),
        ):
            with self.subTest(key=key, value=value), self.assertRaises(ConfigurationError):
                AppSettings.from_env({key: value})


class TestMistakeAPI(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.media = self.root / "media"
        self.settings = AppSettings(
            auth_jwt_secret=secrets.token_hex(32),
            gateway_access_token=secrets.token_hex(32),
            auth_db_path=":memory:",
            mistake_db_path=str(self.root / "book.db"),
            mistake_media_dir=str(self.media),
            mistake_pdf_max_items=2,
            mistake_max_items_per_user=10,
            preprocess=PreprocessSettings(max_payload_mb=1),
        )
        self.auth = SqliteAuthStore(self.settings.auth_db_path)
        self.addCleanup(self.auth.close)
        self.client = await self.open_client(self.settings)
        _, code = self.auth.create_invite("offline", 2)
        self.a = await self.login(code)
        self.b = await self.login(code)
        self.operator = {"X-Paper-Eraser-Token": self.settings.gateway_access_token}
        out = BytesIO()
        Image.new("RGB", (240, 120), "white").save(out, "PNG")
        self.photo = out.getvalue()

    async def open_client(
        self, settings: AppSettings, store: SqliteMistakeStore | None = None
    ) -> httpx.AsyncClient:
        app = create_app(settings, auth_store=self.auth, mistake_store=store)
        await self.enterAsyncContext(app.router.lifespan_context(app))
        return await self.enterAsyncContext(
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://offline")
        )

    async def login(self, code: str) -> dict[str, str]:
        response = await self.client.post("/api/v1/auth/invite", json={"invite_code": code})
        self.assertEqual(response.status_code, 200)
        return {"Authorization": "Bearer " + response.json()["access_token"]}

    def error(self, response: httpx.Response, status: int, code: str) -> None:
        self.assertEqual(response.status_code, status, response.text[:250])
        self.assertEqual(response.json()["code"], code)
        self.assertFalse(response.json()["retryable"])

    async def upload(
        self,
        *,
        photo: bytes | None = None,
        headers: dict[str, str] | None = None,
        client: httpx.AsyncClient | None = None,
        fields: dict[str, str] | None = None,
    ) -> httpx.Response:
        return await (client or self.client).post(
            BASE,
            headers=self.a if headers is None else headers,
            data={"category": "数学", **(fields or {})},
            files={"file": ("image.png", self.photo if photo is None else photo, "image/png")},
        )

    async def create(self, **fields: str) -> str:
        result = await self.upload(fields=fields)
        self.assertEqual(result.status_code, 201, result.text)
        return str(result.json()["id"])

    async def test_auth_before_parsing_all_endpoints(self) -> None:
        for method, path in (
            ("GET", META),
            ("GET", BASE),
            ("POST", BASE),
            ("POST", PDF),
            ("GET", f"{BASE}/x"),
            ("GET", f"{BASE}/x/image"),
            ("PATCH", f"{BASE}/x"),
            ("POST", f"{BASE}/x/trash"),
            ("POST", f"{BASE}/x/restore"),
            ("DELETE", f"{BASE}/x"),
        ):
            with self.subTest(method=method, path=path):
                response = await self.client.request(method, path, content=b"{" * 70000)
                self.error(response, 401, "UNAUTHORIZED")
                self.assertEqual(response.headers["www-authenticate"], "Bearer")
        self.error(
            await self.client.get(BASE, headers={"Authorization": "Bearer invalid"}),
            401,
            "UNAUTHORIZED",
        )

    async def test_account_isolation_including_operator_and_batch_export(self) -> None:
        key = await self.create(category="奥数", tags='["私有"]')
        path = f"{BASE}/{key}"
        for headers in (self.b, self.operator):
            self.assertEqual((await self.client.get(BASE, headers=headers)).json()["total"], 0)
            meta = (await self.client.get(META, headers=headers)).json()
            self.assertNotIn("奥数", meta["categories"])
            self.assertNotIn("私有", meta["tags"])
            own = (await self.upload(headers=headers)).json()["id"]
            for method, suffix in (
                ("GET", ""),
                ("GET", "/image"),
                ("PATCH", ""),
                ("POST", "/trash"),
                ("POST", "/restore"),
                ("DELETE", ""),
            ):
                self.error(
                    await self.client.request(
                        method, path + suffix, headers=headers, json={"title": "other"}
                    ),
                    404,
                    "MISTAKE_NOT_FOUND",
                )
            self.error(
                await self.client.post(
                    PDF,
                    headers=headers,
                    json={
                        "layout": "single_column",
                        "mistake_ids": [own, key],
                    },
                ),
                404,
                "MISTAKE_NOT_FOUND",
            )
            self.error(
                await self.client.get(f"{BASE}/{own}", headers=self.a), 404, "MISTAKE_NOT_FOUND"
            )
        await self.client.post(path + "/trash", headers=self.a)
        for headers in (self.b, self.operator):
            self.error(await self.client.delete(path, headers=headers), 404, "MISTAKE_NOT_FOUND")
        self.assertEqual((await self.client.get(path + "/image", headers=self.a)).status_code, 200)

    async def test_create_meta_image_and_relative_url(self) -> None:
        key = await self.create(
            category="  奥数 ", tags='["难题"," 复习 ","复习"]', title="  第三单元 "
        )
        item = (await self.client.get(f"{BASE}/{key}", headers=self.a)).json()
        self.assertEqual(item["title"], "第三单元")
        self.assertEqual(item["category"], "奥数")
        self.assertEqual(item["tags"], ["难题", "复习"])
        self.assertEqual((item["practice_count"], item["correct_count"]), (0, 0))
        self.assertIsNone(item["deleted_at_epoch_s"])
        self.assertNotIn("owner_user_id", item)
        self.assertNotIn("image_rel_path", item)
        self.assertEqual(item["image_url"], f"{BASE}/{key}/image")
        image = await self.client.get(item["image_url"], headers=self.a)
        self.assertEqual(image.headers["content-type"], "image/png")
        self.assertEqual(image.headers["cache-control"], "private, max-age=3600")
        self.assertEqual(image.headers["x-content-type-options"], "nosniff")
        self.assertEqual(len(image.content), item["file_size_bytes"])
        with Image.open(BytesIO(image.content)) as decoded:
            self.assertEqual(decoded.size, (item["width"], item["height"]))
        self.assertEqual(
            (await self.client.get(META, headers=self.a)).json(),
            {
                "categories": [*PRESET_MISTAKE_CATEGORIES, "奥数"],
                "tags": [*PRESET_MISTAKE_TAGS, "复习"],
                "preset_categories": list(PRESET_MISTAKE_CATEGORIES),
                "preset_tags": list(PRESET_MISTAKE_TAGS),
                "max_pdf_items": 2,
            },
        )

    async def test_invalid_upload_and_quota(self) -> None:
        for photo in (b"", b"not a png", b"\x89PNG\r\n\x1a\n"):
            self.error(await self.upload(photo=photo), 400, "INVALID_IMAGE")
        for size in (1024**2 + 1, 2 * 1024**2):
            self.error(await self.upload(photo=b"x" * size), 413, "IMAGE_TOO_LARGE")
        for fields in (
            {"category": " "},
            {"category": "a" * 33},
            {"title": "a" * 121},
            {"tags": "invalid"},
            {"tags": "{}"},
            {"tags": "[1]"},
            {"tags": json.dumps([str(i) for i in range(11)])},
            {"practice_count": "-1"},
            {"correct_count": "1"},
            {"correct_count": "bad"},
        ):
            with self.subTest(fields=fields):
                self.error(await self.upload(fields=fields), 400, "INVALID_MISTAKE_REQUEST")
        for _ in range(10):
            await self.create()
        self.error(await self.upload(), 413, "MISTAKE_QUOTA_EXCEEDED")

    async def test_patch_null_omitted_clear_and_merged_counts(self) -> None:
        key = await self.create(title="原题", practice_count="3", correct_count="2")
        path = f"{BASE}/{key}"
        for payload in (
            {"practice_count": 1},
            {"correct_count": 4},
            {"correct_count": -1},
            {"practice_count": True},
            {"tags": [1]},
            {"category": "  "},
        ):
            self.error(
                await self.client.patch(path, headers=self.a, json=payload),
                400,
                "INVALID_MISTAKE_REQUEST",
            )
        changed = (
            await self.client.patch(
                path,
                headers=self.a,
                json={
                    "title": None,
                    "category": "英语",
                    "tags": ["单词"],
                    "correct_count": 3,
                },
            )
        ).json()
        self.assertEqual(
            (changed["title"], changed["category"], changed["tags"]), ("原题", "英语", ["单词"])
        )
        self.assertEqual((changed["practice_count"], changed["correct_count"]), (3, 3))
        cleared = (
            await self.client.patch(
                path,
                headers=self.a,
                json={
                    "title": "",
                    "tags": [],
                    "practice_count": 0,
                    "correct_count": 0,
                },
            )
        ).json()
        self.assertEqual(
            (cleared["title"], cleared["tags"], cleared["practice_count"]), ("", [], 0)
        )

    async def test_filters_trash_restore_and_physical_delete(self) -> None:
        fields = {
            "category": "语文",
            "tags": '["甲","乙"]',
            "practice_count": "3",
            "correct_count": "2",
        }
        key = await self.create(**fields)
        path = f"{BASE}/{key}"
        for change in (
            {"category": "英语"},
            {"tags": '["乙"]'},
            {"tags": '["甲"]'},
            {"practice_count": "2"},
            {"practice_count": "4"},
            {"correct_count": "1"},
            {"correct_count": "3"},
        ):
            await self.create(**{**fields, **change})
        filters: dict[str, Any] = {
            "category": "语文",
            "tag": ["甲", "乙"],
            "min_practice_count": 3,
            "max_practice_count": 3,
            "min_correct_count": 2,
            "max_correct_count": 2,
        }

        async def listing(**params: Any) -> dict[str, Any]:
            result = await self.client.get(BASE, headers=self.a, params=params)
            self.assertEqual(result.status_code, 200)
            return dict(result.json())

        self.assertEqual((await listing(**filters))["total"], 1)
        page = await listing(limit=2, offset=1)
        self.assertEqual((page["total"], len(page["items"])), (8, 2))
        self.error(await self.client.delete(path, headers=self.a), 409, "MISTAKE_CONFLICT")
        deleted = (await self.client.post(path + "/trash", headers=self.a)).json()
        self.assertIsInstance(deleted["deleted_at_epoch_s"], int)
        self.assertEqual((await listing(**filters))["total"], 0)
        self.assertNotIn(key, [i["id"] for i in (await listing())["items"]])
        self.assertEqual(
            await listing(trashed=True, **filters),
            {"total": 1, "items": [deleted], "trashed": True},
        )
        for filter_change in (
            {"category": "数学"},
            {"tag": ["甲", "丙"]},
            {"min_practice_count": 4, "max_practice_count": 5},
            {"max_correct_count": 1, "min_correct_count": 0},
        ):
            self.assertEqual(
                (await listing(trashed=True, **{**filters, **filter_change}))["total"], 0
            )
        self.error(
            await self.client.patch(path, headers=self.a, json={"title": "x"}),
            409,
            "MISTAKE_CONFLICT",
        )
        restored = (await self.client.post(path + "/restore", headers=self.a)).json()
        self.assertIsNone(restored["deleted_at_epoch_s"])
        self.assertEqual((await listing(**filters))["items"], [restored])
        self.assertEqual((await listing(trashed=True))["total"], 0)
        await self.client.post(path + "/trash", headers=self.a)
        file = next(self.media.rglob(key + ".png"))
        self.assertEqual(
            (await self.client.delete(path, headers=self.a)).json(),
            {"id": key, "status": "deleted"},
        )
        self.assertFalse(file.exists())
        self.error(await self.client.get(path + "/image", headers=self.a), 404, "MISTAKE_NOT_FOUND")

    async def test_invalid_ranges_and_request_validation(self) -> None:
        for params in (
            "min_practice_count=2&max_practice_count=1",
            "min_correct_count=2&max_correct_count=1",
            "min_correct_count=-1",
            "max_practice_count=-1",
            "limit=201",
            "limit=0",
            "offset=-1",
            "limit=no",
            "trashed=unknown",
            "tag=",
        ):
            self.error(
                await self.client.get(BASE + "?" + params, headers=self.a),
                400,
                "INVALID_MISTAKE_REQUEST",
            )
        self.error(
            await self.client.patch(BASE + "/bad!", headers=self.a, json={}),
            400,
            "INVALID_MISTAKE_REQUEST",
        )
        self.error(
            await self.client.post(PDF, headers=self.a, content="{"), 400, "INVALID_MISTAKE_REQUEST"
        )

    async def test_pdf_layouts_headers_and_rejections(self) -> None:
        keys = [await self.create(), await self.create()]
        for layout in ("single_column", "two_column"):
            response = await self.client.post(
                PDF,
                headers=self.a,
                json={"mistake_ids": keys, "layout": layout, "sheet_title": "练习卷"},
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["content-type"], "application/pdf")
            self.assertEqual(int(response.headers["content-length"]), len(response.content))
            self.assertEqual(response.headers["x-content-type-options"], "nosniff")
            self.assertEqual(response.headers["x-paper-eraser-item-count"], "2")
            self.assertEqual(response.headers["x-paper-eraser-page-count"], "1")
            self.assertRegex(
                response.headers["content-disposition"],
                rf'^attachment; filename="mistakes-{layout}-[0-9]{{8}}\.pdf"$',
            )
            self.assertTrue(response.content.startswith(b"%PDF-"))
            self.assertIn(b"/MediaBox [ 0 0 595.2 841.92 ]", response.content)
        for ids, layout in (([], "two_column"), (keys + keys, "single_column"), (keys, "invalid")):
            self.error(
                await self.client.post(
                    PDF, headers=self.a, json={"mistake_ids": ids, "layout": layout}
                ),
                400,
                "INVALID_MISTAKE_REQUEST",
            )
        await self.client.post(f"{BASE}/{keys[1]}/trash", headers=self.a)
        self.error(
            await self.client.post(
                PDF, headers=self.a, json={"mistake_ids": keys, "layout": "single_column"}
            ),
            409,
            "MISTAKE_CONFLICT",
        )

    async def test_serial_pdf_rendering(self) -> None:
        key = await self.create()
        lock = threading.Lock()
        active = peak = 0

        def render(*args: Any, **kwargs: Any) -> tuple[bytes, int]:
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
            try:
                time.sleep(0.05)
                return render_mistake_pdf(*args, **kwargs)
            finally:
                with lock:
                    active -= 1

        with patch(
            "paper_eraser.adapters.mistakes.pdf_renderer.render_mistakes_pdf", side_effect=render
        ):
            responses = await asyncio.gather(
                *(
                    self.client.post(
                        PDF, headers=self.a, json={"mistake_ids": [key], "layout": "single_column"}
                    )
                    for _ in range(3)
                )
            )
        self.assertEqual([r.status_code for r in responses], [200] * 3)
        self.assertEqual(peak, 1)

    async def test_chunked_and_declared_limits_before_changes(self) -> None:
        path = f"{BASE}/{await self.create()}"
        large = b"x" * (64 * 1024 + 1)
        for method, url in (
            ("POST", PDF),
            ("PATCH", path),
            ("POST", path + "/trash"),
            ("POST", path + "/restore"),
            ("DELETE", path),
        ):
            for content in (large, chunks(large)):
                self.error(
                    await self.client.request(method, url, headers=self.a, content=content),
                    413,
                    "REQUEST_TOO_LARGE",
                )
        self.assertIsNone(
            (await self.client.get(path, headers=self.a)).json()["deleted_at_epoch_s"]
        )
        accepted = await self.client.post(
            path + "/trash", headers=self.a, content=chunks(large[:-1])
        )
        self.assertEqual(accepted.status_code, 200)
        multipart = self.client.build_request(
            "POST", BASE, files={"file": ("large.png", b"x" * 2**21)}
        )
        self.error(
            await self.client.post(
                BASE,
                headers={**self.a, "content-type": multipart.headers["content-type"]},
                content=chunks(await multipart.aread()),
            ),
            413,
            "IMAGE_TOO_LARGE",
        )

    async def test_proxy_subpath_and_mock_owner(self) -> None:
        root = "/paper-eraser"
        public = "https://offline" + root
        client = await self.open_client(
            replace(self.settings, api_root_path=root, public_base_url=public)
        )
        self.error(await client.get(root + BASE), 401, "UNAUTHORIZED")
        item = (await self.upload(client=client)).json()
        self.assertEqual(item["image_url"], f"{public}{BASE}/{item['id']}/image")
        self.assertEqual((await client.get(item["image_url"], headers=self.a)).status_code, 200)
        self.error(
            await client.get(root + BASE + "?offset=-1", headers=self.a),
            400,
            "INVALID_MISTAKE_REQUEST",
        )
        store = SqliteMistakeStore(":memory:", self.media)
        self.addCleanup(store.close)
        local = await self.open_client(
            replace(self.settings, auth_jwt_secret="", gateway_access_token=""), store
        )
        key = (await self.upload(client=local, headers={})).json()["id"]
        self.assertEqual(store.get("local-dev", key).id, key)

    async def test_injected_store_errors_are_redacted(self) -> None:
        store = SqliteMistakeStore(":memory:", self.media)
        self.addCleanup(store.close)
        client = await self.open_client(self.settings, store)
        message = "Bad category " + self.settings.gateway_access_token
        with patch.object(store, "get_meta", side_effect=InvalidMistakeRequestError(message)):
            response = await client.get(META, headers=self.a)
        self.error(response, 400, "INVALID_MISTAKE_REQUEST")
        self.assertEqual(response.json()["message"], "Bad category ***")

    async def test_counts_are_bounded_on_upload_patch_and_query(self) -> None:
        maximum = 2_147_483_647
        key = await self.create(practice_count=str(maximum), correct_count=str(maximum))
        for field in ("practice_count", "correct_count"):
            self.error(
                await self.upload(fields={field: str(maximum + 1)}),
                400,
                "INVALID_MISTAKE_REQUEST",
            )
            path = f"{BASE}/{key}"
            valid = await self.client.patch(path, headers=self.a, json={field: maximum})
            self.assertEqual(valid.json()[field], maximum)
            self.error(
                await self.client.patch(path, headers=self.a, json={field: maximum + 1}),
                400,
                "INVALID_MISTAKE_REQUEST",
            )
            for param in (f"min_{field}", f"max_{field}"):
                page = await self.client.get(BASE, headers=self.a, params={param: maximum})
                self.assertEqual(page.json()["total"], 1)
                self.error(
                    await self.client.get(BASE, headers=self.a, params={param: maximum + 1}),
                    400,
                    "INVALID_MISTAKE_REQUEST",
                )

    async def test_upload_busy_before_multipart_body_read(self) -> None:
        client = await self.open_client(replace(self.settings, max_in_flight_erases=1))
        started, finish = asyncio.Event(), asyncio.Event()
        request = client.build_request(
            "POST", BASE, data={"category": "数学"}, files={"file": ("x.png", self.photo)}
        )
        headers = {**self.a, "content-type": request.headers["content-type"]}
        body = await request.aread()
        consumed = False

        async def blocked() -> AsyncIterator[bytes]:
            started.set()
            await finish.wait()
            yield body

        async def probe() -> AsyncIterator[bytes]:
            nonlocal consumed
            consumed = True
            yield body

        first = asyncio.create_task(client.post(BASE, headers=headers, content=blocked()))
        try:
            await asyncio.wait_for(started.wait(), 3)
            busy = await client.post(BASE, headers=headers, content=probe())
            self.assertFalse(consumed)
            self.assertEqual(busy.status_code, 503)
            self.assertEqual(busy.json()["code"], "PROVIDER_TRANSIENT_ERROR")
            self.assertEqual(busy.headers["retry-after"], "3")
        finally:
            finish.set()
            self.assertEqual((await first).status_code, 201)
        self.assertEqual((await self.upload(client=client)).status_code, 201)

    async def test_pdf_over_budget_returns_413_and_releases_slot(self) -> None:
        payload = {"mistake_ids": [await self.create()], "layout": "single_column"}
        with patch(
            "paper_eraser.adapters.mistakes.pdf_renderer.render_mistakes_pdf",
            new=partial(render_mistake_pdf, max_bytes=1),
        ):
            result = await self.client.post(PDF, headers=self.a, json=payload)
        self.error(result, 413, "MISTAKE_QUOTA_EXCEEDED")
        self.assertIn("请减少勾选的错题数量", result.json()["message"])
        self.assertEqual(
            (await self.client.post(PDF, headers=self.a, json=payload)).status_code, 200
        )

    async def test_cancelled_export_holds_slot_until_render_exits(self) -> None:
        payload = {"mistake_ids": [await self.create()], "layout": "single_column"}
        loop = asyncio.get_running_loop()
        started, finish = asyncio.Event(), threading.Event()

        def render(*args: Any, **kwargs: Any) -> tuple[bytes, int]:
            if not started.is_set():
                loop.call_soon_threadsafe(started.set)
                self.assertTrue(finish.wait(5))
            return b"%PDF-test", 1

        post = partial(self.client.post, PDF, headers=self.a, json=payload)
        with patch(
            "paper_eraser.adapters.mistakes.pdf_renderer.render_mistakes_pdf",
            side_effect=render,
        ) as worker:
            first = asyncio.create_task(post())
            second = None
            try:
                await asyncio.wait_for(started.wait(), 3)
                first.cancel()
                second = asyncio.create_task(post())
                with self.assertRaises(TimeoutError):
                    await asyncio.wait_for(asyncio.shield(second), 0.1)
                self.assertEqual(worker.call_count, 1)
                self.assertFalse(first.done())
            finally:
                finish.set()
                await asyncio.gather(first, return_exceptions=True)
                if second is not None:
                    await asyncio.wait_for(second, 3)
            self.assertTrue(first.cancelled())
            assert second is not None
            self.assertEqual(second.result().status_code, 200)
            self.assertEqual((await post()).status_code, 200)
            self.assertEqual(worker.call_count, 3)

    async def test_cancelled_upload_holds_slot_until_create_exits(self) -> None:
        store = SqliteMistakeStore(":memory:", self.media)
        self.addCleanup(store.close)
        client = await self.open_client(
            replace(self.settings, max_in_flight_erases=1, preprocess_concurrency=1), store
        )
        loop = asyncio.get_running_loop()
        started, finish = asyncio.Event(), threading.Event()
        create = store.create

        def blocked_create(owner: str, content: bytes, fields: MistakeFields) -> MistakeRecord:
            if not started.is_set():
                loop.call_soon_threadsafe(started.set)
                self.assertTrue(finish.wait(5))
            return create(owner, content, fields)

        with patch.object(store, "create", side_effect=blocked_create) as worker:
            first = asyncio.create_task(self.upload(client=client))
            try:
                await asyncio.wait_for(started.wait(), 3)
                first.cancel()
                await asyncio.sleep(0)
                busy = await asyncio.wait_for(self.upload(client=client), 3)
                self.assertEqual(busy.status_code, 503)
                self.assertEqual(worker.call_count, 1)
                self.assertFalse(first.done())
            finally:
                finish.set()
                await asyncio.gather(first, return_exceptions=True)
            self.assertTrue(first.cancelled())
            self.assertEqual((await self.upload(client=client)).status_code, 201)
            self.assertEqual(worker.call_count, 2)

    async def test_export_serial_until_final_send_or_cancellation(self) -> None:
        payload = {"mistake_ids": [await self.create()], "layout": "single_column"}
        app = create_app(self.settings, auth_store=self.auth)
        await self.enterAsyncContext(app.router.lifespan_context(app))
        paused, resume = asyncio.Event(), asyncio.Event()

        async def slow_client(scope: Scope, receive: Receive, send: Send) -> None:
            async def slow_send(message: Message) -> None:
                if message["type"] == "http.response.body" and not paused.is_set():
                    self.assertTrue(message.get("more_body"))
                    paused.set()
                    await resume.wait()
                await send(message)

            await app(scope, receive, slow_send)

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=slow_client), base_url="http://offline"
        ) as client:
            for cancel in (False, True):
                paused.clear()
                resume.clear()
                with patch(
                    "paper_eraser.adapters.mistakes.pdf_renderer.render_mistakes_pdf",
                    return_value=(b"x" * 150000, 1),
                ) as render:
                    first = asyncio.create_task(client.post(PDF, headers=self.a, json=payload))
                    await asyncio.wait_for(paused.wait(), 3)
                    second = asyncio.create_task(client.post(PDF, headers=self.a, json=payload))
                    try:
                        with self.assertRaises(TimeoutError):
                            await asyncio.wait_for(asyncio.shield(second), 0.1)
                        self.assertEqual(render.call_count, 1)
                    finally:
                        if cancel:
                            first.cancel()
                        resume.set()
                    if cancel:
                        with self.assertRaises(asyncio.CancelledError):
                            await first
                    else:
                        self.assertEqual((await first).content, b"x" * 150000)
                    self.assertEqual((await asyncio.wait_for(second, 3)).status_code, 200)
                    self.assertEqual(render.call_count, 2)
