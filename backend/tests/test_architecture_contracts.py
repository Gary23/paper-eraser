"""Architecture contract tests: imports, protocols, config security, TextIn error mapping."""

from __future__ import annotations

import base64
from pathlib import Path
import sys
import unittest

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_SRC = REPO_ROOT / "backend" / "src"
if str(BACKEND_SRC) not in sys.path:
    sys.path.insert(0, str(BACKEND_SRC))

from paper_eraser.adapters import (  # noqa: E402
    InMemoryArtifactStore,
    InMemoryTaskResultStore,
    MockEraserProvider,
    NoopPreprocessor,
    OpenCVPreprocessor,
    TextInEraserProvider,
    decode_textin_image_base64,
)
from paper_eraser.config import (  # noqa: E402
    DEFAULT_TEXTIN_ENDPOINT,
    AppSettings,
    TextInSettings,
)
from paper_eraser.domain import (  # noqa: E402
    ClientUploadConstraints,
    ConfigurationError,
    ImageFormat,
    ImagePayload,
    InsufficientBalanceError,
    PreprocessOptions,
    ProviderAuthError,
    ProviderClientError,
    ProviderResponseInvalidError,
    ProviderTransientError,
)
from paper_eraser.ports import (  # noqa: E402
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
            self.provider.erase(sample)
        with self.assertRaises(NotImplementedError):
            OpenCVPreprocessor().preprocess(sample, PreprocessOptions())


if __name__ == "__main__":
    unittest.main()
