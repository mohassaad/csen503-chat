"""Accounts, tokens and the basic send / ack / push path (contract sections 2, 3 and 7)."""

import asyncio

from chat_fakes import CountingMetrics, FakeConn, connect, run_with_service, send, signup
from server.app import chats, users


def test_register_rules(tmp_path):
    async def scenario(service):
        assert await service.register("sara", "secret1") == {"ok": True}
        for bad_name in ["ab", "x" * 21, "has space", "bad-name", "", None, 5]:
            r = await service.register(bad_name, "secret1")
            assert r["t"] == "err" and r["code"] == "bad_frame", bad_name
        assert (await service.register("newuser", "short"))["code"] == "bad_frame"
        assert (await service.register("newuser", None))["code"] == "bad_frame"
        # case-insensitive and unique
        assert (await service.register("SARA", "secret1"))["code"] == "bad_frame"
        assert (await service.register("Sara_2", "secret1")) == {"ok": True}

    run_with_service(tmp_path, scenario)


def test_login_and_tokens(tmp_path):
    async def scenario(service):
        await signup(service, "sara")
        ok = await service.login("Sara", "secret1")  # user name is case-insensitive
        assert ok["user"] == "sara" and len(ok["token"]) >= 40
        assert service.user_for_token(ok["token"]) == "sara"
        t2 = (await service.login("sara", "secret1"))["token"]
        assert t2 != ok["token"]  # every login makes a new random token
        # bad credentials
        for user, pw in [("sara", "wrong-pass"), ("nobody", "secret1"), (None, "x"), ("sara", None), ("sara", "x" * 500)]:
            r = await service.login(user, pw)
            assert r["t"] == "err" and "token" not in r
        # bad tokens
        for bad in ["", "nope", None, 123, ok["token"][:-1] + "!"]:
            assert service.user_for_token(bad) is None
        service.logout(ok["token"])
        assert service.user_for_token(ok["token"]) is None
        assert service.user_for_token(t2) == "sara"

    run_with_service(tmp_path, scenario)


def test_passwords_are_salted_hashes(tmp_path):
    async def scenario(service):
        await signup(service, "sara", "omar")
        rows = service.store.reader.execute("SELECT username, pw FROM users ORDER BY username").fetchall()
        hashes = [r["pw"] for r in rows]
        assert all(h.startswith("pbkdf2_sha256$1000$") for h in hashes)
        assert all("secret1" not in h for h in hashes)
        assert hashes[0] != hashes[1]  # same password, different random salt
        assert users.verify_password("secret1", hashes[0]) and not users.verify_password("Secret1", hashes[0])

    run_with_service(tmp_path, scenario)


def test_direct_message_ack_and_push(tmp_path):
    async def scenario(service):
        await signup(service, "ahmed", "sara")
        a = await connect(service, "ahmed")
        s = await connect(service, "sara")
        assert a.frames[0] == {"t": "welcome", "user": "ahmed", "chats": []}
        assert a.types() == ["welcome", "synced"]
        a.clear(), s.clear()

        await send(service, a, "dm:ahmed|sara", "hello sara", "c1", ts=1234)
        assert a.frames == [{"t": "ack", "cid": "c1", "seq": 1}]  # the sender gets an ack, not its own push
        assert s.frames == [
            {"t": "msg", "seq": 1, "cid": "c1", "chat": "dm:ahmed|sara", "from": "ahmed", "body": "hello sara", "enc": False, "ts": 1234}
        ]
        # the id may be written in either order; the stored chat id is the sorted form
        await send(service, s, "dm:sara|ahmed", "hi ahmed", "c1")  # same cid, different sender: a new message
        assert s.of("ack")[-1] == {"t": "ack", "cid": "c1", "seq": 2}
        assert a.of("msg")[-1]["chat"] == "dm:ahmed|sara" and a.of("msg")[-1]["seq"] == 2

    run_with_service(tmp_path, scenario)


def test_welcome_lists_chats_with_members(tmp_path):
    async def scenario(service):
        await signup(service, "ahmed", "sara", "omar")
        a = await connect(service, "ahmed")
        await send(service, a, "dm:ahmed|sara", "x", "c1")
        o = await connect(service, "omar")
        a2 = await connect(service, "ahmed")
        assert a2.of("welcome")[0]["chats"] == [{"chat": "dm:ahmed|sara", "name": "sara", "members": ["ahmed", "sara"]}]
        assert o.of("welcome")[0]["chats"] == []

    run_with_service(tmp_path, scenario)


def test_saved_before_ack_and_before_push(tmp_path):
    """Rule 3: when the ack and the push go out, the message is already in the database."""

    async def scenario(service):
        await signup(service, "ahmed", "sara")
        db = service.store.reader
        seen = {}

        class Checking(FakeConn):
            def send(self, frame):
                if frame["t"] in ("ack", "msg"):
                    row = db.execute("SELECT 1 FROM messages WHERE seq = ?", (frame["seq"],)).fetchone()
                    seen[(self.user, frame["t"])] = row is not None
                super().send(frame)

        a, s = Checking("ahmed"), Checking("sara")
        await service.on_connect(a, "ahmed", 0)
        await service.on_connect(s, "sara", 0)
        await send(service, a, "dm:ahmed|sara", "hi", "c1")
        assert seen == {("ahmed", "ack"): True, ("sara", "msg"): True}

    run_with_service(tmp_path, scenario)


def test_errors_carry_cid_and_codes(tmp_path):
    async def scenario(service):
        await signup(service, "ahmed", "sara", "omar")
        a = await connect(service, "ahmed")
        o = await connect(service, "omar")
        a.clear(), o.clear()

        async def code(conn, frame):
            conn.clear()
            await service.on_message(conn, frame)
            (e,) = conn.of("err")
            return e["code"], e.get("cid")

        good = {"t": "msg", "cid": "c9", "chat": "dm:ahmed|sara", "body": "x", "enc": False, "ts": 1}
        assert await code(a, {**good, "body": ""}) == ("bad_frame", "c9")
        assert await code(a, {**good, "body": 5}) == ("bad_frame", "c9")
        assert await code(a, {**good, "enc": "yes"}) == ("bad_frame", "c9")
        assert await code(a, {**good, "ts": "now"}) == ("bad_frame", "c9")
        assert await code(a, {**good, "chat": "dm:ahmed|ghost"}) == ("bad_frame", "c9")  # unknown user
        assert await code(a, {**good, "chat": "dm:ahmed"}) == ("bad_frame", "c9")
        assert await code(a, {**good, "chat": "dm:ahmed|ahmed"}) == ("bad_frame", "c9")
        assert await code(a, {**good, "chat": "room:1"}) == ("bad_frame", "c9")
        assert await code(a, {**good, "cid": ""}) == ("bad_frame", None)
        assert await code(o, good) == ("not_member", "c9")  # omar is not in dm:ahmed|sara
        assert await code(a, {**good, "chat": "g:99"}) == ("not_member", "c9")  # no such group
        # nothing above was stored
        assert service.store.reader.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 0

    run_with_service(tmp_path, scenario)


def test_not_logged_in_and_unknown_frames(tmp_path):
    async def scenario(service):
        await signup(service, "ahmed")
        stranger = FakeConn()  # the transport never authenticated this connection
        await service.on_message(stranger, {"t": "msg", "cid": "c1", "chat": "dm:a|b", "body": "x", "enc": False, "ts": 1})
        assert stranger.frames == [{"t": "err", "code": "bad_token", "msg": "not logged in", "cid": "c1"}]
        a = await connect(service, "ahmed")
        a.clear()
        await service.on_message(a, {"t": "ping"})
        assert a.frames == [{"t": "pong"}]
        a.clear()
        for junk in [{"t": "nonsense"}, {"no": "type"}, "text", None, 5, []]:
            await service.on_message(a, junk)
        assert a.frames == []  # unknown types are ignored

    run_with_service(tmp_path, scenario)


def test_disconnect_does_not_affect_others(tmp_path):
    async def scenario(service):
        await signup(service, "ahmed", "sara", "omar")
        a = await connect(service, "ahmed")
        s = await connect(service, "sara")
        o = await connect(service, "omar")
        await service.on_message(a, {"t": "group.create", "cid": "g1", "name": "team", "members": ["sara", "omar"]})
        assert service.online_users() == ["ahmed", "omar", "sara"]
        await service.on_disconnect(s)
        await service.on_disconnect(s)  # twice is harmless
        assert service.online_users() == ["ahmed", "omar"]
        a.clear(), o.clear(), s.clear()
        await send(service, a, "g:1", "still works", "m1")
        assert [f["body"] for f in o.of("msg")] == ["still works"]
        assert s.frames == []  # a closed connection gets nothing

    run_with_service(tmp_path, scenario)


def test_second_device_gets_my_messages(tmp_path):
    async def scenario(service):
        await signup(service, "ahmed", "sara")
        phone = await connect(service, "ahmed")
        laptop = await connect(service, "ahmed")
        sara = await connect(service, "sara")
        phone.clear(), laptop.clear()
        await send(service, phone, "dm:ahmed|sara", "from my phone", "c1")
        assert [f["t"] for f in phone.frames] == ["ack"]
        assert [f["body"] for f in laptop.of("msg")] == ["from my phone"]
        assert [f["body"] for f in sara.of("msg")] == ["from my phone"]

    run_with_service(tmp_path, scenario)


def test_seq_is_one_global_increasing_counter(tmp_path):
    async def scenario(service):
        await signup(service, "ahmed", "sara", "omar")
        a = await connect(service, "ahmed")
        s = await connect(service, "sara")
        await send(service, a, "dm:ahmed|sara", "1", "c1")
        await send(service, s, "dm:ahmed|sara", "2", "c2")
        await send(service, a, "dm:ahmed|omar", "3", "c3")  # another chat uses numbers too (rule 8: gaps are normal)
        await send(service, a, "dm:ahmed|sara", "4", "c4")
        assert [f["seq"] for f in a.of("ack")] == [1, 3, 4]
        assert [f["seq"] for f in s.of("msg")] == [1, 4]  # sara sees a gap: seq 3 is not hers

    run_with_service(tmp_path, scenario)


def test_everything_survives_a_restart(tmp_path):
    async def first(service):
        await signup(service, "ahmed", "sara")
        a = await connect(service, "ahmed")
        await send(service, a, "dm:ahmed|sara", "before restart", "c1")

    async def second(service):
        assert (await service.login("ahmed", "secret1"))["user"] == "ahmed"  # accounts persisted
        s = await connect(service, "sara", 0)
        assert [f["body"] for f in s.of("msg")] == ["before restart"]
        a = await connect(service, "ahmed")
        await send(service, a, "dm:ahmed|sara", "after restart", "c2")
        assert s.of("msg")[-1]["seq"] == 2  # the counter continues, it does not restart at 1

    run_with_service(tmp_path, first)
    run_with_service(tmp_path, second)


def test_metrics_hooks(tmp_path):
    async def scenario(service):
        await signup(service, "ahmed", "sara")
        a = await connect(service, "ahmed")
        await send(service, a, "dm:ahmed|sara", "x", "c1")
        await send(service, a, "dm:ahmed|sara", "x", "c1")
        return service.metrics.counts

    metrics = CountingMetrics()
    run_with_service(tmp_path, scenario, metrics=metrics)
    assert metrics.counts == {"acks_sent": 2, "duplicates_dropped": 1}


def test_chat_id_helpers():
    assert chats.dm_id("Sara", "ahmed") == "dm:ahmed|sara"
    assert chats.parse_dm("dm:ahmed|sara") == ("ahmed", "sara")
    assert chats.parse_dm("dm:sara|ahmed") == ("ahmed", "sara")  # accepted in any order, normalised by the service
    assert chats.parse_dm("dm:a|a") is None and chats.parse_dm("dm:a|b|c") is None and chats.parse_dm("g:1") is None


def test_message_log_shows_only_what_the_server_stores(tmp_path, monkeypatch, capsys):
    """LOG_MESSAGES: the server log of an encrypted chat holds ciphertext only (the encryption demo check)."""
    from server.app import chat_service

    async def scenario(service):
        await signup(service, "sara", "ali")
        sara = await connect(service, "sara")
        await connect(service, "ali")
        await send(service, sara, "dm:ali|sara", "hello plain", "c1", enc=False, ts=1)
        await send(service, sara, "dm:ali|sara", "Q2lwaGVydGV4dA==", "c2", enc=True, ts=2)
        await send(service, sara, "dm:ali|sara", "Q2lwaGVydGV4dA==", "c2", enc=True, ts=2)  # duplicate

    monkeypatch.setattr(chat_service, "LOG_MESSAGES", False)
    run_with_service(tmp_path, scenario, db_name="off.db")
    assert "[server log]" not in capsys.readouterr().out

    monkeypatch.setattr(chat_service, "LOG_MESSAGES", True)
    run_with_service(tmp_path, scenario, db_name="on.db")
    lines = [l for l in capsys.readouterr().out.splitlines() if l.startswith("[server log]")]
    assert len(lines) == 2  # the duplicate is not logged again
    assert "enc=False body=hello plain" in lines[0]
    assert "enc=True body=Q2lwaGVydGV4dA==" in lines[1]
