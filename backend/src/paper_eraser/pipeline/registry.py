"""Mode strategy contract and registry (Phase 2 dual-mode extension seam).

Phase 1 registers ONLY ``EraseMode.RAW_ERASE``.
Phase 2 may register ``EraseMode.RECONSTRUCT`` without modifying ``ErasePipeline``.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from paper_eraser.domain.enums import EraseMode
from paper_eraser.domain.errors import UnsupportedModeError
from paper_eraser.domain.models import EraseTaskRequest, EraseTaskResult


@runtime_checkable
class EraseModeStrategy(Protocol):
    """Strategy interface for executing a specific ``EraseMode``."""

    @property
    def mode(self) -> EraseMode:
        """The mode handled by this strategy."""
        ...

    def run(self, request: EraseTaskRequest) -> EraseTaskResult:
        """Execute the mode-specific pipeline and return a standardized task result."""
        ...


class ModeStrategyRegistry:
    """Registry mapping ``EraseMode`` values to their concrete strategies."""

    def __init__(self) -> None:
        self._strategies: dict[EraseMode, EraseModeStrategy] = {}

    def register(self, strategy: EraseModeStrategy) -> None:
        """Register or replace the strategy for ``strategy.mode``."""
        self._strategies[strategy.mode] = strategy

    def resolve(self, mode: EraseMode) -> EraseModeStrategy:
        """Return the registered strategy or raise ``UnsupportedModeError``."""
        strategy = self._strategies.get(mode)
        if strategy is None:
            raise UnsupportedModeError(mode.value)
        return strategy

    def supported_modes(self) -> tuple[EraseMode, ...]:
        """Return currently enabled modes."""
        return tuple(self._strategies.keys())
