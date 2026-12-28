"""Authentication routes and gateway principal resolution."""

import hmac
import time
from dataclasses import dataclass
from typing import Literal, cast

import anyio
from fastapi import APIRouter, HTTPException, Request, Response, Security
from fastapi.security import APIKeyHeader, HTTPBearer
from starlette.datastructures import Headers

from paper_eraser.adapters.auth.session_tokens import issue_session_token, verify_session_token
from paper_eraser.api.routes import API_PREFIX
from paper_eraser.api.schemas import (
    AuthSessionDTO,
    AuthUserDTO,
    InviteLoginRequestDTO,
    LoginRequestDTO,
)
from paper_eraser.config import AppSettings
from paper_eraser.domain.auth import AuthSessionRecord, AuthUser
from paper_eraser.domain.enums import AuthRole
from paper_eraser.domain.errors import UnauthorizedError
from paper_eraser.ports.auth_store import AuthStore

TOKEN_HEADER = "X-Paper-Eraser-Token"
AUTH_LOGIN = f"{API_PREFIX}/auth/login"
AUTH_INVITE = f"{API_PREFIX}/auth/invite"
AUTH_ME = f"{API_PREFIX}/auth/me"
AUTH_LOGOUT = f"{API_PREFIX}/auth/logout"
GATEWAY_SECURITY = [
    Security(APIKeyHeader(name=TOKEN_HEADER, auto_error=False)),
    Security(HTTPBearer(auto_error=False)),
]


@dataclass(frozen=True, slots=True)
class AuthPrincipal:
    user: AuthUser
    jti: str | None
    is_operator: bool


_OPERATOR = AuthPrincipal(AuthUser("operator", "operator", AuthRole.ADMIN, True), None, True)


def resolve_principal(
    headers: Headers, operator_token: bytes, jwt_secret: str, store: AuthStore
) -> AuthPrincipal | None:
    scheme, _, value = headers.get("authorization", "").partition(" ")
    bearer = value.strip() if scheme.lower() == "bearer" else ""
    if operator_token and (
        hmac.compare_digest(headers.get(TOKEN_HEADER, "").encode("latin-1"), operator_token)
        or hmac.compare_digest(bearer.encode("latin-1"), operator_token)
    ):
        return _OPERATOR

    now = int(time.time())
    claims = verify_session_token(bearer, jwt_secret, now) if bearer else None
    if claims is None:
        return None
    user = store.validate_session(claims.sub, claims.ver, claims.jti, now)
    return AuthPrincipal(user, claims.jti, False) if user else None


def build_auth_router(settings: AppSettings, store: AuthStore) -> APIRouter:
    router = APIRouter()
    # Each scrypt derivation uses roughly 16 MiB.
    password_slots = anyio.CapacityLimiter(2)
    ttl = settings.auth_token_ttl_seconds
    secret = settings.auth_jwt_secret

    def require_signing_secret() -> None:
        if not secret:
            raise HTTPException(status_code=503)

    def session_response(session: AuthSessionRecord | None, response: Response) -> AuthSessionDTO:
        if session is None:
            raise UnauthorizedError()
        response.headers["Cache-Control"] = "no-store"
        return AuthSessionDTO(
            issue_session_token(session, secret), "bearer", session.expires_at,
            AuthUserDTO.from_domain(session.user),
        )

    @router.post(AUTH_LOGIN)
    async def login(payload: LoginRequestDTO, response: Response) -> AuthSessionDTO:
        require_signing_secret()
        session = await anyio.to_thread.run_sync(
            store.authenticate_password, payload.username, payload.password, "", ttl,
            limiter=password_slots,
        )
        return session_response(session, response)

    @router.post(AUTH_INVITE)
    def invite(payload: InviteLoginRequestDTO, response: Response) -> AuthSessionDTO:
        require_signing_secret()
        session = store.redeem_invite_code(payload.invite_code, payload.device_label or "", ttl)
        return session_response(session, response)

    @router.get(AUTH_ME, dependencies=GATEWAY_SECURITY)
    def me(request: Request, response: Response) -> AuthUserDTO:
        principal = cast(AuthPrincipal, request.state.auth_principal)
        response.headers["Cache-Control"] = "no-store"
        return AuthUserDTO.from_domain(principal.user)

    @router.post(AUTH_LOGOUT, dependencies=GATEWAY_SECURITY)
    def logout(request: Request) -> dict[str, Literal["logged_out"]]:
        principal = cast(AuthPrincipal, request.state.auth_principal)
        if principal.jti is not None:
            store.revoke_session(principal.jti)
        return {"status": "logged_out"}

    return router
