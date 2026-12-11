"""ChatHub rules: ordering, no duplication, offline replay, groups. No network involved."""

import pytest

from server.core.auth import Auth, AuthError
from server.core.db import Database
from server.core.hub import ChatHub


class FakeSink:
    def __init__(self, user, protocol="ws"):
        self.user = user
        self.protocol = protocol
        self.got = []

    def push(self, frame):
        self.got.append(frame)

    def msgs(self):
        return [f for f in self.got if f["t"] == "msg"]


@pytest.fixture
async def hub():
    db = Database(":memory:")
    auth = Auth(db)
    for name in ("alice", "bob", "carol", "dave"):
        await auth.register(name, "pass1234")
    return ChatHub(db)


def dm(msg_id, to, body="hi"):
    return {"t": "msg", "id": msg_id, "to": {"kind": "user", "id": to}, "body": body, "enc": False, "ts": 1}


def test_message_is_acked_and_delivered_to_recipient_only(hub):
    a, b, c = FakeSink("alice"), FakeSink("bob"), FakeSink("carol")
    for s in (a, b, c):
        hub.connect(s)
    replies = hub.handle(a, dm("m1", "bob", "hello"))
    assert replies == [{"t": "ack", "id": "m1", "seq": 1}]
    assert [m["body"] for m in b.msgs()] == ["hello"]
    assert c.msgs() == []  # not in the conversation
    assert a.msgs() == []  # the sending device gets the ack, not a copy


def test_resent_message_is_not_stored_twice(hub):
    a, b = FakeSink("alice"), FakeSink("bob")
    hub.connect(a)
    hub.connect(b)
    first = hub.handle(a, dm("m1", "bob"))
    again = hub.handle(a, dm("m1", "bob"))
    assert first == again  # same ack, same seq
    assert len(b.msgs()) == 1


def test_seq_is_global_and_increasing(hub):
    a = FakeSink("alice")
    hub.connect(a)
    seqs = [hub.handle(a, dm(f"m{i}", "bob"))[0]["seq"] for i in range(5)]
    assert seqs == [1, 2, 3, 4, 5]


def test_offline_user_gets_missed_messages_on_hello(hub):
    a = FakeSink("alice")
    hub.connect(a)
    hub.handle(a, dm("m1", "bob", "one"))
    hub.handle(a, dm("m2", "carol", "not for bob"))
    hub.handle(a, dm("m3", "bob", "two"))

    b = FakeSink("bob")
    hub.connect(b)
    welcome, *missed = hub.handle(b, {"t": "hello", "lastSeq": 0})
    assert welcome["t"] == "welcome" and welcome["me"] == "bob"
    assert [m["body"] for m in missed] == ["one", "two"]

    _, *after_first = hub.handle(b, {"t": "hello", "lastSeq": missed[0]["seq"]})
    assert [m["body"] for m in after_first] == ["two"]


def test_special_characters_survive(hub):
    a, b = FakeSink("alice"), FakeSink("bob")
    hub.connect(a)
    hub.connect(b)
    text = 'مرحبا "quotes" {braces} | pipe \\ backslash \\n literal\nreal newline\t tab 😀'
    hub.handle(a, dm("m1", "bob", text))
    assert b.msgs()[0]["body"] == text


def test_group_message_reaches_all_members_but_not_outsiders(hub):
    a, b, c, d = (FakeSink(n) for n in ("alice", "bob", "carol", "dave"))
    for s in (a, b, c, d):
        hub.connect(s)
    replies = hub.handle(a, {"t": "group.create", "id": "g1", "name": "Team", "members": ["bob", "carol"]})
    assert replies[0]["members"] == ["alice", "bob", "carol"]
    assert any(f["t"] == "group" for f in b.got) and not any(f["t"] == "group" for f in d.got)

    hub.handle(b, {"t": "msg", "id": "x", "to": {"kind": "group", "id": "g1"}, "body": "hey all", "enc": False, "ts": 1})
    assert [m["body"] for m in a.msgs()] == ["hey all"]
    assert [m["body"] for m in c.msgs()] == ["hey all"]
    assert d.msgs() == []


def test_non_member_cannot_post_to_group(hub):
    a, d = FakeSink("alice"), FakeSink("dave")
    hub.connect(a)
    hub.connect(d)
    hub.handle(a, {"t": "group.create", "id": "g1", "name": "Team", "members": ["bob"]})
    reply = hub.handle(d, {"t": "msg", "id": "x", "to": {"kind": "group", "id": "g1"}, "body": "hi", "enc": False, "ts": 1})
    assert reply[0]["t"] == "error" and reply[0]["code"] == "not_member"


def test_only_creator_adds_and_new_member_sees_history(hub):
    a, b = FakeSink("alice"), FakeSink("bob")
    hub.connect(a)
    hub.connect(b)
    hub.handle(a, {"t": "group.create", "id": "g1", "name": "Team", "members": ["bob"]})
    hub.handle(a, {"t": "msg", "id": "old", "to": {"kind": "group", "id": "g1"}, "body": "before dave", "enc": False, "ts": 1})

    denied = hub.handle(b, {"t": "group.add", "id": "r1", "group": "g1", "members": ["dave"]})
    assert denied[0]["code"] == "forbidden"

    d = FakeSink("dave")
    hub.connect(d)
    hub.handle(d, {"t": "hello", "lastSeq": 1})  # dave is up to date before being added
    hub.handle(a, {"t": "group.add", "id": "r2", "group": "g1", "members": ["dave"]})
    assert [m["body"] for m in d.msgs()] == ["before dave"]  # pushed live

    _, *replayed = hub.handle(FakeSink("dave"), {"t": "hello", "lastSeq": 1})  # and on his next reconnect
    assert [m["body"] for m in replayed] == ["before dave"]


def test_presence_is_broadcast(hub):
    a = FakeSink("alice")
    hub.connect(a)
    b = FakeSink("bob")
    hub.connect(b)
    assert {"t": "presence", "user": "bob", "online": True} in a.got
    hub.disconnect(b)
    assert {"t": "presence", "user": "bob", "online": False} in a.got
    assert not hub.is_online("bob")


def test_second_device_of_same_user_gets_copies(hub):
    a1, a2, b = FakeSink("alice"), FakeSink("alice", "http"), FakeSink("bob")
    for s in (a1, a2, b):
        hub.connect(s)
    hub.handle(a1, dm("m1", "bob", "from phone"))
    assert [m["body"] for m in a2.msgs()] == ["from phone"]


async def test_passwords_are_hashed_and_checked():
    db = Database(":memory:")
    auth = Auth(db)
    token = await auth.register("alice", "secret1")
    assert auth.user_for(token) == "alice"
    row = db.get_user("alice")
    assert b"secret1" not in row["pw_hash"] and len(row["salt"]) == 16
    assert auth.user_for(await auth.login("alice", "secret1")) == "alice"
    with pytest.raises(AuthError) as wrong:
        await auth.login("alice", "nope")
    assert wrong.value.status == 401
    with pytest.raises(AuthError) as taken:
        await auth.register("alice", "other1")
    assert taken.value.status == 409
