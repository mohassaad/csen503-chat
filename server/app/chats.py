"""Owner: Assaad. Direct chat ids (dm:a|b) and groups (g:N), membership, add members (B7, B8), whole history to new members (B9).

Spec: docs/contract.md section 3 (chat ids) and docs/decisions.pdf.

- Direct chat: `dm:` + the two usernames sorted and joined with `|`. It is created by the first message.
- Group: `g:` + a number given by the server. The creator picks the members (the creator is added
  automatically); any member may add more later (B8). A new member receives the whole history (B9).

Functions with a `db` argument take an sqlite3 connection: the writer connection for the ones that
change data, the read connection for the others.
"""

from .messages import BadFrame

MAX_GROUP_NAME = 40
MAX_GROUP_MEMBERS = 200


# ---- ids --------------------------------------------------------------------------------------------------

def dm_id(a, b):
    first, second = sorted((a.lower(), b.lower()))
    return f"dm:{first}|{second}"


def parse_dm(chat):
    """('a', 'b') for a well-formed `dm:a|b` id (names already sorted and lower case), else None."""
    if not chat.startswith("dm:"):
        return None
    parts = chat[3:].split("|")
    if len(parts) != 2 or not all(parts):
        return None
    a, b = parts[0].lower(), parts[1].lower()
    if a == b:
        return None
    return tuple(sorted((a, b)))


def is_group(chat):
    return chat.startswith("g:")


# ---- parsing client frames ----------------------------------------------------------------------------------

def parse_members(value):
    """A `members` field -> list of unique lower case usernames. Raises BadFrame."""
    if not isinstance(value, list) or not value:
        raise BadFrame("members must be a non-empty list of usernames")
    if len(value) > MAX_GROUP_MEMBERS:
        raise BadFrame("too many members")
    out = []
    for name in value:
        if not isinstance(name, str) or not name:
            raise BadFrame("members must be usernames")
        name = name.lower()
        if name not in out:
            out.append(name)
    return out


def parse_group_create(frame):
    """Returns (cid, name, members). Raises BadFrame."""
    cid = frame.get("cid")
    name = frame.get("name")
    if not isinstance(cid, str) or not 0 < len(cid) <= 100:
        raise BadFrame("cid must be a string of 1 to 100 characters")
    if not isinstance(name, str) or not name.strip():
        raise BadFrame("group name is missing")
    name = name.strip()
    if len(name) > MAX_GROUP_NAME:
        raise BadFrame("group name is too long")
    return cid, name, parse_members(frame.get("members"))


def parse_group_add(frame):
    """Returns (cid, chat, members). Raises BadFrame."""
    cid = frame.get("cid")
    chat = frame.get("chat")
    if not isinstance(cid, str) or not 0 < len(cid) <= 100:
        raise BadFrame("cid must be a string of 1 to 100 characters")
    if not isinstance(chat, str) or not is_group(chat):
        raise BadFrame("chat must be a group id")
    return cid, chat, parse_members(frame.get("members"))


# ---- writer thread --------------------------------------------------------------------------------------------

def ensure_dm(db, a, b):
    """Create the direct chat and both memberships if this is the first message between a and b."""
    chat = dm_id(a, b)
    db.execute("INSERT OR IGNORE INTO chats (chat, kind) VALUES (?, 'dm')", (chat,))
    db.execute("INSERT OR IGNORE INTO members (chat, user) VALUES (?, ?)", (chat, a))
    db.execute("INSERT OR IGNORE INTO members (chat, user) VALUES (?, ?)", (chat, b))
    return chat


def create_group(db, creator, cid, name, members):
    """Create a group. Returns (chat, created).

    A repeated (creator, cid), which is a retry of the same request, returns the existing group with
    created=False instead of making a second one.
    """
    row = db.execute("SELECT chat FROM chats WHERE creator = ? AND cid = ?", (creator, cid)).fetchone()
    if row:
        return row[0], False
    n = db.execute("SELECT COALESCE(MAX(CAST(substr(chat, 3) AS INTEGER)), 0) + 1 FROM chats WHERE kind = 'group'").fetchone()[0]
    chat = f"g:{n}"
    db.execute("INSERT INTO chats (chat, kind, name, creator, cid) VALUES (?, 'group', ?, ?, ?)", (chat, name, creator, cid))
    for user in [creator] + [m for m in members if m != creator]:
        db.execute("INSERT INTO members (chat, user, history_sent) VALUES (?, ?, 1)", (chat, user))
    return chat, True


def add_members(db, chat, members):
    """Add users to a group. Returns the list of users who were NOT members before.

    New members start with history_sent=0: they still need the whole history (B9).
    """
    added = []
    for user in members:
        cur = db.execute("INSERT OR IGNORE INTO members (chat, user, history_sent) VALUES (?, ?, 0)", (chat, user))
        if cur.rowcount == 1:
            added.append(user)
    return added


def mark_history_sent(db, chat, user):
    db.execute("UPDATE members SET history_sent = 1 WHERE chat = ? AND user = ?", (chat, user))


# ---- event loop (read connection) --------------------------------------------------------------------------------

def members_of(db, chat):
    return [r[0] for r in db.execute("SELECT user FROM members WHERE chat = ? ORDER BY rowid", (chat,))]


def is_member(db, chat, user):
    return db.execute("SELECT 1 FROM members WHERE chat = ? AND user = ?", (chat, user)).fetchone() is not None


def group_name(db, chat):
    row = db.execute("SELECT name FROM chats WHERE chat = ? AND kind = 'group'", (chat,)).fetchone()
    return row[0] if row else None


def group_frame(db, chat):
    """The `group` frame (contract section 3) for a group, read from the database."""
    return {"t": "group", "chat": chat, "name": group_name(db, chat), "members": members_of(db, chat)}


def pending_history(db, user):
    """Chats this user joined but has not yet received the whole history of (B9)."""
    return [r[0] for r in db.execute("SELECT chat FROM members WHERE user = ? AND history_sent = 0 ORDER BY chat", (user,))]


def chats_for(db, user):
    """The `chats` list of the `welcome` frame: every chat the user belongs to, with its members.

    A direct chat is named after the other person.
    """
    rows = db.execute(
        "SELECT c.chat, c.kind, c.name, m2.user FROM members m1 "
        "JOIN chats c ON c.chat = m1.chat "
        "JOIN members m2 ON m2.chat = m1.chat "
        "WHERE m1.user = ? ORDER BY c.chat, m2.rowid",
        (user,),
    ).fetchall()
    out = {}
    for chat, kind, name, member in rows:
        entry = out.setdefault(chat, {"chat": chat, "name": name, "members": [], "_kind": kind})
        entry["members"].append(member)
    result = []
    for entry in out.values():
        if entry.pop("_kind") == "dm":
            entry["name"] = next(m for m in entry["members"] if m != user) if len(entry["members"]) > 1 else user
        result.append(entry)
    return result
