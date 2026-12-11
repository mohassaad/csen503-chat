"""SQLite storage: users, login tokens, groups and messages.

Every call runs on the event-loop thread (the server is single-threaded asyncio), so one
connection is enough and no locks are needed. Each query is a few microseconds on a local file.

Message numbering: `messages.seq` is an AUTOINCREMENT primary key, so SQLite hands out the one
global, ever-increasing sequence number the protocol needs (docs/protocol.md, rule 1).
Duplicates: UNIQUE(sender, id) makes a resent message impossible to store twice (rule 3).
"""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    name      TEXT PRIMARY KEY,
    pw_hash   BLOB NOT NULL,
    salt      BLOB NOT NULL,
    created   REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS tokens (
    token     TEXT PRIMARY KEY,
    user      TEXT NOT NULL REFERENCES users(name),
    created   REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS groups (
    id        TEXT PRIMARY KEY,
    name      TEXT NOT NULL,
    creator   TEXT NOT NULL REFERENCES users(name),
    created   REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS group_members (
    group_id  TEXT NOT NULL REFERENCES groups(id),
    user      TEXT NOT NULL REFERENCES users(name),
    added_seq INTEGER NOT NULL,          -- highest message seq when this member was added
    PRIMARY KEY (group_id, user)
);
CREATE TABLE IF NOT EXISTS messages (
    seq       INTEGER PRIMARY KEY AUTOINCREMENT,
    id        TEXT NOT NULL,             -- client-generated UUID
    sender    TEXT NOT NULL REFERENCES users(name),
    to_kind   TEXT NOT NULL CHECK (to_kind IN ('user', 'group')),
    to_id     TEXT NOT NULL,
    body      TEXT NOT NULL,
    enc       INTEGER NOT NULL,
    ts        INTEGER NOT NULL,          -- sender's clock, ms
    stored_at REAL NOT NULL,             -- server clock, s
    UNIQUE (sender, id)
);
CREATE INDEX IF NOT EXISTS messages_by_group ON messages (to_kind, to_id);
"""


def message_frame(row: sqlite3.Row) -> dict:
    """Turn a messages row into the `msg` frame clients receive."""
    return {
        "t": "msg",
        "id": row["id"],
        "seq": row["seq"],
        "from": row["sender"],
        "to": {"kind": row["to_kind"], "id": row["to_id"]},
        "body": row["body"],
        "enc": bool(row["enc"]),
        "ts": row["ts"],
    }


class Database:
    def __init__(self, path: str | Path = ":memory:"):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path), isolation_level=None)  # autocommit; we open transactions ourselves
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")  # a crash never leaves a half-written file
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.executescript(SCHEMA)

    def close(self) -> None:
        self.conn.close()

    # ---- users and tokens ----

    def add_user(self, name: str, pw_hash: bytes, salt: bytes) -> bool:
        """Returns False if the name is taken."""
        try:
            self.conn.execute("INSERT INTO users VALUES (?, ?, ?, ?)", (name, pw_hash, salt, time.time()))
            return True
        except sqlite3.IntegrityError:
            return False

    def get_user(self, name: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM users WHERE name = ?", (name,)).fetchone()

    def user_names(self) -> list[str]:
        return [r["name"] for r in self.conn.execute("SELECT name FROM users ORDER BY name")]

    def add_token(self, token: str, user: str) -> None:
        self.conn.execute("INSERT INTO tokens VALUES (?, ?, ?)", (token, user, time.time()))

    def user_for_token(self, token: str) -> str | None:
        row = self.conn.execute("SELECT user FROM tokens WHERE token = ?", (token,)).fetchone()
        return row["user"] if row else None

    # ---- groups ----

    def max_seq(self) -> int:
        return self.conn.execute("SELECT COALESCE(MAX(seq), 0) FROM messages").fetchone()[0]

    def create_group(self, group_id: str, name: str, creator: str, members: list[str]) -> bool:
        """Returns False if a group with this id already exists (a resent group.create)."""
        try:
            with self.conn:
                self.conn.execute("BEGIN")
                self.conn.execute("INSERT INTO groups VALUES (?, ?, ?, ?)", (group_id, name, creator, time.time()))
                self._add_members(group_id, members)
            return True
        except sqlite3.IntegrityError:
            return False

    def add_members(self, group_id: str, members: list[str]) -> list[str]:
        """Add members; returns only the ones who were not members before."""
        current = set(self.group_members(group_id))
        new = [m for m in dict.fromkeys(members) if m not in current]
        with self.conn:
            self.conn.execute("BEGIN")
            self._add_members(group_id, new)
        return new

    def _add_members(self, group_id: str, members: list[str]) -> None:
        added_seq = self.max_seq()
        self.conn.executemany(
            "INSERT OR IGNORE INTO group_members VALUES (?, ?, ?)",
            [(group_id, m, added_seq) for m in members],
        )

    def get_group(self, group_id: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM groups WHERE id = ?", (group_id,)).fetchone()
        if not row:
            return None
        return {"id": row["id"], "name": row["name"], "creator": row["creator"], "members": self.group_members(group_id)}

    def group_members(self, group_id: str) -> list[str]:
        rows = self.conn.execute("SELECT user FROM group_members WHERE group_id = ? ORDER BY user", (group_id,))
        return [r["user"] for r in rows]

    def groups_of(self, user: str) -> list[dict]:
        rows = self.conn.execute("SELECT group_id FROM group_members WHERE user = ? ORDER BY group_id", (user,))
        return [self.get_group(r["group_id"]) for r in rows]

    # ---- messages ----

    def find_message(self, sender: str, msg_id: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM messages WHERE sender = ? AND id = ?", (sender, msg_id)).fetchone()

    def insert_message(self, msg_id: str, sender: str, to_kind: str, to_id: str, body: str, enc: bool, ts: int) -> sqlite3.Row:
        cur = self.conn.execute(
            "INSERT INTO messages (id, sender, to_kind, to_id, body, enc, ts, stored_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (msg_id, sender, to_kind, to_id, body, int(enc), ts, time.time()),
        )
        return self.conn.execute("SELECT * FROM messages WHERE seq = ?", (cur.lastrowid,)).fetchone()

    def messages_for(self, user: str, after_seq: int) -> list[sqlite3.Row]:
        """Everything `user` may see that is newer than `after_seq`, plus the whole history of groups
        the user joined after `after_seq` (so new members get old group messages, decision B9)."""
        return self.conn.execute(
            """
            SELECT * FROM messages
            WHERE (seq > :after AND (
                    (to_kind = 'user' AND (sender = :u OR to_id = :u))
                 OR (to_kind = 'group' AND to_id IN (SELECT group_id FROM group_members WHERE user = :u))))
               OR (to_kind = 'group' AND to_id IN
                    (SELECT group_id FROM group_members WHERE user = :u AND added_seq >= :after))
            ORDER BY seq
            """,
            {"u": user, "after": after_seq},
        ).fetchall()

    def group_history(self, group_id: str) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM messages WHERE to_kind = 'group' AND to_id = ? ORDER BY seq", (group_id,)).fetchall()
