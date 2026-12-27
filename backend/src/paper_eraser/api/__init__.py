"""API package public exports."""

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

__all__ = [
    "API_PREFIX",
    "ApiErrorDTO",
    "ClientUploadConstraintsDTO",
    "CoordinateSpaceDTO",
    "EraseGatewayController",
    "EraseResponseDTO",
    "EraseTimingsDTO",
    "HealthStatusDTO",
    "ManualFallbackDTO",
    "ROUTE_ARTIFACTS",
    "ROUTE_ERASE",
    "ROUTE_HEALTH",
    "ROUTE_TASKS",
    "resolve_artifact_url_prefix",
]
