"""Phase 1 architecture contract and skeleton smoke tests (Python stdlib unittest)."""

try:
    from .network_guard import install_offline_network_guard
except ImportError:
    from network_guard import install_offline_network_guard  # type: ignore[import-not-found,no-redef]

install_offline_network_guard()
