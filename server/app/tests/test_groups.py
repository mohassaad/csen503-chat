"""B7 / B8 / B9: direct and group chats, who may add whom, whole history for new members."""

from chat_fakes import FakeConn, connect, run_with_service, send, signup


async def make_group(service, creator_conn, name, members, cid="gc1"):
    await service.on_message(creator_conn, {"t": "group.create", "cid": cid, "name": name, "members": members})


def test_create_group_notifies_every_member_and_adds_the_creator(tmp_path):
    async def scenario(service):
        await signup(service, "ahmed", "sara", "omar", "lina")
        a, s, o, l = [await connect(service, u) for u in ("ahmed", "sara", "omar", "lina")]
        for c in (a, s, o, l):
            c.clear()
        await make_group(service, a, "  Study group ", ["sara", "Omar"])
        expected = {"t": "group", "chat": "g:1", "name": "Study group", "members": ["ahmed", "sara", "omar"]}
        assert a.frames == [{"t": "ack", "cid": "gc1", "seq": 0}, expected] or a.frames == [expected, {"t": "ack", "cid": "gc1", "seq": 0}]
        assert s.frames == [expected] and o.frames == [expected]
        assert l.frames == []  # not a member

    run_with_service(tmp_path, scenario)


def test_group_ids_are_numbered_by_the_server(tmp_path):
    async def scenario(service):
        await signup(service, "ahmed", "sara")
        a = await connect(service, "ahmed")
        await make_group(service, a, "one", ["sara"], cid="x1")
        await make_group(service, a, "two", ["sara"], cid="x2")
        assert [f["chat"] for f in a.of("group")] == ["g:1", "g:2"]

    run_with_service(tmp_path, scenario)


def test_create_group_validation(tmp_path):
    async def scenario(service):
        await signup(service, "ahmed", "sara")
        a = await connect(service, "ahmed")

        async def code(frame):
            a.clear()
            await service.on_message(a, {"t": "group.create", "cid": "g", **frame})
            return a.of("err")[0]["code"], len(a.of("group"))

        assert await code({"name": "x", "members": ["ghost"]}) == ("bad_frame", 0)  # unknown user
        assert await code({"name": "x", "members": []}) == ("bad_frame", 0)
        assert await code({"name": "x", "members": ["ahmed"]}) == ("bad_frame", 0)  # only the creator
        assert await code({"name": "", "members": ["sara"]}) == ("bad_frame", 0)
        assert await code({"name": "x" * 41, "members": ["sara"]}) == ("bad_frame", 0)
        assert await code({"name": "x", "members": "sara"}) == ("bad_frame", 0)
        assert await code({"name": "x", "members": [1]}) == ("bad_frame", 0)
        assert service.store.reader.execute("SELECT COUNT(*) FROM chats WHERE kind = 'group'").fetchone()[0] == 0

    run_with_service(tmp_path, scenario)


def test_retrying_group_create_does_not_make_a_second_group(tmp_path):
    async def scenario(service):
        await signup(service, "ahmed", "sara")
        a = await connect(service, "ahmed")
        s = await connect(service, "sara")
        await make_group(service, a, "team", ["sara"])
        a.clear(), s.clear()
        await make_group(service, a, "team", ["sara"])  # same cid: the outbox resent it
        assert a.of("ack") == [{"t": "ack", "cid": "gc1", "seq": 0}]
        assert [f["chat"] for f in a.of("group")] == ["g:1"]
        assert s.frames == []  # the others are not told twice
        assert service.store.reader.execute("SELECT COUNT(*) FROM chats WHERE kind = 'group'").fetchone()[0] == 1

    run_with_service(tmp_path, scenario)


def test_group_message_reaches_members_only_and_never_a_direct_chat(tmp_path):
    async def scenario(service):
        await signup(service, "ahmed", "sara", "omar", "lina")
        a, s, o, l = [await connect(service, u) for u in ("ahmed", "sara", "omar", "lina")]
        await make_group(service, a, "team", ["sara", "omar"])
        for c in (a, s, o, l):
            c.clear()
        await send(service, s, "g:1", "hello team", "m1")
        assert [f["body"] for f in a.of("msg")] == ["hello team"]
        assert [f["body"] for f in o.of("msg")] == ["hello team"]
        assert s.of("msg") == []  # the sender gets an ack instead
        assert s.of("ack") == [{"t": "ack", "cid": "m1", "seq": 1}]
        assert l.frames == []
        assert a.of("msg")[0]["chat"] == "g:1" and a.of("msg")[0]["from"] == "sara"
        # a direct chat between the same people is a different chat
        await send(service, s, "dm:ahmed|sara", "private", "m2")
        assert [f["chat"] for f in a.of("msg")] == ["g:1", "dm:ahmed|sara"]
        assert [f["body"] for f in o.of("msg")] == ["hello team"]

    run_with_service(tmp_path, scenario)


def test_outsider_cannot_send_to_a_group_or_add_members(tmp_path):
    async def scenario(service):
        await signup(service, "ahmed", "sara", "omar", "lina")
        a, l = await connect(service, "ahmed"), await connect(service, "lina")
        await make_group(service, a, "team", ["sara"])
        l.clear()
        await send(service, l, "g:1", "let me in", "m1")
        await service.on_message(l, {"t": "group.add", "cid": "ad1", "chat": "g:1", "members": ["lina"]})
        assert [(f["code"], f["cid"]) for f in l.of("err")] == [("not_member", "m1"), ("not_member", "ad1")]
        assert service.store.reader.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 0

    run_with_service(tmp_path, scenario)


def test_any_member_can_add_and_online_new_member_gets_whole_history(tmp_path):
    async def scenario(service):
        await signup(service, "ahmed", "sara", "omar")
        a, s = await connect(service, "ahmed"), await connect(service, "sara")
        await make_group(service, a, "team", ["sara"])
        await send(service, a, "g:1", "first", "m1")
        await send(service, s, "g:1", "second", "m2")
        o = await connect(service, "omar")
        o.clear()
        a.clear(), s.clear()
        # sara is not the creator, but any member may add (B8)
        await service.on_message(s, {"t": "group.add", "cid": "ad1", "chat": "g:1", "members": ["omar"]})
        group = {"t": "group", "chat": "g:1", "name": "team", "members": ["ahmed", "sara", "omar"]}
        assert group in a.frames and group in s.frames and group in o.frames
        (hist,) = o.of("history")
        assert hist["chat"] == "g:1" and [m["body"] for m in hist["msgs"]] == ["first", "second"]
        assert all(m["t"] == "msg" and "seq" in m for m in hist["msgs"])
        # later messages arrive normally
        o.clear()
        await send(service, a, "g:1", "third", "m3")
        assert [f["body"] for f in o.of("msg")] == ["third"] and o.of("history") == []

    run_with_service(tmp_path, scenario)


def test_member_added_while_offline_gets_history_on_connect_exactly_once(tmp_path):
    async def scenario(service):
        await signup(service, "ahmed", "sara", "omar")
        a, s = await connect(service, "ahmed"), await connect(service, "sara")
        await make_group(service, a, "team", ["sara"])
        await send(service, a, "g:1", "old1", "m1")
        await send(service, s, "g:1", "old2", "m2")
        await service.on_message(a, {"t": "group.add", "cid": "ad1", "chat": "g:1", "members": ["omar"]})  # omar is offline
        await send(service, a, "g:1", "after join", "m3")
        o = await connect(service, "omar", last_seq=0)
        (hist,) = o.of("history")
        # the history is read when omar connects, so it already holds the message sent after he joined
        assert [m["body"] for m in hist["msgs"]] == ["old1", "old2", "after join"]
        assert o.of("msg") == []  # the replay does not repeat what the history holds
        assert [c["chat"] for c in o.of("welcome")[0]["chats"]] == ["g:1"]
        await service.store.flush()
        o2 = await connect(service, "omar", last_seq=0)  # the next connect: history is not sent again
        assert o2.of("history") == []
        assert [f["body"] for f in o2.of("msg")] == ["old1", "old2", "after join"]  # lastSeq 0 replays all

    run_with_service(tmp_path, scenario)


def test_add_validation_and_repeats(tmp_path):
    async def scenario(service):
        await signup(service, "ahmed", "sara", "omar")
        a, s = await connect(service, "ahmed"), await connect(service, "sara")
        await make_group(service, a, "team", ["sara"])
        a.clear(), s.clear()
        await service.on_message(a, {"t": "group.add", "cid": "x", "chat": "g:1", "members": ["ghost"]})
        await service.on_message(a, {"t": "group.add", "cid": "y", "chat": "dm:ahmed|sara", "members": ["omar"]})
        await service.on_message(a, {"t": "group.add", "cid": "z", "chat": "g:1", "members": []})
        assert [e["code"] for e in a.of("err")] == ["bad_frame"] * 3
        a.clear()
        await service.on_message(a, {"t": "group.add", "cid": "w", "chat": "g:1", "members": ["sara"]})  # already a member
        assert a.frames == [{"t": "ack", "cid": "w", "seq": 0}] and s.frames == []

    run_with_service(tmp_path, scenario)


def test_history_arrives_after_the_replay_when_added_during_a_connect(tmp_path):
    """New member who is online gets exactly one copy of each old message, whether by history or by replay."""

    async def scenario(service):
        await signup(service, "ahmed", "sara", "omar")
        a, s = await connect(service, "ahmed"), await connect(service, "sara")
        await make_group(service, a, "team", ["sara"])
        for i in range(5):
            await send(service, a, "g:1", f"m{i}", f"c{i}")
        o = await connect(service, "omar", last_seq=0)
        await service.on_message(a, {"t": "group.add", "cid": "ad", "chat": "g:1", "members": ["omar"]})
        o.clear()
        await service.on_disconnect(o)
        o2 = await connect(service, "omar", last_seq=0)  # reconnects with lastSeq 0 after being added
        assert o2.of("history") == [] or len(o2.of("history")) == 1
        bodies = [m["body"] for h in o2.of("history") for m in h["msgs"]] + [f["body"] for f in o2.of("msg")]
        assert sorted(bodies) == [f"m{i}" for i in range(5)] and len(bodies) == 5

    run_with_service(tmp_path, scenario)
