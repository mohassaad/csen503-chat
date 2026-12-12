"""B3 / B4 / rule 7: a message is stored once, however many times the phone sends it."""

import asyncio

from chat_fakes import CountingMetrics, FakeConn, connect, run_with_service, send, signup


def count(service, sql="SELECT COUNT(*) FROM messages"):
    return service.store.reader.execute(sql).fetchone()[0]


def test_resend_gets_the_original_ack_and_is_not_pushed_again(tmp_path):
    async def scenario(service):
        await signup(service, "ahmed", "sara")
        a = await connect(service, "ahmed")
        s = await connect(service, "sara")
        a.clear(), s.clear()
        await send(service, a, "dm:ahmed|sara", "once", "c1")
        await send(service, a, "dm:ahmed|sara", "once", "c1")
        await send(service, a, "dm:ahmed|sara", "once", "c1")
        assert a.of("ack") == [{"t": "ack", "cid": "c1", "seq": 1}] * 3  # same ack every time
        assert len(s.of("msg")) == 1  # pushed once
        assert count(service) == 1

    run_with_service(tmp_path, scenario)


def test_duplicate_is_detected_per_sender(tmp_path):
    async def scenario(service):
        await signup(service, "ahmed", "sara")
        a = await connect(service, "ahmed")
        s = await connect(service, "sara")
        await send(service, a, "dm:ahmed|sara", "from ahmed", "same-cid")
        await send(service, s, "dm:ahmed|sara", "from sara", "same-cid")  # UNIQUE(sender, cid): different sender
        assert count(service) == 2

    run_with_service(tmp_path, scenario)


def test_lost_ack_then_retry_on_a_new_connection(tmp_path):
    """The message was saved but the ack never reached the phone; after reconnecting it resends the same cid."""

    async def scenario(service):
        await signup(service, "ahmed", "sara")
        a = await connect(service, "ahmed")
        s = await connect(service, "sara")
        fut = service.on_message(a, {"t": "msg", "cid": "c1", "chat": "dm:ahmed|sara", "body": "hi", "enc": False, "ts": 1})
        a.dead = True  # the link dies before the ack arrives
        await fut
        assert a.of("ack") == []
        await service.on_disconnect(a)
        a2 = await connect(service, "ahmed", last_seq=0)
        a2.clear()
        await send(service, a2, "dm:ahmed|sara", "hi", "c1")  # the outbox retry, same cid
        assert a2.of("ack") == [{"t": "ack", "cid": "c1", "seq": 1}]
        assert count(service) == 1
        assert len(s.of("msg")) == 1

    run_with_service(tmp_path, scenario)


def test_many_resends_at_once_store_one_row(tmp_path):
    async def scenario(service):
        await signup(service, "ahmed", "sara")
        a = await connect(service, "ahmed")
        s = await connect(service, "sara")
        frame = {"t": "msg", "cid": "burst", "chat": "dm:ahmed|sara", "body": "x", "enc": False, "ts": 1}
        await asyncio.gather(*(service.on_message(a, dict(frame)) for _ in range(50)))  # queued back to back
        assert count(service) == 1
        assert {f["seq"] for f in a.of("ack")} == {1} and len(a.of("ack")) == 50
        assert len(s.of("msg")) == 1

    run_with_service(tmp_path, scenario)


def test_duplicate_metric(tmp_path):
    async def scenario(service):
        await signup(service, "ahmed", "sara")
        a = await connect(service, "ahmed")
        for _ in range(4):
            await send(service, a, "dm:ahmed|sara", "x", "c1")

    metrics = CountingMetrics()
    run_with_service(tmp_path, scenario, metrics=metrics)
    assert metrics.counts["duplicates_dropped"] == 3 and metrics.counts["acks_sent"] == 4


def test_database_enforces_uniqueness_even_if_the_check_is_bypassed(tmp_path):
    import sqlite3

    async def scenario(service):
        await signup(service, "ahmed", "sara")
        a = await connect(service, "ahmed")
        await send(service, a, "dm:ahmed|sara", "x", "c1")
        try:
            await service.store.write(
                lambda db: db.execute("INSERT INTO messages (cid, sender, chat, body, enc, ts) VALUES ('c1','ahmed','dm:ahmed|sara','y',0,1)")
            )
        except sqlite3.IntegrityError:
            return "rejected"
        return "stored"

    assert run_with_service(tmp_path, scenario) == "rejected"
