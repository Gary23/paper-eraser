"""In-memory ephemeral storage stubs for contract & smoke tests.

Phase 1 intentionally avoids introducing a persistent database.
TODO(phase1-impl): Add TTL-aware local filesystem / cache adapters.
"""

from __future__ import annotations

import uuid

from paper_eraser.domain.errors import ArtifactNotFoundError, TaskNotFoundError
from paper_eraser.domain.models import EraseTaskResult, ImagePayload


class InMemoryArtifactStore:
    """Thread-unsafe minimal in-memory implementation of ``ArtifactStore``."""

    def __init__(self) -> None:
        self._items: dict[str, ImagePayload] = {}

    def save(self, payload: ImagePayload, *, category: str) -> str:
        safe_category = category.strip().lower() or "artifact"
        artifact_id = f"{safe_category}_{uuid.uuid4().hex[:12]}"
        self._items[artifact_id] = payload
        return artifact_id

    def get(self, artifact_id: str) -> ImagePayload:
        payload = self._items.get(artifact_id)
        if payload is None:
            raise ArtifactNotFoundError(artifact_id)
        return payload

    def delete(self, artifact_id: str) -> None:
        self._items.pop(artifact_id, None)

    def count(self) -> int:
        return len(self._items)


class InMemoryTaskResultStore:
    """Thread-unsafe minimal in-memory implementation of ``TaskResultStore``.

    Provides the Phase 1 skeleton backing ``GET /api/v1/tasks/{task_id}`` for
    mobile background/weak-network session recovery without a database.
    """

    def __init__(self) -> None:
        self._tasks: dict[str, EraseTaskResult] = {}

    def save_task_result(self, result: EraseTaskResult) -> None:
        self._tasks[result.task_id] = result

    def get_task_result(self, task_id: str) -> EraseTaskResult:
        result = self._tasks.get(task_id)
        if result is None:
            raise TaskNotFoundError(task_id)
        return result

    def delete_task_result(self, task_id: str) -> None:
        self._tasks.pop(task_id, None)

    def count(self) -> int:
        return len(self._tasks)
