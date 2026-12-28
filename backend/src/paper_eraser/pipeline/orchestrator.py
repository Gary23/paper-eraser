"""Phase 1 erasure pipeline orchestrator.

Execution flow for ``EraseMode.RAW_ERASE``:
    1. Validate raw uploaded image payload.
    2. Persist original artifact (for audit/diagnostics).
    3. Run independent ``ImagePreprocessor`` (orientation + crop/dewarp + normalize).
    4. Persist canonical ``preprocessed`` artifact (Manual Brush Fallback restore source).
    5. Invoke ``EraserProvider`` (TextIn in production, Mock in tests) on preprocessed bytes.
    6. Persist ``erased`` artifact and assemble ``ManualFallbackBundle``.
"""

from __future__ import annotations

import time
import uuid

from paper_eraser.domain.enums import EraseMode, TaskStatus
from paper_eraser.domain.errors import InvalidImageError, TaskConflictError, TaskNotFoundError
from paper_eraser.domain.models import (
    EraseTaskRequest,
    EraseTaskResult,
    ManualFallbackBundle,
)
from paper_eraser.pipeline.registry import ModeStrategyRegistry
from paper_eraser.ports.artifact_store import ArtifactStore, TaskResultStore
from paper_eraser.ports.eraser_provider import EraserProvider
from paper_eraser.ports.preprocessor import ImagePreprocessor


class RawEraseStrategy:
    """Phase 1 strategy implementing ``EraseMode.RAW_ERASE``."""

    mode: EraseMode = EraseMode.RAW_ERASE

    def __init__(
        self,
        *,
        preprocessor: ImagePreprocessor,
        eraser_provider: EraserProvider,
        artifact_store: ArtifactStore,
        task_store: TaskResultStore | None = None,
    ) -> None:
        self._preprocessor = preprocessor
        self._eraser_provider = eraser_provider
        self._artifact_store = artifact_store
        self._task_store = task_store

    def run(self, request: EraseTaskRequest) -> EraseTaskResult:
        """Execute Stage 1 (Preprocess) -> Stage 2 (Erase) -> Stage 3 (Bundle)."""
        if not request.image.content:
            raise InvalidImageError("Uploaded image payload cannot be empty.")

        if request.task_id is not None and self._task_store is not None:
            try:
                self._task_store.get_task_result(request.task_id, allow_cross_owner=True)
            except TaskNotFoundError:
                pass
            else:
                raise TaskConflictError(request.task_id)

        start_ns = time.perf_counter_ns()
        task_id = request.task_id or f"task_{uuid.uuid4().hex[:12]}"
        saved_artifact_ids: list[str] = []

        try:
            # Persist raw upload separately from canonical preprocessed base.
            original_artifact_id = self._artifact_store.save(
                request.image,
                category="original",
                owner_user_id=request.owner_user_id,
            )
            saved_artifact_ids.append(original_artifact_id)

            # Stage 1: Independent preprocessing (orientation + crop/dewarp + normalization).
            preprocess_result = self._preprocessor.preprocess(
                request.image,
                request.preprocess_options,
            )
            preprocessed_artifact_id = self._artifact_store.save(
                preprocess_result.image,
                category="preprocessed",
                owner_user_id=request.owner_user_id,
            )
            saved_artifact_ids.append(preprocessed_artifact_id)

            # Stage 2: Handwriting erasure via decoupled EraserProvider (TextIn / Mock).
            erase_output = self._eraser_provider.erase(preprocess_result.image)
            erased_artifact_id = self._artifact_store.save(
                erase_output.image,
                category="erased",
                owner_user_id=request.owner_user_id,
            )
            saved_artifact_ids.append(erased_artifact_id)
        except Exception:
            for artifact_id in saved_artifact_ids:
                self._artifact_store.delete(artifact_id)
            raise

        # Stage 3: Assemble pixel-aligned Manual Brush Fallback bundle.
        fallback_bundle = ManualFallbackBundle(
            erased_artifact_id=erased_artifact_id,
            restore_source_artifact_id=preprocessed_artifact_id,
            coordinate_space=preprocess_result.coordinate_space,
        )

        total_duration_ms = int((time.perf_counter_ns() - start_ns) / 1_000_000)

        result = EraseTaskResult(
            task_id=task_id,
            mode=self.mode,
            status=TaskStatus.COMPLETED,
            original_artifact_id=original_artifact_id,
            preprocessed_artifact_id=preprocessed_artifact_id,
            erased_artifact_id=erased_artifact_id,
            fallback_bundle=fallback_bundle,
            provider_name=erase_output.provider_name,
            provider_request_id=erase_output.provider_request_id,
            preprocess_duration_ms=preprocess_result.duration_ms,
            provider_duration_ms=erase_output.provider_duration_ms,
            total_duration_ms=total_duration_ms,
            owner_user_id=request.owner_user_id,
        )
        if self._task_store is not None:
            try:
                self._task_store.save_task_result(result, allow_overwrite=False)
            except Exception:
                for artifact_id in saved_artifact_ids:
                    self._artifact_store.delete(artifact_id)
                raise
        return result


class ErasePipeline:
    """Top-level pipeline facade dispatching requests by ``EraseMode``."""

    def __init__(
        self,
        registry: ModeStrategyRegistry,
        *,
        task_store: TaskResultStore | None = None,
    ) -> None:
        self._registry = registry
        self._task_store = task_store

    @classmethod
    def create_phase1_default(
        cls,
        *,
        preprocessor: ImagePreprocessor,
        eraser_provider: EraserProvider,
        artifact_store: ArtifactStore,
        task_store: TaskResultStore | None = None,
    ) -> ErasePipeline:
        """Build a Phase 1 pipeline with ONLY ``EraseMode.RAW_ERASE`` registered.

        TODO(phase2): Register ``ReconstructModeStrategy`` for ``EraseMode.RECONSTRUCT``
        when Phase 2 dual-mode work begins (do NOT implement in Phase 1).
        """
        registry = ModeStrategyRegistry()
        registry.register(
            RawEraseStrategy(
                preprocessor=preprocessor,
                eraser_provider=eraser_provider,
                artifact_store=artifact_store,
                task_store=task_store,
            )
        )
        return cls(registry=registry, task_store=task_store)

    @property
    def supported_modes(self) -> tuple[EraseMode, ...]:
        return self._registry.supported_modes()

    def execute(self, request: EraseTaskRequest) -> EraseTaskResult:
        """Dispatch an erasure task to the strategy matching ``request.mode``."""
        strategy = self._registry.resolve(request.mode)
        return strategy.run(request)

    def get_task_result(
        self, task_id: str, *, owner_user_id: str | None = None, allow_cross_owner: bool = False,
    ) -> EraseTaskResult:
        """Recover an ephemeral task result by ID (for mobile background resume)."""
        if self._task_store is None:
            raise TaskNotFoundError(task_id)
        return self._task_store.get_task_result(
            task_id, owner_user_id=owner_user_id, allow_cross_owner=allow_cross_owner,
        )
