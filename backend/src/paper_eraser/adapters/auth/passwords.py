"""Standard-library password and invite digests."""

import hashlib
import hmac
import secrets

_SCRYPT_PREFIX = "scrypt$16384$8$1$"
# Missing and disabled accounts still perform one scrypt derivation.
_DUMMY_HASH = f"{_SCRYPT_PREFIX}{secrets.token_hex(16)}$" + "00" * 32


def _derive(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1, dklen=32)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"{_SCRYPT_PREFIX}{salt.hex()}${_derive(password, salt).hex()}"


def verify_password(password: str, password_hash: str | None) -> bool:
    try:
        prefix, n, r, p, salt_hex, digest_hex = (password_hash or _DUMMY_HASH).split("$")
        if (prefix, n, r, p) != ("scrypt", "16384", "8", "1"):
            return False
        salt = bytes.fromhex(salt_hex)
        digest = bytes.fromhex(digest_hex)
        if len(salt) != 16 or len(digest) != 32:
            return False
        matches = hmac.compare_digest(_derive(password, salt), digest)
    except ValueError:
        return False
    return matches and password_hash is not None


def hash_invite_code(code: str) -> str:
    return hashlib.sha256(code.strip().upper().encode()).hexdigest()
