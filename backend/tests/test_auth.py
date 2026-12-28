"""Offline checks for authentication persistence, signing and administration."""

from __future__ import annotations

import base64
import hmac
import json
import os
import secrets
import sqlite3
import subprocess
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import patch

from paper_eraser.adapters.auth.passwords import hash_invite_code, hash_password, verify_password
from paper_eraser.adapters.auth.rate_limiter import AuthRateLimiter
from paper_eraser.adapters.auth.session_tokens import issue_session_token, verify_session_token
from paper_eraser.adapters.auth.sqlite_store import SqliteAuthStore
from paper_eraser.domain.auth import AuthSessionRecord, AuthUser
from paper_eraser.domain.enums import AuthRole


class TestAuthPrimitives(unittest.TestCase):
    def test_scrypt_hash_has_random_salt_and_rejects_wrong_or_missing_digest(self) -> None:
        password = secrets.token_urlsafe()
        first = hash_password(password)
        second = hash_password(password)
        self.assertRegex(first, r"^scrypt\$16384\$8\$1\$[0-9a-f]{32}\$[0-9a-f]{64}$")
        self.assertNotEqual(first, second)
        self.assertTrue(verify_password(password, first))
        self.assertFalse(verify_password(password + " ", first))
        self.assertFalse(verify_password(password, None))
        self.assertFalse(verify_password(password, first.replace("16384", "32768")))
        self.assertFalse(verify_password(password, first[:-2]))

    def test_jwt_round_trip_and_signature_or_time_rejection(self) -> None:
        secret = secrets.token_hex(32)
        user = AuthUser("user-id", "测试员", AuthRole.TESTER, True)
        session = AuthSessionRecord(user, "session-id", 2, 100, 200)
        token = issue_session_token(session, secret)
        claims = verify_session_token(token, secret, now=100)
        assert claims is not None
        self.assertEqual(
            (claims.sub, claims.usr, claims.role, claims.ver, claims.jti, claims.iat, claims.exp),
            (user.id, user.username, user.role, 2, "session-id", 100, 200),
        )
        self.assertIsNone(verify_session_token(token, secret, now=200))
        self.assertIsNone(verify_session_token(token, secret, now=99))
        self.assertIsNone(verify_session_token(token, "", now=100))
        self.assertIsNone(verify_session_token(token, secrets.token_hex(32), now=100))
        header, payload, signature = token.split(".")
        changed = ("A" if signature[0] != "A" else "B") + signature[1:]
        self.assertIsNone(verify_session_token(f"{header}.{payload}.{changed}", secret, now=100))
        self.assertIsNone(verify_session_token(token + "=", secret, now=100))

    def test_jwt_rejects_signed_wrong_alg_and_invalid_claims(self) -> None:
        secret = secrets.token_hex(32)
        data = {
            "sub": "user-id", "usr": "tester", "role": "tester",
            "ver": 1, "jti": "session-id", "iat": 100, "exp": 200,
        }

        def b64(value: bytes) -> str:
            return base64.urlsafe_b64encode(value).rstrip(b"=").decode()

        def signed(alg: str, claims: dict[str, object]) -> str:
            header = b64(json.dumps({"alg": alg}).encode())
            payload = b64(json.dumps(claims).encode())
            message = f"{header}.{payload}"
            return f"{message}.{b64(hmac.digest(secret.encode(), message.encode(), 'sha256'))}"

        for key in data:
            with self.subTest(missing=key):
                incomplete = {name: value for name, value in data.items() if name != key}
                self.assertIsNone(verify_session_token(signed("HS256", incomplete), secret, 100))
        for change in ({"ver": True}, {"exp": "200"}, {"role": "operator"}, {"sub": ""}):
            with self.subTest(change=change):
                invalid = signed("HS256", data | change)
                self.assertIsNone(verify_session_token(invalid, secret, 100))
        self.assertIsNone(verify_session_token(signed("none", data), secret, 100))

    def test_rate_limiter_keeps_active_keys_and_reuses_stale_capacity(self) -> None:
        now = 0.0
        limit = AuthRateLimiter(2, 10, max_clients=2, clock=lambda: now)
        self.assertIsNone(limit.check("first"))
        now = 1
        self.assertIsNone(limit.check("first"))
        self.assertIsNone(limit.check("second"))
        self.assertEqual(limit.check("first"), 9)
        self.assertEqual(limit.check("unknown"), 10)
        now = 10
        self.assertIsNone(limit.check("first"))
        self.assertEqual(limit.check("first"), 1)
        now = 11
        self.assertIsNone(limit.check("unknown"))
        self.assertEqual(limit.check("second"), 9)


class TestSqliteAuthStore(unittest.TestCase):
    def setUp(self) -> None:
        directory = self.enterContext(TemporaryDirectory())
        self.path = Path(directory) / "nested/auth.db"
        self.store = SqliteAuthStore(self.path)
        self.addCleanup(self.store.close)

    def test_redemption_enforces_quota_across_connections_and_persists_digest(self) -> None:
        invite, code = self.store.create_invite("内测", 2)
        second_store = SqliteAuthStore(self.path)
        self.addCleanup(second_store.close)
        barrier = Barrier(8)

        def redeem(attempt: int) -> AuthSessionRecord | None:
            barrier.wait(timeout=5)
            store = self.store if attempt % 2 else second_store
            return store.redeem_invite_code(f" {code.lower()} ", "device", 60)

        with ThreadPoolExecutor(max_workers=8) as pool:
            attempts = list(pool.map(redeem, range(8)))
        sessions = [session for session in attempts if session is not None]
        self.assertEqual(len(sessions), 2)
        self.assertEqual(len({session.user.id for session in sessions}), 2)
        for session in sessions:
            self.assertEqual(session.user.role, AuthRole.TESTER)
            self.assertEqual(
                second_store.validate_session(
                    session.user.id, session.token_version, session.jti, session.issued_at
                ),
                session.user,
            )
        self.assertEqual(second_store.list_invites()[0].used_count, 2)
        with sqlite3.connect(self.path) as db:
            (digest,) = db.execute(
                "SELECT code_hash FROM invite_codes WHERE id = ?", (invite.id,)
            ).fetchone()
            self.assertEqual(digest, hash_invite_code(code))
            self.assertNotEqual(digest, code)
            self.assertEqual(db.execute("SELECT DISTINCT device_label FROM auth_sessions").fetchall(),
                             [("device",)])

    def test_expired_revoked_and_rolled_back_invites(self) -> None:
        _, expired = self.store.create_invite("", 2, expires_at=int(time.time()))
        invite, revoked = self.store.create_invite("", 2)
        self.assertTrue(self.store.revoke_invite(invite.id))
        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(
                list(pool.map(
                    lambda code: self.store.redeem_invite_code(code, "", 60),
                    [expired, revoked, expired, revoked],
                )),
                [None] * 4,
            )
        _, available = self.store.create_invite("", 1)
        with (
            patch.object(self.store, "_insert_session", side_effect=sqlite3.OperationalError),
            self.assertRaises(sqlite3.OperationalError),
        ):
            self.store.redeem_invite_code(available, "", 60)
        self.assertTrue(all(invite.used_count == 0 for invite in self.store.list_invites()))
        self.assertEqual(self.store.list_users(), [])
        self.assertIsNotNone(self.store.redeem_invite_code(available, "", 60))

    def test_logout_reset_and_disable_invalidate_sessions(self) -> None:
        old, new = secrets.token_urlsafe(), secrets.token_urlsafe()
        admin = self.store.create_admin("admin", old)
        first = self.store.authenticate_password(admin.username, old, "", 60)
        other = self.store.authenticate_password(admin.username, old, "", 60)
        assert first is not None and other is not None

        def validate(session: AuthSessionRecord) -> AuthUser | None:
            return self.store.validate_session(
                session.user.id, session.token_version, session.jti, session.issued_at,
            )

        self.store.revoke_session(first.jti)
        self.assertIsNone(validate(first))
        self.assertEqual(validate(other), admin)
        self.assertIsNone(self.store.validate_session(admin.id, 1, other.jti, other.expires_at))
        self.assertIsNone(self.store.validate_session("another-user", 1, other.jti, other.issued_at))
        self.assertTrue(self.store.reset_password(admin.username, new))
        self.assertIsNone(validate(other))
        self.assertIsNone(self.store.authenticate_password(admin.username, old, "", 60))
        current = self.store.authenticate_password(admin.username, new, "", 60)
        assert current is not None
        self.assertEqual(current.token_version, other.token_version + 1)
        self.assertEqual(validate(current), admin)
        self.assertTrue(self.store.disable_user(admin.username))
        self.assertIsNone(validate(current))
        self.assertIsNone(self.store.authenticate_password(admin.username, new, "", 60))

    def test_cli_commands_share_database_without_leaking_credentials(self) -> None:
        def cli(*args: str, stdin: str = "", expected: int = 0) -> subprocess.CompletedProcess[str]:
            result = subprocess.run(
                [sys.executable, "-m", "paper_eraser.cli.auth", *args],
                env=os.environ | {"AUTH_DB_PATH": str(self.path)},
                input=stdin, capture_output=True, text=True, timeout=15, check=False,
            )
            self.assertEqual(result.returncode, expected, result.stderr)
            if stdin.strip():
                self.assertNotIn(stdin.strip(), result.stdout + result.stderr)
            return result

        password = secrets.token_urlsafe()
        cli("create-admin", "--username", "owner", "--password-stdin", stdin=password + "\n")
        cli(
            "create-admin", "--username", "owner", "--password-stdin",
            stdin=password + "\n", expected=1,
        )
        self.assertEqual(json.loads(cli("list-users").stdout)[0]["username"], "owner")
        new_password = secrets.token_urlsafe()
        cli("reset-password", "--username", "owner", "--password-stdin", stdin=new_password + "\n")
        self.assertIsNotNone(self.store.authenticate_password("owner", new_password, "", 60))
        result = cli("create-invite", "--label", "batch", "--max-uses", "2", "--expires-days", "1")
        invite = json.loads(result.stdout)
        self.assertEqual(result.stdout.count(invite["invite_code"]), 1)
        self.assertGreater(invite["expires_at"], int(time.time()))
        listing = cli("list-invites")
        self.assertNotIn(invite["invite_code"], listing.stdout + listing.stderr)
        self.assertEqual(json.loads(listing.stdout)[0]["max_uses"], 2)
        cli("revoke-invite", "--id", invite["id"])
        self.assertIsNone(self.store.redeem_invite_code(invite["invite_code"], "", 60))
        cli("disable-user", "--username", "owner")
        self.assertFalse(json.loads(cli("list-users").stdout)[0]["is_active"])
