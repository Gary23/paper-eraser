"""Backend HTTP Gateway controller contract skeleton.

Security boundary (docs/kb/03-textin-api-and-security.md):
  All clients (Android native app and shared contract consumers) MUST call ONLY
  these backend endpoints and NEVER contact TextIn API directly.

HTTP endpoints (bound to FastAPI in ``paper_eraser.api.app``):
  - GET  /api/v1/health                  -> service readiness, upload constraints & URL prefix
  - POST /api/v1/erase                   -> upload paper photo, run Phase 1 pipeline
  - GET  /api/v1/tasks/{task_id}         -> recover task result after mobile background resume
  - GET  /api/v1/artifacts/{artifact_id} -> stream ephemeral preprocessed/erased image
"""

from __future__ import annotations

from paper_eraser.api.schemas import (
    ClientUploadConstraintsDTO,
    EraseResponseDTO,
    HealthStatusDTO,
)
from paper_eraser.domain.enums import EraseMode, ImageFormat
from paper_eraser.domain.models import (
    ClientUploadConstraints,
    EraseTaskRequest,
    ImagePayload,
    PreprocessOptions,
)
from paper_eraser.pipeline.orchestrator import ErasePipeline
from paper_eraser.ports.artifact_store import ArtifactStore

API_PREFIX = "/api/v1"
ROUTE_HEALTH = f"{API_PREFIX}/health"
ROUTE_ERASE = f"{API_PREFIX}/erase"
ROUTE_MISTAKES = f"{API_PREFIX}/mistakes"
ROUTE_TASKS = f"{API_PREFIX}/tasks"
ROUTE_ARTIFACTS = f"{API_PREFIX}/artifacts"


def resolve_artifact_url_prefix(
    public_base_url: str = "",
    *,
    route: str = ROUTE_ARTIFACTS,
) -> str:
    """Resolve absolute artifact URL prefix for mobile clients or relative fallback."""
    normalized_route = "/" + route.strip("/")
    base = public_base_url.strip().rstrip("/")
    if not base:
        return normalized_route
    return f"{base}{normalized_route}"


class EraseGatewayController:
    """Framework-agnostic gateway controller coordinating requests with ``ErasePipeline``."""

    def __init__(
        self,
        *,
        pipeline: ErasePipeline,
        artifact_store: ArtifactStore,
        provider_name: str,
        public_base_url: str = "",
        upload_constraints: ClientUploadConstraints | None = None,
    ) -> None:
        self._pipeline = pipeline
        self._artifact_store = artifact_store
        self._provider_name = provider_name
        self._public_base_url = public_base_url.strip().rstrip("/")
        self._upload_constraints = upload_constraints or ClientUploadConstraints()

    @property
    def artifact_url_prefix(self) -> str:
        """Resolved artifact URL prefix (absolute when ``public_base_url`` is configured)."""
        return resolve_artifact_url_prefix(
            self._public_base_url,
            route=ROUTE_ARTIFACTS,
        )

    def get_health(self) -> HealthStatusDTO:
        """Return service readiness, active ``EraseMode`` capabilities, and mobile upload hints."""
        return HealthStatusDTO(
            status="ok",
            supported_modes=tuple(mode.value for mode in self._pipeline.supported_modes),
            provider_name=self._provider_name,
            artifact_url_prefix=self.artifact_url_prefix,
            upload_constraints=ClientUploadConstraintsDTO.from_domain(
                self._upload_constraints
            ),
        )

    def submit_erase(
        self,
        *,
        content: bytes,
        image_format: ImageFormat,
        filename: str | None = None,
        mode: EraseMode = EraseMode.RAW_ERASE,
        preprocess_options: PreprocessOptions | None = None,
        task_id: str | None = None,
        owner_user_id: str | None = None,
    ) -> EraseResponseDTO:
        """Handle ``POST /api/v1/erase`` and return ``EraseResponseDTO``."""
        request = EraseTaskRequest(
            image=ImagePayload(
                content=content,
                image_format=image_format,
                filename=filename,
            ),
            mode=mode,
            preprocess_options=preprocess_options or PreprocessOptions(),
            task_id=task_id,
            owner_user_id=owner_user_id,
        )
        result = self._pipeline.execute(request)
        return EraseResponseDTO.from_task_result(
            result,
            artifact_url_prefix=self.artifact_url_prefix,
        )

    def get_task(
        self, task_id: str, *, owner_user_id: str | None = None, allow_cross_owner: bool = False,
    ) -> EraseResponseDTO:
        """Handle ``GET /api/v1/tasks/{task_id}`` for mobile background/weak-network recovery."""
        result = self._pipeline.get_task_result(
            task_id, owner_user_id=owner_user_id, allow_cross_owner=allow_cross_owner,
        )
        return EraseResponseDTO.from_task_result(
            result,
            artifact_url_prefix=self.artifact_url_prefix,
        )

    def get_artifact(
        self, artifact_id: str, *, owner_user_id: str | None = None, allow_cross_owner: bool = False,
    ) -> ImagePayload:
        """Handle ``GET /api/v1/artifacts/{artifact_id}``."""
        return self._artifact_store.get(
            artifact_id, owner_user_id=owner_user_id, allow_cross_owner=allow_cross_owner,
        )
