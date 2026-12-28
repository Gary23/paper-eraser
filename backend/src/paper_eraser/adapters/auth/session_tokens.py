"""HS256 encoding and verification for server-issued login sessions."""

import base64
import hmac
import json
import re
import time
from dataclasses import dataclass
from typing import Any

from paper_eraser.domain.auth import AuthSessionRecord
from paper_eraser.domain.enums import AuthRole

_SEGMENT = re.compile(r"[A-Za-z0-9_-]+")


@dataclass(frozen=True, slots=True)
class SessionClaims:
    sub: str
    usr: str
    role: AuthRole
    ver: int
    jti: str
    iat: int
    exp: int


def _encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _json_segment(value: dict[str, Any]) -> str:
    return _encode(json.dumps(value, separators=(",", ":")).encode())


def _decode_json(segment: str) -> object:
    data = base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4))
    if _encode(data) != segment:
        raise ValueError("Noncanonical JWT segment.")
    return json.loads(data.decode("utf-8"))


def _signature(secret: str, message: str) -> str:
    return _encode(hmac.digest(secret.encode(), message.encode("ascii"), "sha256"))


def issue_session_token(session: AuthSessionRecord, secret: str) -> str:
    if not secret:
        raise ValueError("JWT signing secret is required.")
    header = _json_segment({"alg": "HS256", "typ": "JWT"})
    payload = _json_segment({
        "sub": session.user.id, "usr": session.user.username, "role": session.user.role,
        "ver": session.token_version, "jti": session.jti,
        "iat": session.issued_at, "exp": session.expires_at,
    })
    message = f"{header}.{payload}"
    return f"{message}.{_signature(secret, message)}"


def verify_session_token(
    token: str, secret: str, now: int | None = None
) -> SessionClaims | None:
    if not secret:
        return None
    segments = token.split(".")
    if len(segments) != 3 or not all(_SEGMENT.fullmatch(segment) for segment in segments):
        return None
    header, payload, signature = segments
    if not hmac.compare_digest(signature, _signature(secret, f"{header}.{payload}")):
        return None

    try:
        metadata, data = _decode_json(header), _decode_json(payload)
        if not isinstance(metadata, dict) or metadata.get("alg") != "HS256" or "crit" in metadata:
            return None
        if not isinstance(data, dict):
            return None
        sub, usr, role, ver, jti, iat, exp = (
            data[key] for key in ("sub", "usr", "role", "ver", "jti", "iat", "exp")
        )
        if not all(isinstance(value, str) and value for value in (sub, usr, role, jti)):
            return None
        if not all(type(value) is int for value in (ver, iat, exp)):
            return None
        timestamp = int(time.time()) if now is None else now
        if not (0 < ver < 2**63 and 0 <= iat <= timestamp < exp):
            return None
        return SessionClaims(sub, usr, AuthRole(role), ver, jti, iat, exp)
    except (ValueError, KeyError, RecursionError):
        return None
