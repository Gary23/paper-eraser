"""Adapters package public exports with lazy optional CV loading."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from paper_eraser.adapters.preprocessing.noop_preprocessor import NoopPreprocessor
from paper_eraser.adapters.providers import (
    MockEraserProvider,
    TextInEraserProvider,
    decode_textin_image_base64,
)
from paper_eraser.adapters.storage import (
    InMemoryArtifactStore,
    InMemoryTaskResultStore,
)

if TYPE_CHECKING:
    from paper_eraser.adapters.preprocessing.opencv_preprocessor import OpenCVPreprocessor

__all__ = [
    "InMemoryArtifactStore",
    "InMemoryTaskResultStore",
    "MockEraserProvider",
    "NoopPreprocessor",
    "OpenCVPreprocessor",
    "TextInEraserProvider",
    "decode_textin_image_base64",
]


def __getattr__(name: str) -> Any:
    if name == "OpenCVPreprocessor":
        from paper_eraser.adapters.preprocessing.opencv_preprocessor import OpenCVPreprocessor

        return OpenCVPreprocessor
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
