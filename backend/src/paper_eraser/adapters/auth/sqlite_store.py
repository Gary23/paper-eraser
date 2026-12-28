"""Isolated SQLite persistence for administrators, invite codes and sessions."""

from __future__ import annotations

import secrets
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from threading import RLock
from uuid import uuid4

from paper_eraser.adapters.auth.passwords import hash_invite_code, hash_password, verify_password
from paper_eraser.domain.auth import AuthSessionRecord, AuthUser, InviteCodeInfo
from paper_eraser.domain.enums import AuthRole

_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT,
    role TEXT NOT NULL CHECK (role IN ('admin', 'tester')),
    is_active INTEGER NOT NULL DEFAULT 1,
    token_version INTEGER NOT NULL DEFAULT 1,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS invite_codes (
    id TEXT PRIMARY KEY,
    code_hash TEXT NOT NULL UNIQUE,
    label TEXT NOT NULL DEFAULT '',
    max_uses INTEGER NOT NULL CHECK (max_uses >= 1),
    used_count INTEGER NOT NULL DEFAULT 0 CHECK (used_count >= 0),
    expires_at INTEGER,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS auth_sessions (
    jti TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token_version INTEGER NOT NULL,
    device_label TEXT NOT NULL DEFAULT '',
    issued_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL,
    revoked_at INTEGER
);
CREATE INDEX IF NOT EXISTS idx_auth_sessions_user_id ON auth_sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_auth_sessions_expires_at ON auth_sessions(expires_at);
"""


def _user(row: sqlite3.Row) -> AuthUser:
    return AuthUser(row["id"], row["username"], AuthRole(row["role"]), bool(row["is_active"]))


class SqliteAuthStore:
    def __init__(self, path: Path | str) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = RLock()
        self._db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        try:
            self._db.execute("PRAGMA busy_timeout = 5000")
            self._db.execute("PRAGMA journal_mode = WAL")
            self._db.execute("PRAGMA synchronous = NORMAL")
            self._db.execute("PRAGMA foreign_keys = ON")
            self._db.executescript(_SCHEMA)
        except BaseException:
            self._db.close()
            raise

    def close(self) -> None:
        with self._lock:
            self._db.close()

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        with self._lock, self._db:
            self._db.execute("BEGIN IMMEDIATE")
            yield self._db

    def _insert_session(
        self, user: AuthUser, version: int, device_label: str, now: int, ttl_seconds: int
    ) -> AuthSessionRecord:
        session = AuthSessionRecord(user, uuid4().hex, version, now, now + ttl_seconds)
        self._db.execute("DELETE FROM auth_sessions WHERE expires_at <= ?", (now,))
        self._db.execute(
            """INSERT INTO auth_sessions
               (jti, user_id, token_version, device_label, issued_at, expires_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (session.jti, user.id, version, device_label, now, session.expires_at),
        )
        return session

    def authenticate_password(
        self, username: str, password: str, device_label: str, ttl_seconds: int
    ) -> AuthSessionRecord | None:
        with self._lock:
            row = self._db.execute(
                "SELECT * FROM users WHERE username = ? AND is_active = 1", (username.strip(),)
            ).fetchone()
        password_hash = row["password_hash"] if row else None
        if not verify_password(password, password_hash) or row is None:
            return None

        # Recheck the account inside the write transaction after running scrypt.
        with self._write() as db:
            current = db.execute(
                """SELECT * FROM users
                   WHERE id = ? AND is_active = 1 AND token_version = ?""",
                (row["id"], row["token_version"]),
            ).fetchone()
            if current is None:
                return None
            return self._insert_session(
                _user(current), current["token_version"], device_label, int(time.time()), ttl_seconds
            )

    def redeem_invite_code(
        self, code: str, device_label: str, ttl_seconds: int
    ) -> AuthSessionRecord | None:
        code_hash = hash_invite_code(code)
        with self._write() as db:
            now = int(time.time())
            updated = db.execute(
                """UPDATE invite_codes SET used_count = used_count + 1
                   WHERE code_hash = ? AND is_active = 1 AND used_count < max_uses
                     AND (expires_at IS NULL OR expires_at > ?)""",
                (code_hash, now),
            )
            if updated.rowcount != 1:
                return None
            user_id = str(uuid4())
            user = AuthUser(user_id, f"tester-{user_id}", AuthRole.TESTER, True)
            db.execute(
                "INSERT INTO users (id, username, role, created_at) VALUES (?, ?, ?, ?)",
                (user.id, user.username, user.role, now),
            )
            return self._insert_session(user, 1, device_label, now, ttl_seconds)

    def validate_session(
        self, user_id: str, token_version: int, jti: str, now: int
    ) -> AuthUser | None:
        with self._lock:
            row = self._db.execute(
                """SELECT u.* FROM auth_sessions AS s JOIN users AS u ON u.id = s.user_id
                   WHERE s.jti = ? AND u.id = ? AND u.is_active = 1 AND u.token_version = ?
                     AND s.token_version = u.token_version AND s.revoked_at IS NULL
                     AND s.expires_at > ?""",
                (jti, user_id, token_version, now),
            ).fetchone()
        return _user(row) if row else None

    def revoke_session(self, jti: str) -> None:
        with self._write() as db:
            db.execute(
                "UPDATE auth_sessions SET revoked_at = ? WHERE jti = ? AND revoked_at IS NULL",
                (int(time.time()), jti),
            )

    def create_admin(self, username: str, password: str) -> AuthUser:
        username = username.strip()
        if not username or not password:
            raise ValueError("Username and password must be nonempty.")
        user = AuthUser(str(uuid4()), username, AuthRole.ADMIN, True)
        password_hash = hash_password(password)
        with self._write() as db:
            db.execute(
                """INSERT INTO users (id, username, password_hash, role, created_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (user.id, user.username, password_hash, user.role, int(time.time())),
            )
        return user

    def reset_password(self, username: str, password: str) -> bool:
        if not password:
            raise ValueError("Password must be nonempty.")
        password_hash = hash_password(password)
        with self._write() as db:
            return db.execute(
                """UPDATE users SET password_hash = ?, token_version = token_version + 1
                   WHERE username = ? AND role = 'admin'""",
                (password_hash, username.strip()),
            ).rowcount == 1

    def disable_user(self, username: str) -> bool:
        with self._write() as db:
            return db.execute(
                """UPDATE users SET is_active = 0, token_version = token_version + 1
                   WHERE username = ?""",
                (username.strip(),),
            ).rowcount == 1

    def create_invite(
        self, label: str, max_uses: int, expires_at: int | None = None
    ) -> tuple[InviteCodeInfo, str]:
        if max_uses < 1:
            raise ValueError("Invite must allow at least one use.")
        code = secrets.token_hex(16).upper()
        invite = InviteCodeInfo(str(uuid4()), label, max_uses, 0, expires_at, True, int(time.time()))
        with self._write() as db:
            db.execute(
                """INSERT INTO invite_codes (id, code_hash, label, max_uses, expires_at, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (invite.id, hash_invite_code(code), label, max_uses, expires_at, invite.created_at),
            )
        return invite, code

    def list_invites(self) -> list[InviteCodeInfo]:
        with self._lock:
            rows = self._db.execute(
                """SELECT id, label, max_uses, used_count, expires_at, is_active, created_at
                   FROM invite_codes ORDER BY created_at, id"""
            ).fetchall()
        return [
            InviteCodeInfo(
                row["id"], row["label"], row["max_uses"], row["used_count"],
                row["expires_at"], bool(row["is_active"]), row["created_at"],
            )
            for row in rows
        ]

    def revoke_invite(self, invite_id: str) -> bool:
        with self._write() as db:
            return db.execute(
                "UPDATE invite_codes SET is_active = 0 WHERE id = ?", (invite_id,)
            ).rowcount == 1

    def list_users(self) -> list[AuthUser]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM users ORDER BY username").fetchall()
        return [_user(row) for row in rows]
