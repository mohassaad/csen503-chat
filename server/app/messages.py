"""Owner: Assaad. Message record, global seq counter (B2), UNIQUE(sender,cid) duplicate check (B3), ack with the original seq.

Spec: docs/contract.md section 3 and section 4.

The global counter is the `seq INTEGER PRIMARY KEY` of the messages table: every INSERT, done by the
single writer thread, gets the next number. Nobody else ever chooses a `seq` (rule 1).
"""

import time
from dataclasses import dataclass

MAX_CID = 100
MAX_BODY = 100_000  # characters; the server only stores it, it never reads it (end-to-end encryption)


class BadFrame(ValueError):
    """A client frame is malformed. The message is safe to send back in an `err` frame."""


@dataclass(frozen=True)
class Message:
    seq: int
    cid: str
    chat: str
    sender: str
    body: str
    enc: bool
    ts: int

    def to_frame(self):
        """The `msg` frame of contract section 3, as sent to phones."""
        return {
            "t": "msg",
            "seq": self.seq,
            "cid": self.cid,
            "chat": self.chat,
            "from": self.sender,
            "body": self.body,
            "enc": self.enc,
            "ts": self.ts,
        }


def from_row(row):
    return Message(row["seq"], row["cid"], row["chat"], row["sender"], row["body"], bool(row["enc"]), row["ts"])


def parse_msg(frame):
    """Validate a client `msg` frame. Returns (cid, chat, body, enc, ts) or raises BadFrame."""
    cid = frame.get("cid")
    chat = frame.get("chat")
    body = frame.get("body")
    enc = frame.get("enc", False)
    ts = frame.get("ts")
    if not isinstance(cid, str) or not 0 < len(cid) <= MAX_CID:
        raise BadFrame("cid must be a string of 1 to %d characters" % MAX_CID)
    if not isinstance(chat, str) or not chat:
        raise BadFrame("chat is missing")
    if not isinstance(body, str) or body == "":
        raise BadFrame("body must be a non-empty string")
    if len(body) > MAX_BODY:
        raise BadFrame("message is too long")
    if not isinstance(enc, bool):
        raise BadFrame("enc must be true or false")
    if ts is None:
        ts = int(time.time() * 1000)
    elif isinstance(ts, bool) or not isinstance(ts, (int, float)) or ts < 0:
        raise BadFrame("ts must be a number")
    return cid, chat, body, enc, int(ts)


# ---- writer thread -------------------------------------------------------------------------------------

def save(db, sender, cid, chat, body, enc, ts):
    """Store a message. Returns (seq, duplicate).

    A repeated (sender, cid) is not stored again: the ORIGINAL seq is returned with duplicate=True, so
    the sender gets the same ack as the first time (B3, B4, rule 7). Safe without a race because only
    the writer thread ever calls this.
    """
    row = db.execute("SELECT seq FROM messages WHERE sender = ? AND cid = ?", (sender, cid)).fetchone()
    if row:
        return row[0], True
    cur = db.execute(
        "INSERT INTO messages (cid, sender, chat, body, enc, ts) VALUES (?, ?, ?, ?, ?, ?)",
        (cid, sender, chat, body, int(enc), ts),
    )
    return cur.lastrowid, False


# ---- event loop (read connection) -----------------------------------------------------------------------

def replay_batch(db, user, after_seq, limit):
    """The next `limit` messages with seq > after_seq in the chats `user` belongs to, in seq order."""
    rows = db.execute(
        "SELECT seq, cid, chat, sender, body, enc, ts FROM messages "
        "WHERE seq > ? AND chat IN (SELECT chat FROM members WHERE user = ?) "
        "ORDER BY seq LIMIT ?",
        (after_seq, user, limit),
    ).fetchall()
    return [from_row(r) for r in rows]


def history(db, chat):
    """Every message of one chat, oldest first (B9: whole history for a new member)."""
    rows = db.execute(
        "SELECT seq, cid, chat, sender, body, enc, ts FROM messages WHERE chat = ? ORDER BY seq", (chat,)
    ).fetchall()
    return [from_row(r) for r in rows]
