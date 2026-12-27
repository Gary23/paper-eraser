"""Preprocessing adapters public exports."""

from paper_eraser.adapters.preprocessing.noop_preprocessor import NoopPreprocessor
from paper_eraser.adapters.preprocessing.opencv_preprocessor import OpenCVPreprocessor

__all__ = [
    "NoopPreprocessor",
    "OpenCVPreprocessor",
]
