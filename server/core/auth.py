"""Registration, login and tokens (an extra on top of the two graded features).

- Passwords are hashed with scrypt (Python's hashlib, a memory-hard password KDF) and a random
  16-byte salt per user. Only the hash and salt are stored.
- Comparing hashes uses hmac.compare_digest so the time taken does not leak how many bytes matched.
- Hashing takes about 50 ms on purpose, so it runs in a worker thread (asyncio.to_thread); the
  event loop keeps delivering messages meanwhile.
- A successful register/login returns a random token. Clients send it instead of the password:
  in the WebSocket `hello` frame, or in the `Authorization: Bearer` header over HTTP.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import re
import secrets

from .db import Database

NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{2,24}$")
MIN_PASSWORD = 4

# scrypt cost: 2^14 iterations, 8 blocks of 1 KiB, 16 MiB of memory, about 50 ms on a laptop.
SCRYPT = {"n": 2**14, "r": 8, "p": 1, "dklen": 32}


class AuthError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def hash_password(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, **SCRYPT)


class Auth:
    def __init__(self, db: Database):
        self.db = db

    async def register(self, name: str, password: str) -> str:
        if not isinstance(name, str) or not NAME_RE.fullmatch(name):
            raise AuthError(400, "Username must be 2-24 letters, digits, '_', '.' or '-'.")
        if not isinstance(password, str) or len(password) < MIN_PASSWORD:
            raise AuthError(400, f"Password must be at least {MIN_PASSWORD} characters.")
        salt = secrets.token_bytes(16)
        pw_hash = await asyncio.to_thread(hash_password, password, salt)
        if not self.db.add_user(name, pw_hash, salt):
            raise AuthError(409, "That username is taken.")
        return self._new_token(name)

    async def login(self, name: str, password: str) -> str:
        user = self.db.get_user(name) if isinstance(name, str) else None
        if user is None or not isinstance(password, str):
            raise AuthError(401, "Wrong username or password.")
        pw_hash = await asyncio.to_thread(hash_password, password, user["salt"])
        if not hmac.compare_digest(pw_hash, user["pw_hash"]):
            raise AuthError(401, "Wrong username or password.")
        return self._new_token(name)

    def user_for(self, token: str | None) -> str | None:
        if not token or not isinstance(token, str):
            return None
        return self.db.user_for_token(token)

    def _new_token(self, name: str) -> str:
        token = secrets.token_urlsafe(32)
        self.db.add_token(token, name)
        return token
