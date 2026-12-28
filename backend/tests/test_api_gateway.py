"""Offline FastAPI integration tests covering the mobile gateway HTTP contract."""

from __future__ import annotations

import base64
import os
import secrets
import sqlite3
import unittest
from collections.abc import AsyncIterator, Iterator
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import Mock, patch

import anyio
import httpx
import pillow_heif
from fastapi.testclient import TestClient
from PIL import Image
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

pillow_heif.register_heif_opener()

from paper_eraser.adapters import InMemoryArtifactStore, NoopPreprocessor, TextInEraserProvider
from paper_eraser.adapters.auth.sqlite_store import SqliteAuthStore
from paper_eraser.adapters.providers import MockEraserProvider
from paper_eraser.api import create_app
from paper_eraser.config import AppSettings, PreprocessSettings, TextInSettings
from paper_eraser.config.settings import DEFAULT_AUTH_DB_PATH
from paper_eraser.domain.errors import ConfigurationError, InvalidImageError
from paper_eraser.domain.models import ImagePayload, PreprocessOptions, PreprocessResult

if __package__:
    from .network_guard import install_offline_network_guard
else:
    from network_guard import install_offline_network_guard  # type: ignore[import-not-found,no-redef]

install_offline_network_guard()


def _make_image(fmt: str, width: int, height: int, color: str = "white") -> bytes:
    stream = BytesIO()
    Image.new("RGB", (width, height), color).save(stream, fmt)
    return stream.getvalue()


JPEG = _make_image("JPEG", 320, 240)
PNG = _make_image("PNG", 160, 120)
HEIC = _make_image("HEIF", 320, 240)
WEBP = _make_image("WEBP", 64, 48)
BMP = _make_image("BMP", 32, 24)
JPEG_UPLOAD = {"file": ("paper.jpg", JPEG, "image/jpeg")}
OFFLINE_GATEWAY_TOKEN = "offline-gateway-fixture"
OPERATOR_HEADERS = {"X-Paper-Eraser-Token": OFFLINE_GATEWAY_TOKEN}
OFFLINE_JWT_SECRET = secrets.token_hex(32)


async def _unread_upload() -> AsyncIterator[bytes]:
    raise AssertionError("The gateway read a rejected request body.")
    yield b""


class RecordingPreprocessor(NoopPreprocessor):
    def __init__(self) -> None:
        self.options: list[PreprocessOptions] = []

    def preprocess(self, image: ImagePayload, options: PreprocessOptions) -> PreprocessResult:
        self.options.append(options)
        return super().preprocess(image, options)


class TestApiGateway(unittest.TestCase):
    def setUp(self) -> None:
        self.owned_auth_stores: list[SqliteAuthStore] = []

        def test_store(path: str) -> SqliteAuthStore:
            store = SqliteAuthStore(":memory:" if path == DEFAULT_AUTH_DB_PATH else path)
            self.owned_auth_stores.append(store)
            self.addCleanup(store.close)
            return store

        patch_store = patch("paper_eraser.api.app.SqliteAuthStore", side_effect=test_store)
        patch_store.start()
        self.addCleanup(patch_store.stop)

    def assert_api_error(
        self,
        response: httpx.Response,
        status: int,
        code: str,
        *,
        retryable: bool = False,
    ) -> None:
        self.assertEqual(response.status_code, status)
        body = response.json()
        self.assertEqual(set(body), {"code", "message", "retryable", "provider_request_id"})
        self.assertEqual(body["code"], code)
        self.assertTrue(body["message"])
        self.assertIs(body["retryable"], retryable)

    def test_health_reports_modes_provider_and_upload_constraints(self) -> None:
        with TestClient(create_app(AppSettings())) as client:
            response = client.get("/api/v1/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "status": "ok",
                "supported_modes": ["raw_erase"],
                "provider_name": "mock",
                "artifact_url_prefix": "/api/v1/artifacts",
                "upload_constraints": {
                    "max_upload_bytes": 8 * 1024 * 1024,
                    "recommended_max_long_edge_px": 2400,
                    "recommended_jpeg_quality": 90,
                    "accepted_input_formats": ["jpeg", "png", "webp", "bmp", "heic"],
                    "normalized_output_formats": ["jpeg", "png"],
                    "recommend_client_exif_orient": True,
                },
            },
        )

    def test_openapi_declares_multipart_upload_fields_for_swagger_ui(self) -> None:
        schema = create_app(AppSettings()).openapi()["paths"]["/api/v1/erase"]["post"]
        multipart = schema["requestBody"]["content"]["multipart/form-data"]["schema"]
        self.assertIn("file", multipart["required"])
        self.assertEqual(multipart["properties"]["file"], {"type": "string", "format": "binary"})
        self.assertIn("manual_rotation_degrees", multipart["properties"])
        self.assertIn("manual_crop_rect", multipart["properties"])
        self.assertEqual(multipart["properties"]["max_long_edge_px"]["default"], 2400)

    def test_api_root_path_normalizes_slashes_and_rejects_invalid_paths(self) -> None:
        cases = {
            "": "",
            " \t": "",
            "//": "",
            "paper-eraser/": "/paper-eraser",
            "//apps///paper-eraser//": "/apps/paper-eraser",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                settings = AppSettings.from_env({"API_ROOT_PATH": raw})
                self.assertEqual(settings.api_root_path, expected)
        for raw in ("https://example.com/paper", "paper?x", "paper#x", "paper root", " /paper"):
            with self.subTest(raw=raw), self.assertRaisesRegex(ConfigurationError, "API_ROOT_PATH"):
                AppSettings.from_env({"API_ROOT_PATH": raw})

    def test_subpath_proxy_docs_and_upload_guard(self) -> None:
        settings = AppSettings.from_env({
            "API_ROOT_PATH": "paper-eraser/",
            "PREPROCESS_MAX_PAYLOAD_MB": "1",
            "PUBLIC_BASE_URL": "https://gateway.example/paper-eraser/",
        })
        with TestClient(create_app(settings)) as client:
            docs = client.get("/docs")
            self.assertEqual(docs.status_code, 200)
            self.assertIn("url: '/paper-eraser/openapi.json'", docs.text)
            self.assertEqual(client.get("/openapi.json").json()["servers"], [{"url": "/paper-eraser"}])
            for prefix in ("", "/paper-eraser"):
                health = client.get(f"{prefix}/api/v1/health")
                self.assertEqual(health.status_code, 200)
                self.assertEqual(
                    health.json()["artifact_url_prefix"],
                    "https://gateway.example/paper-eraser/api/v1/artifacts",
                )
                trailing = client.get(f"{prefix}/api/v1/health/", follow_redirects=False)
                self.assertEqual(trailing.status_code, 404)
                self.assertNotIn("location", trailing.headers)
            self.assertEqual(client.post("/api/v1/erase", files=JPEG_UPLOAD).status_code, 200)
            for path in ("/api/v1/erase", "/paper-eraser/api/v1/erase"):
                with self.subTest(path=path):
                    response = client.post(path, headers={"Content-Length": str(2 * 1024**2)})
                    self.assert_api_error(response, 413, "IMAGE_TOO_LARGE")

    def test_production_textin_requires_a_gateway_token_at_startup(self) -> None:
        production = {"APP_ENV": "PRODUCTION", "ERASER_PROVIDER": "textin"}
        for raw in ("", "   ", " " + "x" * 15 + " "):
            with (
                self.subTest(raw=raw),
                patch.dict(os.environ, production | {"GATEWAY_ACCESS_TOKEN": raw}, clear=True),
                self.assertRaisesRegex(ConfigurationError, "GATEWAY_ACCESS_TOKEN"),
            ):
                create_app(load_dotenv=False)
        env = production | {"GATEWAY_ACCESS_TOKEN": f" {OFFLINE_GATEWAY_TOKEN} "}
        for raw in ("", " ", "x" * 31):
            with (
                self.subTest(jwt_length=len(raw)),
                patch.dict(os.environ, env | {"AUTH_JWT_SECRET": raw}, clear=True),
                self.assertRaisesRegex(ConfigurationError, "AUTH_JWT_SECRET"),
            ):
                create_app(load_dotenv=False)
        settings = AppSettings.from_env(env | {"AUTH_JWT_SECRET": OFFLINE_JWT_SECRET})
        self.assertEqual(settings.auth_jwt_secret, OFFLINE_JWT_SECRET)
        self.assertNotIn(OFFLINE_JWT_SECRET, repr(settings))
        self.assertEqual(settings.gateway_access_token, OFFLINE_GATEWAY_TOKEN)
        self.assertNotIn(OFFLINE_GATEWAY_TOKEN, repr(settings))
        self.assertIn("***", repr(settings))
        self.assertIn("<empty>", repr(AppSettings(app_env="production", eraser_provider="mock")))

    def test_gateway_auth_covers_proxied_routes_before_body_read(self) -> None:
        app = create_app(
            AppSettings(gateway_access_token=OFFLINE_GATEWAY_TOKEN, api_root_path="/paper-eraser"),
            preprocessor=NoopPreprocessor(),
        )

        async def exercise() -> None:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                for prefix in ("", "/paper-eraser"):
                    for headers in ({}, {"X-Paper-Eraser-Token": "invalid"}, {
                        "Authorization": f"Basic {OFFLINE_GATEWAY_TOKEN}",
                    }):
                        response = await client.post(
                            f"{prefix}/api/v1/erase",
                            params={"token": OFFLINE_GATEWAY_TOKEN},
                            headers={"Content-Length": str(10 * 1024**2), **headers},
                            content=_unread_upload(),
                        )
                        self.assert_api_error(response, 401, "UNAUTHORIZED")
                        self.assertEqual(response.headers["www-authenticate"], "Bearer")
                    for path in ("/api/v1/health", "/docs", "/openapi.json"):
                        self.assertEqual((await client.get(prefix + path)).status_code, 200)

                for header, value in (
                    ("X-Paper-Eraser-Token", OFFLINE_GATEWAY_TOKEN),
                    ("Authorization", f"bEaReR {OFFLINE_GATEWAY_TOKEN}"),
                ):
                    headers = {header: value}
                    response = await client.post(
                        "/paper-eraser/api/v1/erase", headers=headers, files=JPEG_UPLOAD
                    )
                    self.assertEqual(response.status_code, 200)
                    result = response.json()
                    for path in (
                        f"/api/v1/tasks/{result['task_id']}",
                        f"/api/v1/artifacts/{result['erased_artifact_id']}",
                    ):
                        self.assert_api_error(await client.get(path), 401, "UNAUTHORIZED")
                        self.assertEqual((await client.get(path, headers=headers)).status_code, 200)

        anyio.run(exercise)
        schema = app.openapi()
        self.assertEqual(schema["components"]["securitySchemes"]["APIKeyHeader"]["name"],
                         "X-Paper-Eraser-Token")
        self.assertEqual(schema["components"]["securitySchemes"]["HTTPBearer"]["scheme"], "bearer")
        for path, method in (
            ("/api/v1/erase", "post"),
            ("/api/v1/tasks/{task_id}", "get"),
            ("/api/v1/artifacts/{artifact_id}", "get"),
        ):
            self.assertCountEqual(
                schema["paths"][path][method]["security"], [{"APIKeyHeader": []}, {"HTTPBearer": []}]
            )
        self.assertNotIn("security", schema["paths"]["/api/v1/health"]["get"])

    def test_gateway_token_is_redacted_from_domain_error_fields(self) -> None:
        preprocessor = NoopPreprocessor()
        failure = InvalidImageError(
            f"Invalid image with {OFFLINE_GATEWAY_TOKEN} and {OFFLINE_JWT_SECRET}"
        )
        failure.provider_request_id = OFFLINE_JWT_SECRET
        with (
            patch.object(preprocessor, "preprocess", side_effect=failure),
            TestClient(create_app(
                AppSettings(
                    gateway_access_token=OFFLINE_GATEWAY_TOKEN, auth_jwt_secret=OFFLINE_JWT_SECRET
                ),
                preprocessor=preprocessor,
            )) as client,
        ):
            response = client.post(
                "/api/v1/erase", files=JPEG_UPLOAD,
                headers={"X-Paper-Eraser-Token": OFFLINE_GATEWAY_TOKEN},
            )
        self.assert_api_error(response, 400, "INVALID_IMAGE")
        self.assertNotIn(OFFLINE_GATEWAY_TOKEN, response.text)
        self.assertNotIn(OFFLINE_JWT_SECRET, response.text)
        self.assertIsNone(response.json()["provider_request_id"])

    def test_busy_gateway_rejects_before_body_read_and_releases_slot(self) -> None:
        provider = MockEraserProvider()
        original_erase = provider.erase
        release_provider = Event()

        async def exercise() -> None:
            provider_entered = anyio.Event()

            def block_then_erase(image: ImagePayload) -> object:
                anyio.from_thread.run_sync(provider_entered.set)
                if not release_provider.wait(timeout=5):
                    raise TimeoutError("The busy gateway request did not finish promptly.")
                return original_erase(image)

            settings = AppSettings.from_env({"MAX_IN_FLIGHT_ERASES": "1"})
            app = create_app(settings, preprocessor=NoopPreprocessor(), eraser_provider=provider)
            with patch.object(provider, "erase", side_effect=block_then_erase):
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url="http://testserver"
                ) as client:
                    async def first_upload() -> None:
                        response = await client.post("/api/v1/erase", files=JPEG_UPLOAD)
                        self.assertEqual(response.status_code, 200)

                    async with anyio.create_task_group() as tasks:
                        tasks.start_soon(first_upload)
                        try:
                            with anyio.fail_after(3):
                                await provider_entered.wait()
                                response = await client.post("/api/v1/erase", content=_unread_upload())
                            self.assert_api_error(
                                response, 503, "PROVIDER_TRANSIENT_ERROR", retryable=True
                            )
                            self.assertEqual(response.headers["retry-after"], "3")
                        finally:
                            release_provider.set()
                    response = await client.post("/api/v1/erase", files=JPEG_UPLOAD)
                    self.assertEqual(response.status_code, 200)

        anyio.run(exercise)

    def test_resource_settings_validate_bounds_and_wire_artifact_store(self) -> None:
        for key, invalid_values in (
            ("MAX_IN_FLIGHT_ERASES", ("0", "-1", "1.5")),
            ("ARTIFACT_MAX_TOTAL_MB", ("7", "", "invalid")),
        ):
            for raw in invalid_values:
                with self.subTest(key=key, raw=raw), self.assertRaisesRegex(ConfigurationError, key):
                    AppSettings.from_env({key: raw})
        with patch(
            "paper_eraser.api.app.InMemoryArtifactStore", wraps=InMemoryArtifactStore
        ) as store_type:
            create_app(AppSettings.from_env({"ARTIFACT_MAX_TOTAL_MB": "96"}))
        store_type.assert_called_once_with(ttl_seconds=1800, max_total_bytes=96 * 1024**2)

    def test_preprocess_concurrency_comes_from_settings_with_optional_override(self) -> None:
        self.assertEqual(AppSettings.from_env({}).preprocess_concurrency, 2)
        with (
            patch.dict(os.environ, {"PREPROCESS_CONCURRENCY": "1"}, clear=True),
            patch("paper_eraser.api.app.anyio.CapacityLimiter", wraps=anyio.CapacityLimiter) as limit,
        ):
            create_app(load_dotenv=False)
            self.assertEqual(limit.call_args_list[0].args, (1,))
            limit.reset_mock()
            create_app(load_dotenv=False, preprocess_concurrency=3)
            self.assertEqual(limit.call_args_list[0].args, (3,))

    def test_preprocess_concurrency_rejects_invalid_values(self) -> None:
        for raw in ("0", "-1", "1.5", "invalid", ""):
            with (
                self.subTest(raw=raw),
                self.assertRaisesRegex(ConfigurationError, "PREPROCESS_CONCURRENCY"),
            ):
                AppSettings.from_env({"PREPROCESS_CONCURRENCY": raw})
        with self.assertRaisesRegex(ConfigurationError, "preprocess_concurrency"):
            create_app(AppSettings(preprocess_concurrency=-1))

    def test_textin_without_transcoding_advertises_and_accepts_only_jpeg_png(self) -> None:
        settings = AppSettings(
            eraser_provider="textin",
            gateway_access_token=OFFLINE_GATEWAY_TOKEN,
            textin=TextInSettings(app_id="offline-app", secret_code="offline-secret"),
        )
        store = InMemoryArtifactStore()
        provider = TextInEraserProvider(
            settings.textin,
            transport=httpx.MockTransport(lambda _req: httpx.Response(500)),
        )
        self.addCleanup(provider.close)
        app = create_app(
            settings, preprocessor=NoopPreprocessor(), eraser_provider=provider, artifact_store=store
        )
        with TestClient(app, headers=OPERATOR_HEADERS) as client:
            health = client.get("/api/v1/health")
            self.assertEqual(
                health.json()["upload_constraints"]["accepted_input_formats"],
                ["jpeg", "png"],
            )
            rejected = client.post(
                "/api/v1/erase",
                files={"file": ("paper.heic", HEIC, "image/heic")},
            )
        self.assert_api_error(rejected, 400, "INVALID_IMAGE")
        self.assertEqual(store.count(), 0)

    def test_health_and_erase_use_public_base_url_from_environment(self) -> None:
        with (
            patch.dict(os.environ, {"PUBLIC_BASE_URL": "https://gateway.example/"}, clear=True),
            TestClient(create_app(load_dotenv=False)) as client,
        ):
            health = client.get("/api/v1/health")
            result = client.post("/api/v1/erase", files=JPEG_UPLOAD)
        self.assertEqual(health.status_code, 200)
        self.assertEqual(result.status_code, 200)
        prefix = "https://gateway.example/api/v1/artifacts"
        self.assertEqual(health.json()["artifact_url_prefix"], prefix)
        task = result.json()
        self.assertEqual(
            task["fallback"]["erased_image_url"], f"{prefix}/{task['erased_artifact_id']}"
        )

    def test_factory_loads_dotenv_only_for_implicit_settings_when_enabled(self) -> None:
        with (
            patch("paper_eraser.api.app.load_dotenv_into_env") as load_env,
            patch.dict(os.environ, {}, clear=True),
        ):
            create_app()
            load_env.assert_called_once_with()
            load_env.reset_mock()
            create_app(load_dotenv=False)
            create_app(AppSettings())
            load_env.assert_not_called()

    def test_mock_upload_task_and_artifact_round_trip(self) -> None:
        cases = (
            ("paper.JPG", JPEG, "application/octet-stream", "image/jpeg", (320, 240)),
            ("paper.jpg", PNG, "image/jpeg", "image/png", (160, 120)),
            ("paper", HEIC, "application/octet-stream", "image/heic", (320, 240)),
            ("paper", WEBP, "application/octet-stream", "image/webp", (64, 48)),
            ("paper", BMP, "application/octet-stream", "image/bmp", (32, 24)),
            ("paper.heif", HEIC, "application/octet-stream", "image/heic", (320, 240)),
            ("paper", HEIC, "image/heif", "image/heic", (320, 240)),
        )
        with TestClient(create_app(AppSettings())) as client:
            for index, (name, payload, declared_type, expected_type, dims) in enumerate(cases):
                with self.subTest(name=name, expected_type=expected_type):
                    task_id = f"client-task-{index}"
                    upload = client.post(
                        "/api/v1/erase",
                        files={"file": (name, payload, declared_type)},
                        data={"task_id": task_id},
                    )
                    self.assertEqual(upload.status_code, 200)
                    task = upload.json()
                    self.assertEqual(task["task_id"], task_id)
                    self.assertEqual(task["mode"], "raw_erase")
                    self.assertEqual(task["status"], "completed")
                    self.assertEqual(task["provider_name"], "mock")
                    self.assertTrue(task["provider_request_id"])
                    self.assertEqual(task["fallback"]["coordinate_space"]["width"], dims[0])
                    self.assertEqual(task["fallback"]["coordinate_space"]["height"], dims[1])
                    recovery = client.get(f"/api/v1/tasks/{task_id}")
                    self.assertEqual(recovery.status_code, 200)
                    self.assertEqual(recovery.json(), task)

                    fallback = task["fallback"]
                    self.assertEqual(
                        fallback["restore_source_artifact_id"], task["preprocessed_artifact_id"]
                    )
                    self.assertEqual(
                        fallback["supported_tools"], ["manual_erase", "restore_original"]
                    )
                    original = client.get(f"/api/v1/artifacts/{task['original_artifact_id']}")
                    self.assertEqual(original.status_code, 200)
                    self.assertEqual(original.headers["content-type"], expected_type)
                    self.assertEqual(original.content, payload)
                    restore = client.get(fallback["restore_source_image_url"])
                    erased = client.get(fallback["erased_image_url"])
                    for artifact in (restore, erased):
                        self.assertEqual(artifact.status_code, 200)
                        self.assertEqual(artifact.headers["content-type"], "image/jpeg")
                        with Image.open(BytesIO(artifact.content)) as decoded:
                            decoded.load()
                            self.assertEqual(decoded.format, "JPEG")
                            self.assertEqual(decoded.size, dims)
                    self.assertEqual(restore.content, erased.content)

    def test_default_preprocessor_reports_oriented_scaled_artifact_dimensions(self) -> None:
        stream = BytesIO()
        exif = Image.Exif()
        exif[274] = 6
        Image.new("RGB", (320, 240), "white").save(stream, "JPEG", exif=exif)
        with TestClient(create_app(AppSettings())) as client:
            response = client.post(
                "/api/v1/erase",
                files={"file": ("side.jpg", stream.getvalue(), "image/jpeg")},
                data={"max_long_edge_px": "160"},
            )
            self.assertEqual(response.status_code, 200)
            fallback = response.json()["fallback"]
            space = fallback["coordinate_space"]
            self.assertEqual(space["rotation_applied_degrees"], 90)
            self.assertEqual(space["scale_factor"], 0.5)
            self.assertEqual((space["width"], space["height"]), (120, 160))
            for key in ("restore_source_image_url", "erased_image_url"):
                with Image.open(BytesIO(client.get(fallback[key]).content)) as decoded:
                    self.assertEqual(decoded.size, (120, 160))

    def test_manual_rotation_and_crop_round_trip(self) -> None:
        with TestClient(create_app(AppSettings())) as client:
            blank_optional = client.post(
                "/api/v1/erase",
                files={"file": ("paper.png", _make_image("PNG", 320, 240), "image/png")},
                data={
                    "task_id": "",
                    "auto_orient": "",
                    "auto_crop_dewarp": "",
                    "normalize_size": "",
                    "max_long_edge_px": "",
                    "manual_rotation_degrees": "",
                    "manual_crop_rect": "",
                },
            )
            self.assertEqual(blank_optional.status_code, 200)
            response = client.post(
                "/api/v1/erase",
                files=JPEG_UPLOAD,
                data={
                    "manual_rotation_degrees": "270",
                    "manual_crop_rect": '{"left":0.25,"top":0,"right":1,"bottom":0.5}',
                },
            )
            self.assertEqual(response.status_code, 200)
            task = response.json()
            self.assertEqual(client.get(f"/api/v1/tasks/{task['task_id']}").json(), task)
            fallback = task["fallback"]
            space = fallback["coordinate_space"]
            self.assertEqual(space["rotation_applied_degrees"], 270)
            self.assertTrue(space["cropped"])
            self.assertFalse(space["dewarped"])
            self.assertEqual((space["width"], space["height"]), (180, 160))
            for key in ("restore_source_image_url", "erased_image_url"):
                with Image.open(BytesIO(client.get(fallback[key]).content)) as decoded:
                    self.assertEqual(decoded.size, (180, 160))

    def test_invalid_manual_fields_rejected_before_preprocessing(self) -> None:
        spy = RecordingPreprocessor()
        cases = [
            {"manual_rotation_degrees": "45"},
            {"manual_rotation_degrees": "90.0"},
            {"manual_rotation_degrees": "\x1c90"},
            {"manual_rotation_degrees": "90\x1f"},
        ]
        for raw in (
            "{",
            "[]",
            "null",
            "{" + '"a":1,' * 200 + '"b":2}',
            '{"left":0,"top":0,"right":1}',
            '{"left":0,"top":0,"right":1,"bottom":1,"extra":0}',
            '{"left":1,"left":0,"top":0,"right":1,"bottom":1}',
            '{"left":false,"top":0,"right":1,"bottom":1}',
            '{"left":"0","top":0,"right":1,"bottom":1}',
            '{"left":0,"top":NaN,"right":1,"bottom":1}',
            '{"left":0,"top":0,"right":1e999,"bottom":1}',
            '{"left":0,"top":0,"right":1,"bottom":1.1}',
            '{"left":0.6,"top":0,"right":0.5,"bottom":1}',
        ):
            cases.append({"manual_crop_rect": raw})
        with TestClient(create_app(AppSettings(), preprocessor=spy)) as client:
            for data in cases:
                with self.subTest(data=data):
                    response = client.post("/api/v1/erase", files=JPEG_UPLOAD, data=data)
                    self.assert_api_error(response, 400, "INVALID_IMAGE")
        self.assertEqual(spy.options, [])

    def test_form_overrides_use_configured_preprocess_defaults(self) -> None:
        spy = RecordingPreprocessor()
        config = PreprocessSettings(max_long_edge_px=1800, max_payload_mb=2, jpeg_quality=82)
        with TestClient(create_app(AppSettings(preprocess=config), preprocessor=spy)) as client:
            default = client.post("/api/v1/erase", files=JPEG_UPLOAD)
            override = client.post(
                "/api/v1/erase",
                files=JPEG_UPLOAD,
                data={
                    "auto_orient": "false",
                    "auto_crop_dewarp": "false",
                    "normalize_size": "false",
                    "max_long_edge_px": "1000",
                },
            )
        self.assertEqual(default.status_code, 200)
        self.assertTrue(default.json()["task_id"].startswith("task_"))
        self.assertEqual(override.status_code, 200)
        self.assertEqual(
            spy.options,
            [
                config.to_options(),
                PreprocessOptions(
                    auto_orient=False,
                    auto_crop_dewarp=False,
                    normalize_size=False,
                    max_long_edge_px=1000,
                    max_payload_bytes=2 * 1024 * 1024,
                    jpeg_quality=82,
                ),
            ],
        )

    def test_rejects_empty_spoofed_corrupted_and_unsupported_uploads(self) -> None:
        with TestClient(create_app(AppSettings())) as client:
            bad_cases = (
                ("paper.jpg", b"", "image/jpeg"),
                ("truncated.png", PNG[:40], "image/png"),
                ("truncated.heic", HEIC[:32], "image/heic"),
                ("paper.gif", b"GIF89a", "image/gif"),
                ("spoof.jpg", b"plain text masquerading as jpeg", "image/jpeg"),
                ("broken.jpg", b"\xff\xd8\xff\xe0no-sof-dimensions\xff\xd9", "image/jpeg"),
            )
            for file in bad_cases:
                with self.subTest(file=file[0]):
                    response = client.post("/api/v1/erase", files={"file": file})
                    self.assert_api_error(response, 400, "INVALID_IMAGE")

    def test_rejects_oversized_upload_with_and_without_content_length(self) -> None:
        settings = AppSettings(preprocess=PreprocessSettings(max_payload_mb=1))
        with TestClient(create_app(settings)) as client:
            limit = client.get("/api/v1/health").json()["upload_constraints"]["max_upload_bytes"]
            payload = JPEG.ljust(limit, b"\x00")
            exact = client.post(
                "/api/v1/erase", files={"file": ("paper.jpg", payload, "image/jpeg")}
            )
            oversized = client.post(
                "/api/v1/erase",
                files={"file": ("paper.jpg", payload + b"\x00", "image/jpeg")},
            )

            def chunked_oversized_body() -> Iterator[bytes]:
                yield b"--boundary\r\nContent-Disposition: form-data; name=\"file\"; "
                yield b'filename="big.jpg"\r\nContent-Type: image/jpeg\r\n\r\n'
                for _ in range(20):
                    yield b"A" * (128 * 1024)
                yield b"\r\n--boundary--\r\n"

            chunked = client.post(
                "/api/v1/erase",
                content=chunked_oversized_body(),
                headers={"Content-Type": "multipart/form-data; boundary=boundary"},
            )
        self.assertEqual(exact.status_code, 200)
        self.assert_api_error(oversized, 413, "IMAGE_TOO_LARGE")
        self.assert_api_error(chunked, 413, "IMAGE_TOO_LARGE")

    def test_rejects_unsupported_modes_and_invalid_form_values(self) -> None:
        with TestClient(create_app(AppSettings())) as client:
            for mode in ("reconstruct", "unknown-mode"):
                with self.subTest(mode=mode):
                    response = client.post("/api/v1/erase", files=JPEG_UPLOAD, data={"mode": mode})
                    self.assert_api_error(response, 400, "UNSUPPORTED_MODE")

            for field, value in (
                ("max_long_edge_px", "0"),
                ("auto_orient", "bad-form-value"),
                ("task_id", "../escape"),
            ):
                with self.subTest(field=field):
                    response = client.post("/api/v1/erase", files=JPEG_UPLOAD, data={field: value})
                    self.assert_api_error(response, 400, "INVALID_IMAGE")
                    self.assertNotIn(value, response.json()["message"])

            missing_boundary = client.post(
                "/api/v1/erase",
                content=b"not-a-multipart-body",
                headers={"Content-Type": "multipart/form-data"},
            )
            self.assert_api_error(missing_boundary, 400, "INVALID_IMAGE")
            self.assert_api_error(client.post("/api/v1/erase"), 400, "INVALID_IMAGE")

    def test_duplicate_task_id_returns_409_without_overwriting_or_reprocessing(self) -> None:
        calls = 0
        settings = TextInSettings(app_id="offline-app", secret_code="offline-secret")
        erased = _make_image("JPEG", 320, 240, "gray")
        encoded = base64.b64encode(erased).decode("ascii")

        def respond(_request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(
                200,
                json={
                    "code": 200,
                    "duration": 15,
                    "x_request_id": "req-dup-1",
                    "result": {"image": encoded},
                },
            )

        provider = TextInEraserProvider(settings, transport=httpx.MockTransport(respond))
        self.addCleanup(provider.close)
        app = create_app(
            AppSettings(
                eraser_provider="textin", textin=settings, gateway_access_token=OFFLINE_GATEWAY_TOKEN
            ),
            eraser_provider=provider,
        )
        with TestClient(app, headers=OPERATOR_HEADERS) as client:
            first = client.post("/api/v1/erase", files=JPEG_UPLOAD, data={"task_id": "dup_task_1"})
            second = client.post("/api/v1/erase", files=JPEG_UPLOAD, data={"task_id": "dup_task_1"})
            recovered = client.get("/api/v1/tasks/dup_task_1")
        self.assertEqual(first.status_code, 200)
        self.assert_api_error(second, 409, "TASK_ALREADY_EXISTS")
        self.assertEqual(recovered.json(), first.json())
        self.assertEqual(calls, 1)

    def test_missing_and_expired_results_return_distinct_404_errors(self) -> None:
        with TestClient(create_app(AppSettings(artifact_ttl_seconds=0))) as client:
            result = client.post("/api/v1/erase", files=JPEG_UPLOAD)
            self.assertEqual(result.status_code, 200)
            task = result.json()
            for id_ in ("missing-task", task["task_id"]):
                self.assert_api_error(client.get(f"/api/v1/tasks/{id_}"), 404, "TASK_NOT_FOUND")
            for id_ in ("missing-artifact", task["erased_artifact_id"]):
                self.assert_api_error(
                    client.get(f"/api/v1/artifacts/{id_}"), 404, "ARTIFACT_NOT_FOUND"
                )

    def test_textin_upload_parsing_and_artifact_retrieval(self) -> None:
        settings = TextInSettings(app_id="offline-app", secret_code="offline-secret")
        erased = _make_image("JPEG", 320, 240, "gray")
        encoded = base64.b64encode(erased).decode("ascii")

        sent: list[bytes] = []

        def respond(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.method, "POST")
            self.assertEqual(str(request.url), settings.endpoint)
            self.assertEqual(request.headers["x-ti-app-id"], settings.app_id)
            self.assertEqual(request.headers["x-ti-secret-code"], settings.secret_code)
            self.assertEqual(request.headers["content-type"], "application/octet-stream")
            sent.append(request.content)
            with Image.open(BytesIO(request.content)) as decoded:
                decoded.load()
                self.assertEqual(decoded.format, "JPEG")
                self.assertEqual(decoded.size, (320, 240))
            return httpx.Response(
                200,
                json={
                    "code": 200,
                    "duration": 42,
                    "x_request_id": "test-request",
                    "result": {"image": f"data:image/jpeg;base64,{encoded}"},
                },
            )

        provider = TextInEraserProvider(settings, transport=httpx.MockTransport(respond))
        self.addCleanup(provider.close)
        app = create_app(
            AppSettings(
                eraser_provider="textin", textin=settings, gateway_access_token=OFFLINE_GATEWAY_TOKEN
            ), eraser_provider=provider
        )
        with TestClient(app, headers=OPERATOR_HEADERS) as client:
            health = client.get("/api/v1/health").json()
            self.assertEqual(health["provider_name"], "textin")
            self.assertEqual(
                health["upload_constraints"]["accepted_input_formats"],
                ["jpeg", "png", "webp", "bmp", "heic"],
            )
            result = client.post(
                "/api/v1/erase", files={"file": ("paper.heic", HEIC, "image/heic")}
            )
            self.assertEqual(result.status_code, 200)
            task = result.json()
            self.assertEqual(task["provider_name"], "textin")
            self.assertEqual(task["provider_request_id"], "test-request")
            self.assertEqual(task["timings"]["provider_ms"], 42)
            self.assertEqual(task["fallback"]["coordinate_space"]["width"], 320)
            self.assertEqual(task["fallback"]["coordinate_space"]["height"], 240)
            self.assertEqual(client.get(f"/api/v1/tasks/{task['task_id']}").json(), task)
            artifact = client.get(task["fallback"]["erased_image_url"])
            self.assertEqual(artifact.status_code, 200)
            self.assertEqual(artifact.headers["content-type"], "image/jpeg")
            self.assertEqual(artifact.content, erased)
            restore = client.get(task["fallback"]["restore_source_image_url"])
            self.assertEqual(sent, [restore.content])
            original = client.get(f"/api/v1/artifacts/{task['original_artifact_id']}")
            self.assertEqual(original.content, HEIC)

    def test_failed_provider_call_rolls_back_stored_artifacts(self) -> None:
        settings = TextInSettings(app_id="offline-app", secret_code="offline-secret", max_retries=0)
        store = InMemoryArtifactStore()
        provider = TextInEraserProvider(
            settings,
            transport=httpx.MockTransport(
                lambda _req: httpx.Response(503, json={"code": 40003, "x_request_id": "bal-1"})
            ),
        )
        self.addCleanup(provider.close)
        app = create_app(
            AppSettings(
                eraser_provider="textin", textin=settings, gateway_access_token=OFFLINE_GATEWAY_TOKEN
            ),
            eraser_provider=provider,
            artifact_store=store,
        )
        with TestClient(app, headers=OPERATOR_HEADERS) as client:
            response = client.post("/api/v1/erase", files=JPEG_UPLOAD)
        self.assert_api_error(response, 503, "PROVIDER_INSUFFICIENT_BALANCE", retryable=False)
        self.assertEqual(store.count(), 0)

    def test_textin_dimension_mismatch_returns_502_and_cleans_up(self) -> None:
        settings = TextInSettings(app_id="offline-app", secret_code="offline-secret")
        wrong_dims = _make_image("JPEG", 640, 480)
        encoded = base64.b64encode(wrong_dims).decode("ascii")
        store = InMemoryArtifactStore()
        provider = TextInEraserProvider(
            settings,
            transport=httpx.MockTransport(
                lambda _req: httpx.Response(
                    200,
                    json={
                        "code": 200,
                        "duration": 20,
                        "x_request_id": "req-mismatch",
                        "result": {"image": encoded},
                    },
                )
            ),
        )
        self.addCleanup(provider.close)
        app = create_app(
            AppSettings(
                eraser_provider="textin", textin=settings, gateway_access_token=OFFLINE_GATEWAY_TOKEN
            ),
            eraser_provider=provider,
            artifact_store=store,
        )
        with TestClient(app, headers=OPERATOR_HEADERS) as client:
            response = client.post("/api/v1/erase", files=JPEG_UPLOAD)
        self.assert_api_error(response, 502, "PROVIDER_RESPONSE_INVALID")
        self.assertEqual(store.count(), 0)

    def test_textin_error_envelopes_filter_upstream_secrets(self) -> None:
        settings = TextInSettings(app_id="offline-app", secret_code="offline-secret", max_retries=1)
        cases = (
            (200, 40003, 503, "PROVIDER_INSUFFICIENT_BALANCE", False, 1),
            (503, 40003, 503, "PROVIDER_INSUFFICIENT_BALANCE", False, 1),
            (503, 50300, 503, "PROVIDER_TRANSIENT_ERROR", True, 2),
            (200, 50001, 503, "PROVIDER_TRANSIENT_ERROR", True, 2),
            (401, 40100, 502, "PROVIDER_AUTH_ERROR", False, 1),
            (400, 40001, 502, "PROVIDER_CLIENT_ERROR", False, 1),
            (200, 200, 502, "PROVIDER_RESPONSE_INVALID", False, 1),
        )
        for status, code, expected_status, expected_code, retryable, attempts in cases:
            with self.subTest(status=status, code=code):
                respond = Mock(
                    return_value=httpx.Response(
                        status,
                        headers={"x-upstream-private": "private-header-value"},
                        json={
                            "code": code,
                            "message": f"raw upstream body {settings.app_id} {settings.secret_code}",
                            "x_request_id": f"echo-{settings.secret_code}",
                        },
                    ),
                )

                provider = TextInEraserProvider(
                    settings,
                    transport=httpx.MockTransport(respond),
                    sleep_fn=lambda _: None,
                )
                try:
                    with TestClient(
                        create_app(AppSettings(textin=settings), eraser_provider=provider)
                    ) as client:
                        response = client.post("/api/v1/erase", files=JPEG_UPLOAD)
                finally:
                    provider.close()
                self.assert_api_error(response, expected_status, expected_code, retryable=retryable)
                self.assertEqual(respond.call_count, attempts)
                self.assertIsNone(response.json()["provider_request_id"])
                self.assertNotIn("x-upstream-private", response.headers)
                for private in (settings.app_id, settings.secret_code, "raw upstream body"):
                    self.assertNotIn(private, response.text)

    def test_configuration_and_unexpected_errors_return_safe_500_envelopes(self) -> None:
        with self.assertRaises(ConfigurationError):
            create_app(AppSettings(), preprocess_concurrency=0)
        with TestClient(
            create_app(AppSettings(eraser_provider="textin", gateway_access_token=OFFLINE_GATEWAY_TOKEN)),
            headers=OPERATOR_HEADERS,
        ) as client:
            response = client.post("/api/v1/erase", files=JPEG_UPLOAD)
            self.assert_api_error(response, 500, "CONFIGURATION_ERROR")

        preprocessor = NoopPreprocessor()
        with (
            patch.object(
                preprocessor, "preprocess", side_effect=RuntimeError("private diagnostic")
            ),
            self.assertLogs("paper_eraser.api.app", level="ERROR") as logs,
            TestClient(create_app(AppSettings(), preprocessor=preprocessor)) as client,
        ):
            response = client.post("/api/v1/erase", files=JPEG_UPLOAD)
        self.assert_api_error(response, 500, "INTERNAL_ERROR")
        self.assertNotIn("private diagnostic", response.text)
        self.assertNotIn("private diagnostic", "\n".join(logs.output))

    def test_login_invite_me_and_logout_with_dual_credentials(self) -> None:
        directory = self.enterContext(TemporaryDirectory())
        db_path = Path(directory) / "auth.db"
        seed_store = SqliteAuthStore(db_path)
        self.addCleanup(seed_store.close)
        password = secrets.token_urlsafe()
        admin = seed_store.create_admin("owner", password)
        _, invite_code = seed_store.create_invite("batch", 1)
        settings = AppSettings(
            auth_db_path=str(db_path), auth_jwt_secret=OFFLINE_JWT_SECRET,
            gateway_access_token=OFFLINE_GATEWAY_TOKEN, api_root_path="/paper-eraser",
        )
        app = create_app(settings, preprocessor=NoopPreprocessor())
        with TestClient(app) as client:
            auth = "/paper-eraser/api/v1/auth"
            login = client.post(f"{auth}/login", json={"username": "owner", "password": password})
            self.assertEqual(login.status_code, 200, login.text)
            self.assertEqual(login.headers["cache-control"], "no-store")
            session = login.json()
            self.assertEqual(set(session), {"access_token", "token_type", "expires_at_epoch_s", "user"})
            self.assertEqual(session["token_type"], "bearer")
            self.assertEqual(session["user"], {
                "id": admin.id, "username": "owner", "role": "admin", "is_active": True,
            })
            jwt_headers = {"Authorization": f"Bearer {session['access_token']}"}
            self.assertEqual(client.get(f"{auth}/me", headers=jwt_headers).json(), session["user"])
            result = client.post("/api/v1/erase", headers=jwt_headers, files=JPEG_UPLOAD)
            self.assertEqual(result.status_code, 200, result.text)
            erased_id = result.json()["erased_artifact_id"]
            self.assertEqual(client.get(f"/api/v1/artifacts/{erased_id}", headers=jwt_headers).status_code, 200)

            for headers in (
                OPERATOR_HEADERS,
                {"Authorization": f"Bearer {OFFLINE_GATEWAY_TOKEN}"},
            ):
                operator = client.get(f"{auth}/me", headers=headers)
                self.assertEqual(operator.json(), {
                    "id": "operator", "username": "operator", "role": "admin", "is_active": True,
                })
                self.assertEqual(
                    client.post(f"{auth}/logout", headers=headers).json(), {"status": "logged_out"}
                )
                self.assertEqual(client.get(f"{auth}/me", headers=headers).status_code, 200)

            invited = client.post(f"{auth}/invite", json={
                "invite_code": f" {invite_code.lower()} ", "device_label": "phone",
            })
            self.assertEqual(invited.status_code, 200, invited.text)
            self.assertEqual(invited.json()["user"]["role"], "tester")
            self.assert_api_error(
                client.post(f"{auth}/invite", json={"invite_code": invite_code}),
                401, "UNAUTHORIZED",
            )
            tester_login = client.post(f"{auth}/login", json={
                "username": invited.json()["user"]["username"], "password": password,
            })
            wrong_password = client.post(f"{auth}/login", json={
                "username": "owner", "password": password + " ",
            })
            missing_user = client.post(f"{auth}/login", json={
                "username": "missing", "password": password,
            })
            self.assert_api_error(tester_login, 401, "UNAUTHORIZED")
            self.assertEqual(tester_login.json(), wrong_password.json())
            self.assertEqual(tester_login.json(), missing_user.json())
            self.assertEqual(client.post(f"{auth}/register").status_code, 404)
            self.assertEqual(client.post(f"{auth}/signup").status_code, 404)

            self.assertEqual(
                client.post(f"{auth}/logout", headers=jwt_headers).json(),
                {"status": "logged_out"},
            )
            self.assert_api_error(
                client.get(f"{auth}/me", headers=jwt_headers), 401, "UNAUTHORIZED"
            )
        with self.assertRaises(sqlite3.ProgrammingError):
            self.owned_auth_stores[-1].list_users()
        self.assertEqual(seed_store.list_users()[0].id, admin.id)

    def test_task_and_artifacts_are_visible_only_to_owner_and_operator(self) -> None:
        store = SqliteAuthStore(":memory:")
        self.addCleanup(store.close)
        _, invite = store.create_invite("batch", 2)
        password = secrets.token_urlsafe()
        store.create_admin("other-admin", password)
        app = create_app(
            AppSettings(auth_jwt_secret=OFFLINE_JWT_SECRET, gateway_access_token=OFFLINE_GATEWAY_TOKEN),
            auth_store=store, preprocessor=NoopPreprocessor(),
        )
        with TestClient(app) as client:
            sessions = [
                client.post("/api/v1/auth/invite", json={"invite_code": invite}),
                client.post("/api/v1/auth/invite", json={"invite_code": invite}),
                client.post("/api/v1/auth/login", json={"username": "other-admin", "password": password}),
            ]
            for session in sessions:
                self.assertEqual(session.status_code, 200)
            owner, other_tester, other_admin = [
                {"Authorization": f"Bearer {session.json()['access_token']}"}
                for session in sessions
            ]
            result = client.post("/api/v1/erase", files=JPEG_UPLOAD, headers=owner)
            self.assertEqual(result.status_code, 200)
            task = result.json()
            resources = [(f"/api/v1/tasks/{task['task_id']}", "TASK_NOT_FOUND")]
            resources.extend(
                (f"/api/v1/artifacts/{task[f'{category}_artifact_id']}", "ARTIFACT_NOT_FOUND")
                for category in ("original", "preprocessed", "erased")
            )
            for path, error in resources:
                with self.subTest(path=path):
                    self.assertEqual(client.get(path, headers=owner).status_code, 200)
                    self.assertEqual(client.get(path, headers=OPERATOR_HEADERS).status_code, 200)
                    for headers in (other_tester, other_admin):
                        self.assert_api_error(client.get(path, headers=headers), 404, error)

    def test_auth_rate_limiter_honors_forwarded_ips_only_from_trusted_peers(self) -> None:
        app = create_app(AppSettings(auth_rate_limit_max_attempts=1))
        dockerfile = Path(__file__).resolve().parents[2] / "Dockerfile"
        trusted_ips = dockerfile.read_text().split("UVICORN_FORWARDED_ALLOW_IPS=", 1)[1].split()[0]
        app.add_middleware(ProxyHeadersMiddleware, trusted_hosts=trusted_ips)

        async def exercise() -> None:
            for peer, expected in (("172.20.0.5", 503), ("198.51.100.5", 429)):
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app, client=(peer, 1234)),
                    base_url="http://testserver",
                ) as client:
                    path = "/api/v1/auth/invite"
                    first = await client.post(path, json={"invite_code": "invalid"}, headers={"X-Forwarded-For": "192.0.2.1"})
                    self.assertEqual(first.status_code, 503)
                    second = await client.post(path, json={"invite_code": "invalid"}, headers={"X-Forwarded-For": "192.0.2.2"})
                    self.assertEqual(second.status_code, expected)

        anyio.run(exercise)

    def test_me_and_logout_reject_oversized_bodies(self) -> None:
        app = create_app(AppSettings(gateway_access_token=OFFLINE_GATEWAY_TOKEN))

        async def oversized() -> AsyncIterator[bytes]:
            yield b"a" * (16 * 1024)
            yield b"b"

        async def exercise() -> None:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://testserver",
            ) as client:
                client.headers.update(OPERATOR_HEADERS)
                for method, action in (("GET", "me"), ("POST", "logout")):
                    path = f"/api/v1/auth/{action}"
                    self.assert_api_error(await client.request(
                        method, path, headers={"Content-Length": "16385"}, content=_unread_upload(),
                    ), 413, "REQUEST_TOO_LARGE")
                    self.assert_api_error(await client.request(
                        method, path, content=oversized(),
                    ), 413, "REQUEST_TOO_LARGE")
                    self.assertEqual((await client.request(method, path)).status_code, 200)

        anyio.run(exercise)

    def test_invalid_and_revoked_jwt_rejected_before_upload_body_read(self) -> None:
        store = SqliteAuthStore(":memory:")
        self.addCleanup(store.close)
        settings = AppSettings(auth_jwt_secret=OFFLINE_JWT_SECRET)
        app = create_app(settings, auth_store=store, preprocessor=NoopPreprocessor())
        _, code = store.create_invite("batch", 1)

        async def exercise() -> None:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                session = await client.post("/api/v1/auth/invite", json={"invite_code": code})
                token = session.json()["access_token"]
                self.assert_api_error(await client.post(
                    "/api/v1/erase", headers={"Authorization": f"Bearer {token}x"},
                    content=_unread_upload(),
                ), 401, "UNAUTHORIZED")
                jwt_headers = {"Authorization": f"Bearer {token}"}
                self.assertEqual((await client.post("/api/v1/auth/logout", headers=jwt_headers)).status_code, 200)
                self.assert_api_error(await client.post(
                    "/api/v1/erase", headers=jwt_headers, content=_unread_upload(),
                ), 401, "UNAUTHORIZED")

        anyio.run(exercise)

    def test_auth_body_is_bounded_and_rate_limit_applies_before_body_or_store(self) -> None:
        store = SqliteAuthStore(":memory:")
        self.addCleanup(store.close)
        app = create_app(
            AppSettings(auth_jwt_secret=OFFLINE_JWT_SECRET, auth_rate_limit_max_attempts=2),
            auth_store=store, preprocessor=NoopPreprocessor(),
        )

        async def oversized() -> AsyncIterator[bytes]:
            yield b"a" * (12 * 1024)
            yield b"b" * (5 * 1024)

        async def exercise() -> None:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                self.assert_api_error(
                    await client.post("/api/v1/auth/login", content=oversized()),
                    413, "REQUEST_TOO_LARGE",
                )
                self.assert_api_error(
                    await client.post("/api/v1/auth/invite", headers={"Content-Length": "16385"},
                                      content=_unread_upload()),
                    413, "REQUEST_TOO_LARGE",
                )
                limited = await client.post(
                    "/api/v1/auth/login", headers={"X-Forwarded-For": "192.0.2.1"},
                    content=_unread_upload(),
                )
                self.assert_api_error(limited, 429, "RATE_LIMITED", retryable=True)
                self.assertGreater(int(limited.headers["retry-after"]), 0)

        with (
            patch.object(store, "authenticate_password") as authenticate,
            patch.object(store, "redeem_invite_code") as redeem,
        ):
            anyio.run(exercise)
            authenticate.assert_not_called()
            redeem.assert_not_called()

    def test_unconfigured_mock_accepts_business_requests_but_auth_stays_protected(self) -> None:
        with TestClient(create_app(AppSettings())) as client:
            self.assert_api_error(client.get("/api/v1/auth/me"), 401, "UNAUTHORIZED")
            self.assert_api_error(client.post("/api/v1/auth/logout"), 401, "UNAUTHORIZED")
            self.assertEqual(client.post("/api/v1/erase", files=JPEG_UPLOAD).status_code, 200)
            self.assertEqual(client.post("/api/v1/auth/invite", json={"invite_code": "invalid"}).status_code, 503)

    def test_auth_settings_reject_invalid_numeric_bounds(self) -> None:
        defaults = AppSettings.from_env({})
        self.assertEqual(defaults.auth_db_path, DEFAULT_AUTH_DB_PATH)
        self.assertEqual(defaults.auth_token_ttl_seconds, 604800)
        for key, value in (
            ("AUTH_TOKEN_TTL_SECONDS", "59"),
            ("AUTH_RATE_LIMIT_MAX_ATTEMPTS", "0"),
            ("AUTH_RATE_LIMIT_WINDOW_SECONDS", "nan"),
        ):
            with self.subTest(key=key), self.assertRaisesRegex(ConfigurationError, key):
                AppSettings.from_env({key: value})
