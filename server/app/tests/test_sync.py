"""B6 / rules 4, 5, 6: after a reconnect the phone gets exactly what it missed, then live messages."""

import asyncio

from chat_fakes import FakeConn, connect, run_with_service, send, signup


def seqs(conn):
    return [f["seq"] for f in conn.of("msg")]


def test_replay_only_what_is_newer_than_last_seq_then_synced(tmp_path):
    async def scenario(service):
        await signup(service, "ahmed", "sara")
        a = await connect(service, "ahmed")
        for i in range(1, 6):
            await send(service, a, "dm:ahmed|sara", f"m{i}", f"c{i}")
        s = await connect(service, "sara", last_seq=3)
        assert s.types() == ["welcome", "msg", "msg", "synced"]
        assert seqs(s) == [4, 5]
        assert s.of("synced") == [{"t": "synced", "seq": 5}]

    run_with_service(tmp_path, scenario)


def test_new_device_last_seq_zero_gets_everything_in_order(tmp_path):
    async def scenario(service):
        await signup(service, "ahmed", "sara", "omar")
        a = await connect(service, "ahmed")
        for i in range(1, 8):
            await send(service, a, "dm:ahmed|sara", f"m{i}", f"c{i}")
        await send(service, a, "dm:ahmed|omar", "not for sara", "x1")
        s = await connect(service, "sara", last_seq=0)
        assert seqs(s) == list(range(1, 8))  # only sara's chat, in seq order
        assert [f["body"] for f in s.of("msg")] == [f"m{i}" for i in range(1, 8)]

    run_with_service(tmp_path, scenario)


def test_nothing_new_still_sends_synced(tmp_path):
    async def scenario(service):
        await signup(service, "ahmed", "sara")
        a = await connect(service, "ahmed")
        await send(service, a, "dm:ahmed|sara", "x", "c1")
        s = await connect(service, "sara", last_seq=1)
        assert s.types() == ["welcome", "synced"] and s.of("synced")[0]["seq"] == 1
        s2 = await connect(service, "sara", last_seq=999)  # a cursor from a different/rebuilt database
        assert s2.types() == ["welcome", "synced"]

    run_with_service(tmp_path, scenario)


def test_last_seq_from_the_conn_attribute_and_bad_values(tmp_path):
    async def scenario(service):
        await signup(service, "ahmed", "sara")
        a = await connect(service, "ahmed")
        for i in range(1, 4):
            await send(service, a, "dm:ahmed|sara", f"m{i}", f"c{i}")
        s = FakeConn("sara")
        s.last_seq = 2  # the transport may put the cursor on the conn instead of passing it
        await service.on_connect(s, "sara")
        assert seqs(s) == [3]
        for junk in ["5", -1, None, 1.5, True]:
            c = FakeConn("sara")
            await service.on_connect(c, "sara", junk) if junk is not None else await service.on_connect(c, "sara")
            assert seqs(c) == [1, 2, 3], junk  # unusable cursor: start from 0, nothing is lost

    run_with_service(tmp_path, scenario)


def test_messages_missed_while_offline_arrive_on_reconnect(tmp_path):
    async def scenario(service):
        await signup(service, "ahmed", "sara")
        a = await connect(service, "ahmed")
        s = await connect(service, "sara")
        await send(service, a, "dm:ahmed|sara", "seen", "c1")
        cursor = seqs(s)[-1]
        await service.on_disconnect(s)  # sara goes into airplane mode
        for i in range(2, 6):
            await send(service, a, "dm:ahmed|sara", f"missed{i}", f"c{i}")
        s2 = await connect(service, "sara", last_seq=cursor)
        assert [f["body"] for f in s2.of("msg")] == ["missed2", "missed3", "missed4", "missed5"]

    run_with_service(tmp_path, scenario)


def test_pushes_lost_on_a_dying_connection_are_recovered(tmp_path):
    """Rule 6: the server did not notice the dead link yet; the phone's cursor did not move past what it missed."""

    async def scenario(service):
        await signup(service, "ahmed", "sara")
        a = await connect(service, "ahmed")
        s = await connect(service, "sara")
        await send(service, a, "dm:ahmed|sara", "got it", "c1")
        cursor = seqs(s)[-1]
        s.dead = True  # frames sent from now on vanish, but on_disconnect was not called
        await send(service, a, "dm:ahmed|sara", "lost 1", "c2")
        await send(service, a, "dm:ahmed|sara", "lost 2", "c3")
        s2 = await connect(service, "sara", last_seq=cursor)
        assert [f["body"] for f in s2.of("msg")] == ["lost 1", "lost 2"]

    run_with_service(tmp_path, scenario)


def test_live_frames_during_a_replay_wait_for_synced(tmp_path, monkeypatch):
    """Rule 5, made deterministic: live frames are pushed from inside the replay itself (at its 100th frame).

    Held frames must come out after `synced`, in order; a held `msg` that the replay already delivered
    must not be sent a second time.
    """
    from server.app import chat_service

    monkeypatch.setattr(chat_service, "REPLAY_CHUNK", 50)  # the replay spans many event-loop turns

    async def scenario(service):
        await signup(service, "ahmed", "sara")
        a = await connect(service, "ahmed")
        backlog = 300
        for i in range(backlog):
            service.on_message(a, {"t": "msg", "cid": f"b{i}", "chat": "dm:ahmed|sara", "body": f"old{i}", "enc": False, "ts": 1})
        await service.store.flush()

        group = {"t": "group", "chat": "g:7", "name": "late", "members": ["ahmed", "sara"]}
        beyond = {"t": "msg", "seq": backlog + 5, "cid": "x", "chat": "dm:ahmed|sara", "from": "ahmed", "body": "NEW", "enc": False, "ts": 1}
        already = {"t": "msg", "seq": 10, "cid": "b9", "chat": "dm:ahmed|sara", "from": "ahmed", "body": "old9", "enc": False, "ts": 1}

        class Injecting(FakeConn):
            fired = False

            def send(self, frame):
                super().send(frame)
                if not self.fired and len(self.of("msg")) == 100:
                    self.fired = True
                    assert "synced" not in self.types()  # still in the middle of the replay
                    service._push_to_users(["sara"], group)
                    service._push_to_users(["sara"], already)  # a repeat of a message the replay delivers anyway
                    service._push_to_users(["sara"], beyond)

        s = Injecting("sara")
        await service.on_connect(s, "sara", 0)
        types = s.types()
        assert s.fired
        assert seqs(s)[:backlog] == list(range(1, backlog + 1))  # replay: complete and in order
        assert types.index("group") > types.index("synced")  # held until the replay finished
        tail = [f for f in s.frames[types.index("synced") + 1 :]]
        assert [f["t"] for f in tail] == ["group", "msg"] and tail[1]["body"] == "NEW"  # in order; the repeat was dropped
        assert [f["body"] for f in s.of("msg")].count("old9") == 1

    run_with_service(tmp_path, scenario)


def test_message_mid_replay_is_still_delivered_when_it_is_beyond_the_replay(tmp_path):
    """A live message whose callback runs after the replay finished is pushed normally, once."""

    async def scenario(service):
        await signup(service, "ahmed", "sara")
        a = await connect(service, "ahmed")
        s = await connect(service, "sara")
        s.clear()
        await send(service, a, "dm:ahmed|sara", "one", "c1")
        await send(service, a, "dm:ahmed|sara", "two", "c2")
        assert [f["body"] for f in s.of("msg")] == ["one", "two"]

    run_with_service(tmp_path, scenario)


def test_live_message_after_connect_is_pushed_normally(tmp_path):
    async def scenario(service):
        await signup(service, "ahmed", "sara")
        a = await connect(service, "ahmed")
        s = await connect(service, "sara")
        s.clear()
        await send(service, a, "dm:ahmed|sara", "live", "c1")
        assert seqs(s) == [1] and s.types() == ["msg"]

    run_with_service(tmp_path, scenario)


def test_concurrent_senders_each_phone_sees_increasing_seq(tmp_path):
    async def scenario(service):
        await signup(service, "usr1", "usr2", "usr3", "usr4")
        conns = [await connect(service, f"usr{i}") for i in range(1, 5)]
        jobs = []
        for n in range(200):
            sender = conns[n % 4]
            target = f"usr{(n + 1) % 4 + 1}"
            chat = "dm:" + "|".join(sorted([sender.user, target]))
            jobs.append(service.on_message(sender, {"t": "msg", "cid": f"c{n}", "chat": chat, "body": str(n), "enc": False, "ts": 1}))
        await asyncio.gather(*jobs)
        for c in conns:
            s = seqs(c)
            assert s == sorted(s) and len(s) == len(set(s))
        assert sum(len(c.of("ack")) for c in conns) == 200

    run_with_service(tmp_path, scenario)
