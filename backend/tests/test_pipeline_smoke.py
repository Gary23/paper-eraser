"""End-to-end skeleton pipeline & gateway smoke tests (zero external dependencies)."""

from __future__ import annotations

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
)
from paper_eraser.api import EraseGatewayController  # noqa: E402
from paper_eraser.domain import (  # noqa: E402
    BrushToolKind,
    CanonicalCoordinateSpace,
    ClientUploadConstraints,
    EraseMode,
    EraseTaskRequest,
    ImageFormat,
    ImagePayload,
    InvalidImageError,
    PreprocessOptions,
    PreprocessResult,
    ProviderEraseOutput,
    TaskNotFoundError,
    TaskStatus,
    UnsupportedModeError,
)
from paper_eraser.pipeline import ErasePipeline  # noqa: E402


class RecordingPreprocessor:
    """Spy preprocessor verifying Stage 1 executes before Stage 2."""

    def __init__(self, call_log: list[str]) -> None:
        self._call_log = call_log

    @property
    def name(self) -> str:
        return "recording-preprocessor"

    def preprocess(
        self,
        image: ImagePayload,
        options: PreprocessOptions,
    ) -> PreprocessResult:
        self._call_log.append("preprocess")
        transformed = ImagePayload(
            content=b"preprocessed:" + image.content,
            image_format=options.target_format,
            width=1240,
            height=1754,
            filename=image.filename,
        )
        return PreprocessResult(
            image=transformed,
            coordinate_space=CanonicalCoordinateSpace(
                width=1240,
                height=1754,
                rotation_applied_degrees=90,
                cropped=True,
                dewarped=True,
                scale_factor=0.8,
            ),
            duration_ms=42,
        )


class RecordingEraserProvider:
    """Spy provider asserting it receives preprocessed bytes from Stage 1."""

    def __init__(self, call_log: list[str]) -> None:
        self._call_log = call_log

    @property
    def provider_name(self) -> str:
        return "recording-mock"

    def erase(self, preprocessed_image: ImagePayload) -> ProviderEraseOutput:
        self._call_log.append("erase")
        if not preprocessed_image.content.startswith(b"preprocessed:"):
            raise AssertionError("EraserProvider must receive preprocessed image bytes!")
        return ProviderEraseOutput(
            image=ImagePayload(
                content=b"erased:" + preprocessed_image.content,
                image_format=preprocessed_image.image_format,
                width=preprocessed_image.width,
                height=preprocessed_image.height,
            ),
            provider_name=self.provider_name,
            provider_request_id="spy-req-001",
            provider_duration_ms=150,
        )


class TestPhase1PipelineSmoke(unittest.TestCase):
    """Smoke tests for Phase 1 RAW_ERASE pipeline, Fallback bundle, and Phase 2 seam."""

    def test_pipeline_runs_preprocessor_before_eraser_and_builds_fallback_bundle(self) -> None:
        call_log: list[str] = []
        store = InMemoryArtifactStore()
        pipeline = ErasePipeline.create_phase1_default(
            preprocessor=RecordingPreprocessor(call_log),
            eraser_provider=RecordingEraserProvider(call_log),
            artifact_store=store,
        )

        request = EraseTaskRequest(
            image=ImagePayload(
                content=b"raw-phone-photo",
                image_format=ImageFormat.JPEG,
                filename="math_page.jpg",
            ),
            mode=EraseMode.RAW_ERASE,
        )
        result = pipeline.execute(request)

        # Stage ordering: Preprocessor MUST run strictly before EraserProvider.
        self.assertEqual(call_log, ["preprocess", "erase"])
        self.assertEqual(result.status, TaskStatus.COMPLETED)
        self.assertEqual(result.mode, EraseMode.RAW_ERASE)
        self.assertEqual(store.count(), 3)

        # Manual Brush Fallback restore source MUST point to the aligned preprocessed artifact.
        self.assertEqual(
            result.fallback_bundle.restore_source_artifact_id,
            result.preprocessed_artifact_id,
        )
        self.assertEqual(
            result.fallback_bundle.erased_artifact_id,
            result.erased_artifact_id,
        )
        self.assertEqual(
            result.fallback_bundle.supported_tools,
            (BrushToolKind.MANUAL_ERASE, BrushToolKind.RESTORE_ORIGINAL),
        )
        self.assertEqual(result.fallback_bundle.coordinate_space.rotation_applied_degrees, 90)
        self.assertTrue(result.fallback_bundle.coordinate_space.cropped)

    def test_phase2_reconstruct_mode_is_reserved_and_rejected_in_phase1(self) -> None:
        pipeline = ErasePipeline.create_phase1_default(
            preprocessor=NoopPreprocessor(),
            eraser_provider=MockEraserProvider(),
            artifact_store=InMemoryArtifactStore(),
        )
        self.assertEqual(pipeline.supported_modes, (EraseMode.RAW_ERASE,))

        request = EraseTaskRequest(
            image=ImagePayload(content=b"raw-photo", image_format=ImageFormat.PNG),
            mode=EraseMode.RECONSTRUCT,
        )
        with self.assertRaises(UnsupportedModeError):
            pipeline.execute(request)

    def test_empty_image_is_rejected(self) -> None:
        pipeline = ErasePipeline.create_phase1_default(
            preprocessor=NoopPreprocessor(),
            eraser_provider=MockEraserProvider(),
            artifact_store=InMemoryArtifactStore(),
        )
        with self.assertRaises(InvalidImageError):
            pipeline.execute(
                EraseTaskRequest(
                    image=ImagePayload(content=b"", image_format=ImageFormat.JPEG)
                )
            )

    def test_gateway_controller_roundtrip_and_artifact_lookup(self) -> None:
        store = InMemoryArtifactStore()
        provider = MockEraserProvider()
        pipeline = ErasePipeline.create_phase1_default(
            preprocessor=NoopPreprocessor(),
            eraser_provider=provider,
            artifact_store=store,
        )
        controller = EraseGatewayController(
            pipeline=pipeline,
            artifact_store=store,
            provider_name=provider.provider_name,
        )

        health = controller.get_health()
        self.assertEqual(health.status, "ok")
        self.assertEqual(health.supported_modes, ("raw_erase",))
        self.assertEqual(health.artifact_url_prefix, "/api/v1/artifacts")
        self.assertIn("heic", health.upload_constraints.accepted_input_formats)
        self.assertEqual(
            health.upload_constraints.normalized_output_formats,
            ("jpeg", "png"),
        )

        dto = controller.submit_erase(
            content=b"fake-paper-jpeg",
            image_format=ImageFormat.JPEG,
            filename="page1.jpg",
        )
        serialized = dto.to_dict()
        self.assertEqual(serialized["mode"], "raw_erase")
        self.assertTrue(
            serialized["fallback"]["erased_image_url"].startswith("/api/v1/artifacts/")
        )
        self.assertTrue(
            serialized["fallback"]["restore_source_image_url"].startswith("/api/v1/artifacts/")
        )
        # Ensure artifacts are retrievable via gateway
        erased_img = controller.get_artifact(dto.erased_artifact_id)
        restore_img = controller.get_artifact(dto.fallback.restore_source_artifact_id)
        self.assertEqual(erased_img.content, b"fake-paper-jpeg")
        self.assertEqual(restore_img.content, b"fake-paper-jpeg")

    def test_gateway_mobile_public_base_url_and_background_task_recovery(self) -> None:
        artifact_store = InMemoryArtifactStore()
        task_store = InMemoryTaskResultStore()
        provider = MockEraserProvider()
        pipeline = ErasePipeline.create_phase1_default(
            preprocessor=NoopPreprocessor(),
            eraser_provider=provider,
            artifact_store=artifact_store,
            task_store=task_store,
        )
        controller = EraseGatewayController(
            pipeline=pipeline,
            artifact_store=artifact_store,
            provider_name=provider.provider_name,
            public_base_url="https://api.paper-eraser.example/",
            upload_constraints=ClientUploadConstraints(
                max_upload_bytes=6 * 1024 * 1024,
                recommended_max_long_edge_px=2048,
            ),
        )

        health = controller.get_health()
        self.assertEqual(
            health.artifact_url_prefix,
            "https://api.paper-eraser.example/api/v1/artifacts",
        )
        self.assertEqual(health.upload_constraints.max_upload_bytes, 6 * 1024 * 1024)
        self.assertEqual(health.upload_constraints.recommended_max_long_edge_px, 2048)

        # Simulate Android client supplying a pre-generated task_id for background recovery
        submitted = controller.submit_erase(
            content=b"fake-heic-photo",
            image_format=ImageFormat.HEIC,
            filename="IMG_2026.heic",
            task_id="android_task_001",
        )
        self.assertEqual(submitted.task_id, "android_task_001")
        self.assertTrue(
            submitted.fallback.erased_image_url.startswith(
                "https://api.paper-eraser.example/api/v1/artifacts/"
            )
        )

        # App returns from background and polls GET /api/v1/tasks/{task_id}
        recovered = controller.get_task("android_task_001")
        self.assertEqual(recovered.task_id, submitted.task_id)
        self.assertEqual(recovered.erased_artifact_id, submitted.erased_artifact_id)
        self.assertEqual(
            recovered.fallback.restore_source_image_url,
            submitted.fallback.restore_source_image_url,
        )

        with self.assertRaises(TaskNotFoundError):
            controller.get_task("task_missing")


if __name__ == "__main__":
    unittest.main()
