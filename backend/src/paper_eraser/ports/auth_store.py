"""Persistence port for authentication and server-side account management."""

from typing import Protocol

from paper_eraser.domain.auth import AuthSessionRecord, AuthUser, InviteCodeInfo


class AuthStore(Protocol):
    def authenticate_password(
        self, username: str, password: str, device_label: str, ttl_seconds: int
    ) -> AuthSessionRecord | None: ...

    def redeem_invite_code(
        self, code: str, device_label: str, ttl_seconds: int
    ) -> AuthSessionRecord | None: ...

    def validate_session(
        self, user_id: str, token_version: int, jti: str, now: int
    ) -> AuthUser | None: ...

    def revoke_session(self, jti: str) -> None: ...

    def create_admin(self, username: str, password: str) -> AuthUser: ...

    def reset_password(self, username: str, password: str) -> bool: ...

    def disable_user(self, username: str) -> bool: ...

    def create_invite(
        self, label: str, max_uses: int, expires_at: int | None = None
    ) -> tuple[InviteCodeInfo, str]: ...

    def list_invites(self) -> list[InviteCodeInfo]: ...

    def revoke_invite(self, invite_id: str) -> bool: ...

    def list_users(self) -> list[AuthUser]: ...
