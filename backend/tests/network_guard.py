"""Runtime network guard preventing automated tests from making external requests."""

from __future__ import annotations

import http.client
import ipaddress
import socket
import urllib.parse
import urllib.request
from typing import Any

_ALLOWED_HOSTS = {"localhost", "127.0.0.1", "::1"}
_INSTALLED = False


def _is_loopback_host(host: object) -> bool:
    if isinstance(host, bytes):
        host = host.decode("ascii", errors="ignore")
    if not isinstance(host, str) or not host:
        return False
    normalized = host.strip().lower().rstrip(".")
    if normalized in _ALLOWED_HOSTS:
        return True
    try:
        return ipaddress.ip_address(normalized).is_loopback
    except ValueError:
        return False


def _extract_host(address: Any) -> object:
    if isinstance(address, tuple) and address:
        return address[0]
    return address


def _guard_host(host: object) -> None:
    if not _is_loopback_host(host):
        raise RuntimeError(
            f"External network access is forbidden during automated tests (target={host!r})."
        )


def _guard_address(family: int, address: Any) -> None:
    if hasattr(socket, "AF_UNIX") and family == socket.AF_UNIX:
        return
    _guard_host(_extract_host(address))


def install_offline_network_guard() -> None:
    """Block non-loopback network & HTTP client calls during automated tests."""
    global _INSTALLED
    if _INSTALLED:
        return

    original_connect = socket.socket.connect
    original_connect_ex = socket.socket.connect_ex
    original_create_connection = socket.create_connection
    original_getaddrinfo = socket.getaddrinfo
    original_http_connect = http.client.HTTPConnection.connect
    original_https_connect = http.client.HTTPSConnection.connect
    original_opener_open = urllib.request.OpenerDirector.open

    def guarded_connect(self: socket.socket, address: Any) -> Any:
        _guard_address(self.family, address)
        return original_connect(self, address)

    def guarded_connect_ex(self: socket.socket, address: Any) -> int:
        _guard_address(self.family, address)
        return original_connect_ex(self, address)

    def guarded_create_connection(
        address: tuple[str, int],
        timeout: float | None = socket._GLOBAL_DEFAULT_TIMEOUT,  # type: ignore[attr-defined]
        source_address: tuple[str, int] | None = None,
        **kwargs: Any,
    ) -> socket.socket:
        _guard_address(socket.AF_INET, address)
        return original_create_connection(
            address,
            timeout=timeout,
            source_address=source_address,
            **kwargs,
        )

    def guarded_getaddrinfo(host: Any, *args: Any, **kwargs: Any) -> Any:
        if host is not None:
            _guard_host(host)
        return original_getaddrinfo(host, *args, **kwargs)

    def guarded_http_connect(self: http.client.HTTPConnection) -> None:
        _guard_host(self.host)
        tunnel_host = getattr(self, "_tunnel_host", None)
        if tunnel_host:
            _guard_host(tunnel_host)
        return original_http_connect(self)

    def guarded_https_connect(self: http.client.HTTPSConnection) -> None:
        _guard_host(self.host)
        tunnel_host = getattr(self, "_tunnel_host", None)
        if tunnel_host:
            _guard_host(tunnel_host)
        return original_https_connect(self)

    def guarded_opener_open(
        self: urllib.request.OpenerDirector,
        fullurl: str | urllib.request.Request,
        data: Any = None,
        timeout: float | None = socket._GLOBAL_DEFAULT_TIMEOUT,  # type: ignore[attr-defined]
    ) -> Any:
        raw_url = fullurl.full_url if isinstance(fullurl, urllib.request.Request) else fullurl
        parsed = urllib.parse.urlparse(raw_url)
        _guard_host(parsed.hostname)
        return original_opener_open(self, fullurl, data=data, timeout=timeout)

    socket.socket.connect = guarded_connect  # type: ignore[method-assign,assignment]
    socket.socket.connect_ex = guarded_connect_ex  # type: ignore[method-assign,assignment]
    socket.create_connection = guarded_create_connection  # type: ignore[assignment]
    socket.getaddrinfo = guarded_getaddrinfo
    http.client.HTTPConnection.connect = guarded_http_connect  # type: ignore[method-assign]
    http.client.HTTPSConnection.connect = guarded_https_connect  # type: ignore[method-assign,assignment]
    urllib.request.OpenerDirector.open = guarded_opener_open  # type: ignore[method-assign]
    _INSTALLED = True
