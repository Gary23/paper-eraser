"""Port contracts for ephemeral storage of pipeline image assets & task results."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from paper_eraser.domain.models import EraseTaskResult, ImagePayload


@runtime_checkable
class ArtifactStore(Protocol):
    """Ephemeral artifact store for pipeline image assets.

    Stores independent references for:
      - ``original``: raw uploaded photo
      - ``preprocessed``: oriented/cropped canonical image (used as client
        Manual Brush Fallback restore source & Phase 2 Mode B input)
      - ``erased``: handwriting-removed output from EraserProvider

    Note: Phase 1 does NOT introduce a persistent business database. Implementations
    may use memory, local temp directory, or TTL-expiring object storage.
    """

    def save(
        self, payload: ImagePayload, *, category: str, owner_user_id: str | None = None,
    ) -> str:
        """Persist an image artifact under a category tag and return its artifact_id."""
        ...

    def get(
        self, artifact_id: str, *, owner_user_id: str | None = None, allow_cross_owner: bool = False,
    ) -> ImagePayload:
        """Retrieve an accessible artifact by ID or raise ``ArtifactNotFoundError``."""
        ...

    def delete(self, artifact_id: str) -> None:
        """Delete an artifact if present (idempotent)."""
        ...


@runtime_checkable
class TaskResultStore(Protocol):
    """Ephemeral task-result lookup port for mobile background/weak-network recovery.

    Allows Android clients that lose their HTTP response while backgrounded during
    upload/erasure to recover the completed ``EraseTaskResult`` via
    ``GET /api/v1/tasks/{task_id}``. Phase 1 uses an in-memory TTL stub only
    (no persistent business database).
    """

    def save_task_result(self, result: EraseTaskResult, *, allow_overwrite: bool = True) -> None:
        """Store an ephemeral task result indexed by ``result.task_id``."""
        ...

    def get_task_result(
        self, task_id: str, *, owner_user_id: str | None = None, allow_cross_owner: bool = False,
    ) -> EraseTaskResult:
        """Return the accessible task result for ``task_id`` or raise ``TaskNotFoundError``."""
        ...

    def delete_task_result(self, task_id: str) -> None:
        """Delete a stored task result if present (idempotent)."""
        ...
