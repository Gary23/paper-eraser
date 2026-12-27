"""Architecture contract tests: imports, protocols, config security, TextIn error mapping."""

from __future__ import annotations

import base64
import os
import sys
import tempfile
import traceback
import unittest
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import httpx

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_SRC = REPO_ROOT / "backend" / "src"
if str(BACKEND_SRC) not in sys.path:
    sys.path.insert(0, str(BACKEND_SRC))

from paper_eraser.adapters import (
    InMemoryArtifactStore,
    InMemoryTaskResultStore,
    MockEraserProvider,
    NoopPreprocessor,
    OpenCVPreprocessor,
    TextInEraserProvider,
    decode_textin_image_base64,
)
from paper_eraser.config import (
    DEFAULT_TEXTIN_ENDPOINT,
    AppSettings,
    TextInSettings,
    load_dotenv_into_env,
)
from paper_eraser.domain import (
    ArtifactNotFoundError,
    ClientUploadConstraints,
    ConfigurationError,
    EraseTaskRequest,
    ImageFormat,
    ImagePayload,
    InsufficientBalanceError,
    InvalidImageError,
    PreprocessOptions,
    ProviderAuthError,
    ProviderClientError,
    ProviderResponseInvalidError,
    ProviderTransientError,
    TaskNotFoundError,
)
from paper_eraser.pipeline import ErasePipeline
from paper_eraser.ports import (
    ArtifactStore,
    EraserProvider,
    ImagePreprocessor,
    TaskResultStore,
)


class TestPortProtocolConformance(unittest.TestCase):
    """Verify every adapter stub satisfies its Hexagonal Port Protocol."""

    def test_preprocessors_implement_protocol(self) -> None:
        self.assertIsInstance(NoopPreprocessor(), ImagePreprocessor)
        self.assertIsInstance(OpenCVPreprocessor(), ImagePreprocessor)

    def test_providers_implement_protocol(self) -> None:
        self.assertIsInstance(MockEraserProvider(), EraserProvider)
        self.assertIsInstance(TextInEraserProvider(TextInSettings()), EraserProvider)

    def test_storage_implements_protocol(self) -> None:
        self.assertIsInstance(InMemoryArtifactStore(), ArtifactStore)
        self.assertIsInstance(InMemoryTaskResultStore(), TaskResultStore)


class TestSecurityAndConfigContracts(unittest.TestCase):
    """Verify secret redaction, safe defaults, and repository config templates."""

    def test_default_settings_use_mock_provider_and_empty_secrets(self) -> None:
        settings = AppSettings.from_env({})
        self.assertEqual(settings.eraser_provider, "mock")
        self.assertEqual(settings.public_base_url, "")
        self.assertEqual(settings.build_artifact_url_prefix(), "/api/v1/artifacts")
        self.assertEqual(settings.textin.endpoint, DEFAULT_TEXTIN_ENDPOINT)
        self.assertEqual(settings.textin.app_id, "")
        self.assertEqual(settings.textin.secret_code, "")

    def test_public_base_url_builds_absolute_artifact_prefix(self) -> None:
        settings = AppSettings.from_env({"PUBLIC_BASE_URL": "https://api.example.com/"})
        self.assertEqual(settings.public_base_url, "https://api.example.com")
        self.assertEqual(
            settings.build_artifact_url_prefix(),
            "https://api.example.com/api/v1/artifacts",
        )

    def test_mobile_image_format_and_upload_constraints_contract(self) -> None:
        self.assertEqual(ImageFormat.HEIC.mime_type, "image/heic")
        self.assertFalse(ImageFormat.HEIC.is_normalized_output_format)
        self.assertTrue(ImageFormat.JPEG.is_normalized_output_format)
        self.assertTrue(ImageFormat.PNG.is_normalized_output_format)

        constraints = AppSettings.from_env({}).preprocess.to_upload_constraints()
        self.assertIsInstance(constraints, ClientUploadConstraints)
        self.assertIn(ImageFormat.HEIC, constraints.accepted_input_formats)
        self.assertEqual(
            constraints.normalized_output_formats,
            (ImageFormat.JPEG, ImageFormat.PNG),
        )
        self.assertEqual(constraints.recommended_max_long_edge_px, 2400)
        self.assertTrue(constraints.recommend_client_exif_orient)

    def test_textin_settings_repr_redacts_secrets(self) -> None:
        secret_app = "dummy-app-id-for-redaction-check"
        secret_code = "dummy-secret-code-for-redaction-check"
        settings = TextInSettings(app_id=secret_app, secret_code=secret_code)
        rendered = repr(settings)
        self.assertNotIn(secret_app, rendered)
        self.assertNotIn(secret_code, rendered)
        self.assertIn("***", rendered)

    def test_textin_validate_for_live_call_rejects_empty_credentials(self) -> None:
        with self.assertRaises(ConfigurationError):
            TextInSettings(app_id="", secret_code="").validate_for_live_call()

    def test_textin_validate_for_live_call_rejects_untrusted_endpoints(self) -> None:
        bad_endpoints = (
            "http://api.textin.com/ai/service/v1/handwritten_erase",
            "https://evil.example.com/ai/service/v1/handwritten_erase",
            "https://user:pass@api.textin.com/ai/service/v1/handwritten_erase",
            "https://api.textin.com/ai/service/v1/handwritten_erase?token=secret",
        )
        for endpoint in bad_endpoints:
            with (
                self.subTest(endpoint=endpoint),
                self.assertRaises(ConfigurationError),
            ):
                TextInSettings(
                    endpoint=endpoint,
                    app_id="test-app",
                    secret_code="test-secret",
                ).validate_for_live_call()

    def test_dotenv_loads_literal_values_with_optional_override(self) -> None:
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, clear=True):
            path = Path(directory) / ".env"
            self.assertFalse(load_dotenv_into_env(path))
            path.write_text(
                'API_PORT=9123\nAPP_ENV="local # test"\nTEXTIN_SECRET_CODE=\'${LITERAL}\'\n',
                encoding="utf-8",
            )
            os.environ["API_PORT"] = "8081"
            self.assertTrue(load_dotenv_into_env(path))
            settings = AppSettings.from_env()
            self.assertEqual(settings.api_port, 8081)
            self.assertEqual(settings.app_env, "local # test")
            self.assertEqual(settings.textin.secret_code, "${LITERAL}")
            self.assertEqual(AppSettings.from_env({}).api_port, 8000)
            self.assertEqual(AppSettings.from_env({}).textin.secret_code, "")
            self.assertTrue(load_dotenv_into_env(str(path), override=True))
            self.assertEqual(AppSettings.from_env().api_port, 9123)

    def test_env_example_contains_empty_secret_placeholders(self) -> None:
        env_example = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
        self.assertIn("TEXTIN_APP_ID=\n", env_example)
        self.assertIn("TEXTIN_SECRET_CODE=\n", env_example)
        self.assertIn("PUBLIC_BASE_URL=\n", env_example)

    def test_gitignore_protects_env_and_artifacts(self) -> None:
        gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
        self.assertIn(".env\n", gitignore)
        self.assertIn("artifacts/\n", gitignore)
        self.assertIn("*.log\n", gitignore)
        self.assertIn("*.apk\n", gitignore)


class TestTextInAdapterContracts(unittest.TestCase):
    """Verify TextIn contract parsing & fail-fast vs retryable error mapping offline."""

    def setUp(self) -> None:
        self.provider = TextInEraserProvider(
            TextInSettings(
                app_id="test-placeholder-id",
                secret_code="test-placeholder-secret",
            )
        )
        self.addCleanup(self.provider.close)

    def test_build_headers_matches_textin_spec(self) -> None:
        headers = self.provider.build_headers()
        self.assertEqual(headers["x-ti-app-id"], "test-placeholder-id")
        self.assertEqual(headers["x-ti-secret-code"], "test-placeholder-secret")
        self.assertEqual(headers["Content-Type"], "application/octet-stream")

    def test_decode_base64_handles_raw_and_data_uri_prefix(self) -> None:
        raw_bytes = b"\xff\xd8\xff\xe0fake-jpeg-bytes"
        encoded = base64.b64encode(raw_bytes).decode("ascii")
        self.assertEqual(decode_textin_image_base64(encoded), raw_bytes)
        self.assertEqual(
            decode_textin_image_base64(f"data:image/jpeg;base64,{encoded}"),
            raw_bytes,
        )

    def test_parse_response_success(self) -> None:
        expected_bytes = b"erased-paper-bytes"
        payload = {
            "code": 200,
            "message": "success",
            "duration": 2598,
            "x_request_id": "req-textin-001",
            "result": {"image": base64.b64encode(expected_bytes).decode("ascii")},
        }
        output = self.provider.parse_response_payload(
            payload,
            expected_format=ImageFormat.JPEG,
            width=1200,
            height=1600,
        )
        self.assertEqual(output.provider_name, "textin")
        self.assertEqual(output.provider_request_id, "req-textin-001")
        self.assertEqual(output.provider_duration_ms, 2598)
        self.assertEqual(output.image.content, expected_bytes)

    def test_parse_response_maps_40003_to_fail_fast_insufficient_balance(self) -> None:
        payload = {
            "code": 40003,
            "message": "insufficient balance",
            "x_request_id": "req-bal-40003",
        }
        with self.assertRaises(InsufficientBalanceError) as ctx:
            self.provider.parse_response_payload(payload)
        self.assertFalse(ctx.exception.retryable)
        self.assertEqual(ctx.exception.provider_request_id, "req-bal-40003")

    def test_parse_response_maps_auth_and_client_errors_as_non_retryable(self) -> None:
        with self.assertRaises(ProviderAuthError) as auth_ctx:
            self.provider.parse_response_payload(
                {"code": 40101, "message": "invalid credentials", "x_request_id": "req-auth"}
            )
        self.assertFalse(auth_ctx.exception.retryable)

        with self.assertRaises(ProviderClientError) as client_ctx:
            self.provider.parse_response_payload(
                {"code": 40001, "message": "bad image", "x_request_id": "req-400"}
            )
        self.assertFalse(client_ctx.exception.retryable)

    def test_parse_response_maps_5xx_to_retryable_transient_error(self) -> None:
        with self.assertRaises(ProviderTransientError) as ctx:
            self.provider.parse_response_payload(
                {"code": 50001, "message": "upstream timeout", "x_request_id": "req-500"}
            )
        self.assertTrue(ctx.exception.retryable)

    def test_parse_response_rejects_malformed_body(self) -> None:
        with self.assertRaises(ProviderResponseInvalidError):
            self.provider.parse_response_payload({"code": 200, "result": {}})

    def test_skeleton_stubs_raise_not_implemented_offline(self) -> None:
        sample = ImagePayload(content=b"bytes", image_format=ImageFormat.JPEG)
        with self.assertRaises(NotImplementedError):
            OpenCVPreprocessor().preprocess(sample, PreprocessOptions())


class TestTextInHTTPTransport(unittest.TestCase):
    settings = TextInSettings(
        endpoint=DEFAULT_TEXTIN_ENDPOINT,
        app_id="fixture-app-id",
        secret_code="fixture-secret-code",
        timeout_seconds=31,
        retry_backoff_seconds=0.25,
    )
    image = ImagePayload(
        content=b"normalized-image", image_format=ImageFormat.PNG, width=40, height=60,
    )

    def setUp(self) -> None:
        self.requests: list[httpx.Request] = []
        self.waits: list[float] = []

    def provider(
        self, reply: httpx.Response | Callable[[httpx.Request], httpx.Response],
        *,
        settings: TextInSettings | None = None,
    ) -> TextInEraserProvider:
        def record(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            return reply(request) if callable(reply) else reply

        provider = TextInEraserProvider(
            settings or self.settings,
            transport=httpx.MockTransport(record),
            sleep_fn=self.waits.append,
        )
        self.addCleanup(provider.close)
        return provider

    @staticmethod
    def success_response() -> httpx.Response:
        return httpx.Response(200, json={
            "code": 200,
            "duration": 42,
            "x_request_id": "req-success",
            "result": {"image": "ZXJhc2Vk"},
        })

    def test_success_sends_binary_and_logs_safe_diagnostics(self) -> None:
        provider = self.provider(self.success_response())
        with self.assertLogs(TextInEraserProvider.__module__, level="INFO") as captured:
            output = provider.erase(self.image)
        self.assertEqual(len(self.requests), 1)
        request = self.requests[0]
        self.assertEqual(request.method, "POST")
        self.assertEqual(str(request.url), self.settings.endpoint)
        self.assertEqual(request.headers["x-ti-app-id"], self.settings.app_id)
        self.assertEqual(request.headers["x-ti-secret-code"], self.settings.secret_code)
        self.assertEqual(request.headers["content-type"], "application/octet-stream")
        self.assertEqual(request.content, self.image.content)
        self.assertEqual(request.extensions["timeout"], dict.fromkeys(
            ("connect", "read", "write", "pool"), self.settings.timeout_seconds,
        ))
        self.assertEqual(output.image, replace(self.image, content=b"erased"))
        self.assertEqual(output.provider_request_id, "req-success")
        self.assertEqual(output.provider_duration_ms, 42)
        self.assertEqual(self.waits, [])
        self.assertEqual(len(captured.records), 1)
        fields = vars(captured.records[0])
        self.assertEqual(fields["provider"], "textin")
        self.assertEqual(fields["attempt"], 1)
        self.assertEqual(fields["duration_ms"], 42)
        self.assertIn("x_request_id=req-success", captured.output[0])
        self.assertNotIn(self.settings.app_id, captured.output[0])
        self.assertNotIn(self.settings.secret_code, captured.output[0])

    def test_balance_auth_and_client_errors_fail_fast(self) -> None:
        for status, code, exception in (
            (200, 40003, InsufficientBalanceError),
            (400, 40003, InsufficientBalanceError),
            (503, 40003, InsufficientBalanceError),
            (401, None, ProviderAuthError),
            (403, None, ProviderAuthError),
            (200, 40199, ProviderAuthError),
            (400, 40399, ProviderAuthError),
            (400, None, ProviderClientError),
            (400, 50001, ProviderClientError),
            (200, 40001, ProviderClientError),
        ):
            with self.subTest(status=status, code=code):
                self.requests.clear()
                response = httpx.Response(
                    status, json={"code": code, "x_request_id": "req-failed"},
                )
                provider = self.provider(response)
                with self.assertRaises(exception) as ctx:
                    provider.erase(self.image)
                self.assertEqual(ctx.exception.provider_request_id, "req-failed")
                self.assertEqual(len(self.requests), 1)
                self.assertEqual(self.waits, [])

    def test_http_502_then_timeout_retry_and_recover(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if len(self.requests) == 1:
                return httpx.Response(502, text="Bad Gateway")
            if len(self.requests) == 2:
                raise httpx.ReadTimeout("read timeout", request=request)
            return self.success_response()

        output = self.provider(handler).erase(self.image)
        self.assertEqual(output.image.content, b"erased")
        self.assertEqual(len(self.requests), 3)
        self.assertEqual(self.waits, [0.25, 0.5])

    def test_textin_5xxxx_retries_until_exhausted(self) -> None:
        provider = self.provider(lambda _: httpx.Response(
            200, json={"code": 50001, "x_request_id": "req-exhausted"},
        ))
        with self.assertRaises(ProviderTransientError) as ctx:
            provider.erase(self.image)
        self.assertEqual(ctx.exception.provider_request_id, "req-exhausted")
        self.assertEqual(len(self.requests), 3)
        self.assertEqual(self.waits, [0.25, 0.5])

    def test_terminal_timeout_exposes_only_safe_error(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout(self.settings.secret_code, request=request)

        provider = self.provider(handler, settings=replace(self.settings, max_retries=0))
        with self.assertRaises(ProviderTransientError) as ctx:
            provider.erase(self.image)
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.waits, [])
        self.assertNotIn(self.settings.secret_code, "".join(traceback.format_exception(ctx.exception)))

    def test_exceptions_and_logs_omit_echoed_credentials(self) -> None:
        credentials = f"{self.settings.app_id} {self.settings.secret_code}"

        def handler(request: httpx.Request) -> httpx.Response:
            if len(self.requests) == 1:
                raise httpx.ConnectError(credentials, request=request)
            return httpx.Response(400, json={
                "code": 40001, "message": credentials, "x_request_id": credentials,
            })

        provider = self.provider(handler)
        with (
            self.assertLogs(TextInEraserProvider.__module__) as captured,
            self.assertRaises(ProviderClientError) as ctx,
        ):
            provider.erase(self.image)
        self.assertIsNone(ctx.exception.provider_request_id)
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(self.waits, [0.25])
        diagnostics = "\n".join(captured.output + traceback.format_exception(ctx.exception))
        self.assertNotIn(self.settings.app_id, diagnostics)
        self.assertNotIn(self.settings.secret_code, diagnostics)

    def test_malformed_response_fails_fast(self) -> None:
        for content in (
            b"{broken",
            b"[]",
            b'{"code":200,"result":{"image":"data:image/png;base64,"}}',
            b'{"code":200,"result":{"image":"ZXJhc2Vk"},"duration":[]}',
        ):
            with self.subTest(content=content):
                self.requests.clear()
                response = httpx.Response(200, content=content)
                provider = self.provider(response)
                with self.assertRaises(ProviderResponseInvalidError):
                    provider.erase(self.image)
                self.assertEqual(len(self.requests), 1)
                self.assertEqual(self.waits, [])

    def test_configuration_and_input_validation_precede_http(self) -> None:
        provider = self.provider(lambda _: self.success_response())
        for invalid_image in (
            replace(self.image, content=b""),
            replace(self.image, image_format=ImageFormat.HEIC),
        ):
            with self.assertRaises(InvalidImageError):
                provider.erase(invalid_image)
        missing_credentials = self.provider(
            lambda _: self.success_response(), settings=TextInSettings(),
        )
        with self.assertRaises(ConfigurationError):
            missing_credentials.erase(self.image)
        self.assertEqual(self.requests, [])
        self.assertEqual(self.waits, [])


class FakeClock:
    now = 100.0

    def __call__(self) -> float:
        return self.now


class TestInMemoryExpiration(unittest.TestCase):
    def test_artifact_ttl_prunes_on_access_save_and_explicit_purge(self) -> None:
        clock = FakeClock()
        store = InMemoryArtifactStore(ttl_seconds=10, clock=clock)
        image = ImagePayload(content=b"test-image", image_format=ImageFormat.JPEG)
        first = store.save(image, category=" Original ")
        self.assertTrue(first.startswith("original_"))
        clock.now += 9
        self.assertEqual(store.get(first), image)
        second = store.save(image, category="erased")
        clock.now += 1
        with self.assertRaises(ArtifactNotFoundError):
            store.get(first)
        clock.now += 9
        self.assertEqual(store.purge_expired(), 1)
        third = store.save(image, category="erased")
        clock.now += 10
        fourth = store.save(image, category="erased")
        self.assertEqual(store.purge_expired(), 0)
        self.assertEqual(store.count(), 1)
        store.delete(third)
        store.delete(fourth)
        self.assertEqual(store.count(), 0)
        with self.assertRaises(ArtifactNotFoundError):
            store.get(second)

    def test_task_ttl_refreshes_on_save_and_expires_at_deadline(self) -> None:
        clock = FakeClock()
        store = InMemoryTaskResultStore(ttl_seconds=10, clock=clock)
        pipeline = ErasePipeline.create_phase1_default(
            preprocessor=NoopPreprocessor(),
            eraser_provider=MockEraserProvider(),
            artifact_store=InMemoryArtifactStore(),
        )
        result = pipeline.execute(EraseTaskRequest(
            image=ImagePayload(content=b"test-image", image_format=ImageFormat.JPEG),
        ))
        store.save_task_result(result)
        old_result = replace(result, task_id="old-task")
        store.save_task_result(old_result)
        clock.now += 9
        self.assertEqual(store.get_task_result(result.task_id), result)
        store.save_task_result(result)
        clock.now += 1
        self.assertEqual(store.purge_expired(), 1)
        self.assertEqual(store.get_task_result(result.task_id), result)
        clock.now += 9
        with self.assertRaises(TaskNotFoundError):
            store.get_task_result(result.task_id)
        self.assertEqual(store.count(), 0)
        store.delete_task_result(old_result.task_id)

    def test_artifact_store_evicts_oldest_when_byte_budget_exceeded(self) -> None:
        store = InMemoryArtifactStore(ttl_seconds=60, max_items=10, max_total_bytes=12)
        first = store.save(ImagePayload(content=b"12345", image_format=ImageFormat.JPEG), category="a")
        second = store.save(ImagePayload(content=b"12345", image_format=ImageFormat.JPEG), category="b")
        third = store.save(ImagePayload(content=b"12345", image_format=ImageFormat.JPEG), category="c")
        with self.assertRaises(ArtifactNotFoundError):
            store.get(first)
        self.assertEqual(store.get(second).content, b"12345")
        self.assertEqual(store.get(third).content, b"12345")
        self.assertEqual(store.total_bytes(), 10)


if __name__ == "__main__":
    unittest.main()
