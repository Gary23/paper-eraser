"""Adapters package public exports."""

from paper_eraser.adapters.preprocessing import NoopPreprocessor, OpenCVPreprocessor
from paper_eraser.adapters.providers import (
    MockEraserProvider,
    TextInEraserProvider,
    decode_textin_image_base64,
)
from paper_eraser.adapters.storage import (
    InMemoryArtifactStore,
    InMemoryTaskResultStore,
)

__all__ = [
    "InMemoryArtifactStore",
    "InMemoryTaskResultStore",
    "MockEraserProvider",
    "NoopPreprocessor",
    "OpenCVPreprocessor",
    "TextInEraserProvider",
    "decode_textin_image_base64",
]
