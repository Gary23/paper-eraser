"""Preprocessing adapters public exports with lazy optional CV loading."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from paper_eraser.adapters.preprocessing.noop_preprocessor import NoopPreprocessor

if TYPE_CHECKING:
    from paper_eraser.adapters.preprocessing.opencv_preprocessor import OpenCVPreprocessor

__all__ = [
    "NoopPreprocessor",
    "OpenCVPreprocessor",
]


def __getattr__(name: str) -> Any:
    if name == "OpenCVPreprocessor":
        from paper_eraser.adapters.preprocessing.opencv_preprocessor import OpenCVPreprocessor

        return OpenCVPreprocessor
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
