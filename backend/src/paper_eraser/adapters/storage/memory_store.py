"""Thread-safe, TTL- and capacity-bounded in-memory stores for artifacts and tasks."""

from __future__ import annotations

import math
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Generic, TypeVar

from paper_eraser.domain.enums import ErrorCode
from paper_eraser.domain.errors import (
    ArtifactNotFoundError,
    InvalidImageError,
    TaskConflictError,
    TaskNotFoundError,
)
from paper_eraser.domain.models import EraseTaskResult, ImagePayload

Value = TypeVar("Value")

DEFAULT_MAX_ARTIFACT_BYTES = 256 * 1024 * 1024
DEFAULT_MAX_ITEMS = 1000


class _ExpiringStore(Generic[Value]):
    def __init__(
        self,
        ttl_seconds: float = 1800.0,
        *,
        max_items: int | None = DEFAULT_MAX_ITEMS,
        max_total_bytes: int | None = None,
        size_fn: Callable[[Value], int] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if not math.isfinite(ttl_seconds) or ttl_seconds < 0:
            raise ValueError("TTL must be finite and non-negative.")
        if max_items is not None and max_items <= 0:
            raise ValueError("max_items must be positive.")
        if max_total_bytes is not None and max_total_bytes <= 0:
            raise ValueError("max_total_bytes must be positive.")
        self._ttl_seconds = ttl_seconds
        self._max_items = max_items
        self._max_total_bytes = max_total_bytes
        self._size_fn = size_fn or (lambda _value: 0)
        self._clock = clock
        self._lock = threading.RLock()
        self._entries: dict[str, tuple[float, int, Value]] = {}
        self._total_bytes = 0

    def purge_expired(self) -> int:
        """Remove expired entries and return the number removed."""
        with self._lock:
            return self._purge_expired(self._clock())

    def _purge_expired(self, now: float) -> int:
        # Keys are inserted/re-inserted in non-decreasing expiration order when TTL is fixed.
        removed = 0
        while self._entries:
            first_key = next(iter(self._entries))
            expires_at, size_bytes, _ = self._entries[first_key]
            if expires_at > now:
                break
            del self._entries[first_key]
            self._total_bytes -= size_bytes
            removed += 1
        return removed

    def _evict_for_capacity(self, incoming_bytes: int) -> None:
        if self._max_total_bytes is not None and incoming_bytes > self._max_total_bytes:
            raise InvalidImageError(
                "Artifact exceeds store memory budget.",
                code=ErrorCode.IMAGE_TOO_LARGE,
            )
        while self._entries and (
            (self._max_items is not None and len(self._entries) >= self._max_items)
            or (
                self._max_total_bytes is not None
                and self._total_bytes + incoming_bytes > self._max_total_bytes
            )
        ):
            oldest_key = next(iter(self._entries))
            _, evicted_bytes, _ = self._entries.pop(oldest_key)
            self._total_bytes -= evicted_bytes

    def _save(self, key: str, value: Value, *, allow_overwrite: bool = True) -> None:
        with self._lock:
            now = self._clock()
            self._purge_expired(now)
            if not allow_overwrite and key in self._entries:
                raise TaskConflictError(key)
            if key in self._entries:
                _, old_bytes, _ = self._entries.pop(key)
                self._total_bytes -= old_bytes
            size_bytes = self._size_fn(value)
            self._evict_for_capacity(size_bytes)
            self._entries[key] = (now + self._ttl_seconds, size_bytes, value)
            self._total_bytes += size_bytes

    def _get(self, key: str) -> Value | None:
        with self._lock:
            self._purge_expired(self._clock())
            entry = self._entries.get(key)
            return None if entry is None else entry[2]

    def _delete(self, key: str) -> None:
        with self._lock:
            self._purge_expired(self._clock())
            removed = self._entries.pop(key, None)
            if removed is not None:
                self._total_bytes -= removed[1]

    def count(self) -> int:
        with self._lock:
            self._purge_expired(self._clock())
            return len(self._entries)

    def total_bytes(self) -> int:
        with self._lock:
            self._purge_expired(self._clock())
            return self._total_bytes


@dataclass(frozen=True, slots=True)
class _StoredArtifact:
    payload: ImagePayload
    owner_user_id: str | None


class InMemoryArtifactStore(_ExpiringStore[_StoredArtifact]):
    """Process-local image storage with TTL expiration and byte budget eviction."""

    def __init__(
        self,
        ttl_seconds: float = 1800.0,
        *,
        max_items: int | None = DEFAULT_MAX_ITEMS,
        max_total_bytes: int | None = DEFAULT_MAX_ARTIFACT_BYTES,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        super().__init__(
            ttl_seconds=ttl_seconds,
            max_items=max_items,
            max_total_bytes=max_total_bytes,
            size_fn=lambda artifact: len(artifact.payload.content),
            clock=clock,
        )

    def save(
        self, payload: ImagePayload, *, category: str, owner_user_id: str | None = None,
    ) -> str:
        safe_category = category.strip().lower() or "artifact"
        artifact_id = f"{safe_category}_{uuid.uuid4().hex[:12]}"
        self._save(artifact_id, _StoredArtifact(payload, owner_user_id))
        return artifact_id

    def get(
        self, artifact_id: str, *, owner_user_id: str | None = None, allow_cross_owner: bool = False,
    ) -> ImagePayload:
        artifact = self._get(artifact_id)
        if artifact is None or (not allow_cross_owner and artifact.owner_user_id != owner_user_id):
            raise ArtifactNotFoundError(artifact_id)
        return artifact.payload

    def delete(self, artifact_id: str) -> None:
        self._delete(artifact_id)


class InMemoryTaskResultStore(_ExpiringStore[EraseTaskResult]):
    """Process-local task lookup for mobile session recovery with conflict guard."""

    def __init__(
        self,
        ttl_seconds: float = 1800.0,
        *,
        max_items: int | None = DEFAULT_MAX_ITEMS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        super().__init__(
            ttl_seconds=ttl_seconds,
            max_items=max_items,
            clock=clock,
        )

    def save_task_result(self, result: EraseTaskResult, *, allow_overwrite: bool = True) -> None:
        self._save(result.task_id, result, allow_overwrite=allow_overwrite)

    def get_task_result(
        self, task_id: str, *, owner_user_id: str | None = None, allow_cross_owner: bool = False,
    ) -> EraseTaskResult:
        result = self._get(task_id)
        if result is None or (not allow_cross_owner and result.owner_user_id != owner_user_id):
            raise TaskNotFoundError(task_id)
        return result

    def delete_task_result(self, task_id: str) -> None:
        self._delete(task_id)
