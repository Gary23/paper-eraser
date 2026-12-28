"""Manage gateway administrators and invite codes using the configured SQLite file."""

import argparse
import getpass
import json
import os
import sqlite3
import sys
import time
import warnings
from dataclasses import asdict

from paper_eraser.adapters.auth.sqlite_store import SqliteAuthStore
from paper_eraser.config.settings import DEFAULT_AUTH_DB_PATH, load_dotenv_into_env


def _positive_int(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("Expected a positive integer.")
    return number


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("create-admin", "reset-password"):
        subparser = commands.add_parser(command)
        subparser.add_argument("--username", required=True)
        subparser.add_argument("--password-stdin", action="store_true")
    invite = commands.add_parser("create-invite")
    invite.add_argument("--label", required=True)
    invite.add_argument("--max-uses", type=_positive_int, required=True)
    invite.add_argument("--expires-days", type=_positive_int)
    commands.add_parser("list-invites")
    commands.add_parser("revoke-invite").add_argument("--id", required=True)
    commands.add_parser("list-users")
    commands.add_parser("disable-user").add_argument("--username", required=True)
    return parser


def _read_password(from_stdin: bool) -> str:
    if from_stdin:
        return sys.stdin.readline().rstrip("\r\n")
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        return getpass.getpass("Password: ")


def _run(args: argparse.Namespace, store: SqliteAuthStore) -> int:
    match args.command:
        case "create-admin":
            user = store.create_admin(args.username, _read_password(args.password_stdin))
            print(json.dumps(asdict(user), ensure_ascii=False))
        case "reset-password":
            if not store.reset_password(args.username, _read_password(args.password_stdin)):
                print("Administrator not found.", file=sys.stderr)
                return 1
        case "create-invite":
            expires_at = (
                int(time.time()) + args.expires_days * 86400 if args.expires_days else None
            )
            invite, code = store.create_invite(args.label, args.max_uses, expires_at)
            print(json.dumps({**asdict(invite), "invite_code": code}, ensure_ascii=False))
        case "list-invites":
            print(json.dumps([asdict(invite) for invite in store.list_invites()], ensure_ascii=False))
        case "revoke-invite":
            if not store.revoke_invite(args.id):
                print("Invite not found.", file=sys.stderr)
                return 1
        case "list-users":
            print(json.dumps([asdict(user) for user in store.list_users()], ensure_ascii=False))
        case "disable-user":
            if not store.disable_user(args.username):
                print("User not found.", file=sys.stderr)
                return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    load_dotenv_into_env()
    path = os.environ.get("AUTH_DB_PATH", DEFAULT_AUTH_DB_PATH).strip()
    if not path:
        print("AUTH_DB_PATH must be nonempty.", file=sys.stderr)
        return 1
    try:
        store = SqliteAuthStore(path)
        try:
            return _run(args, store)
        finally:
            store.close()
    except (EOFError, getpass.GetPassWarning):
        print("Read the password from a terminal or use --password-stdin.", file=sys.stderr)
    except sqlite3.IntegrityError:
        print("The account or invite could not be created.", file=sys.stderr)
    except (OSError, sqlite3.Error, ValueError, OverflowError):
        print("Authentication database operation failed. Check configuration and input.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
