"""Storage adapters public exports."""

from paper_eraser.adapters.storage.memory_store import (
    InMemoryArtifactStore,
    InMemoryTaskResultStore,
)

__all__ = ["InMemoryArtifactStore", "InMemoryTaskResultStore"]
