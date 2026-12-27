"""Eraser provider adapters public exports."""

from paper_eraser.adapters.providers.mock_eraser import MockEraserProvider
from paper_eraser.adapters.providers.textin_eraser import (
    TextInEraserProvider,
    decode_textin_image_base64,
)

__all__ = [
    "MockEraserProvider",
    "TextInEraserProvider",
    "decode_textin_image_base64",
]
