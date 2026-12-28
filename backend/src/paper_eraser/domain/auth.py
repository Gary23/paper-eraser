"""Domain records for accounts, invite codes and login sessions."""

from dataclasses import dataclass

from paper_eraser.domain.enums import AuthRole


@dataclass(frozen=True, slots=True)
class AuthUser:
    id: str
    username: str
    role: AuthRole
    is_active: bool


@dataclass(frozen=True, slots=True)
class InviteCodeInfo:
    id: str
    label: str
    max_uses: int
    used_count: int
    expires_at: int | None
    is_active: bool
    created_at: int


@dataclass(frozen=True, slots=True)
class AuthSessionRecord:
    user: AuthUser
    jti: str
    token_version: int
    issued_at: int
    expires_at: int
