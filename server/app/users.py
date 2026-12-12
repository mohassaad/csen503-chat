"""Owner: Assaad. Registration and login (B1, B11), PBKDF2-HMAC-SHA256 with random salt (B10). The in-memory token table is in sessions.py (B12).

Spec: docs/contract.md section 2 and docs/decisions.pdf.

Rules (B11): username 3 to 20 characters of letters, digits or `_`, unique, case-insensitive; password at
least 6 characters. Usernames are stored and used in lower case everywhere (chat ids, `from`, members),
so "Sara" and "sara" are the same account.

Stored password format:  pbkdf2_sha256$<iterations>$<salt b64>$<hash b64>
The iteration count is part of the string, so it can be raised later without breaking old accounts.

The functions here are plain and synchronous. Hashing is CPU heavy (tens of milliseconds), so the chat
service runs it in a thread pool and never on the event loop.
"""

import base64
import hashlib
import hmac
import os
import re

DEFAULT_ITERATIONS = 200_000
_USERNAME = re.compile(r"[A-Za-z0-9_]{3,20}")
MIN_PASSWORD = 6
MAX_PASSWORD = 200  # PBKDF2 cost grows with input size; refuse absurdly long passwords


def validate_username(name):
    """Return the normalised (lower case) username or raise ValueError with a message for the user."""
    if not isinstance(name, str) or not _USERNAME.fullmatch(name):
        raise ValueError("username must be 3 to 20 letters, digits or _")
    return name.lower()


def validate_password(password):
    if not isinstance(password, str) or len(password) < MIN_PASSWORD:
        raise ValueError(f"password must be at least {MIN_PASSWORD} characters")
    if len(password) > MAX_PASSWORD:
        raise ValueError("password is too long")


def hash_password(password, iterations=DEFAULT_ITERATIONS):
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations)
    return "pbkdf2_sha256${}${}${}".format(iterations, _b64(salt), _b64(digest))


def verify_password(password, stored):
    try:
        scheme, iterations, salt, expected = stored.split("$")
        if scheme != "pbkdf2_sha256":
            return False
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(), _unb64(salt), int(iterations))
    except (ValueError, AttributeError):
        return False
    return hmac.compare_digest(_b64(digest), expected)


def _b64(raw):
    return base64.b64encode(raw).decode()


def _unb64(text):
    return base64.b64decode(text)


# A hash of a random password, checked when the username does not exist so that "unknown user" and
# "wrong password" take the same time (no user enumeration by timing).
def dummy_hash(iterations=DEFAULT_ITERATIONS):
    return hash_password(os.urandom(8).hex(), iterations)


# ---- database access (db is an sqlite3 connection) ---------------------------------------------------

def insert_user(db, username, pw_hash, now_ms):
    """Writer thread. Returns False if the username is already taken."""
    cur = db.execute(
        "INSERT OR IGNORE INTO users (username, pw, created) VALUES (?, ?, ?)", (username, pw_hash, now_ms)
    )
    return cur.rowcount == 1


def get_hash(db, username):
    row = db.execute("SELECT pw FROM users WHERE username = ?", (username,)).fetchone()
    return row[0] if row else None


def exists(db, username):
    return db.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone() is not None


def missing(db, usernames):
    """The usernames from `usernames` that have no account."""
    return [u for u in usernames if not exists(db, u)]
