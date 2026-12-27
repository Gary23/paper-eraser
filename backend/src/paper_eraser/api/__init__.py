"""API package public exports."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from paper_eraser.api.routes import (
    API_PREFIX,
    ROUTE_ARTIFACTS,
    ROUTE_ERASE,
    ROUTE_HEALTH,
    ROUTE_TASKS,
    EraseGatewayController,
    resolve_artifact_url_prefix,
)
from paper_eraser.api.schemas import (
    ApiErrorDTO,
    ClientUploadConstraintsDTO,
    CoordinateSpaceDTO,
    EraseResponseDTO,
    EraseTimingsDTO,
    HealthStatusDTO,
    ManualFallbackDTO,
)

if TYPE_CHECKING:
    from fastapi import FastAPI

    from paper_eraser.api.app import create_app as create_app

__all__ = [
    "API_PREFIX",
    "ROUTE_ARTIFACTS",
    "ROUTE_ERASE",
    "ROUTE_HEALTH",
    "ROUTE_TASKS",
    "ApiErrorDTO",
    "ClientUploadConstraintsDTO",
    "CoordinateSpaceDTO",
    "EraseGatewayController",
    "EraseResponseDTO",
    "EraseTimingsDTO",
    "HealthStatusDTO",
    "ManualFallbackDTO",
    "create_app",
    "resolve_artifact_url_prefix",
]


def __getattr__(name: str) -> Callable[..., FastAPI]:
    # The framework-independent controller and DTOs work without the API extra.
    if name == "create_app":
        from paper_eraser.api.app import create_app as app_factory

        return app_factory
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
