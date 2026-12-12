"""Contract rule 10: drop connections at random while 10,000 messages are sent; at the end 0 lost and 0 shown twice.

The test runs the real ChatService on a real SQLite file. Phones are simulated by `Phone`, which follows the
phone rules of the contract: keep an outbox and resend with the same cid until acked, remember the highest
seq received (its cursor), send it as lastSeq on every connect, skip a msg whose seq it already holds.

World (as in bench/benchmarks.md B2): 20 users, 30 chats (18 direct, 12 groups of 3 to 6 members).
Faults, before each message:
  - 10%: an online phone drops. Its last 0 to 3 unread frames are lost in flight (pushes and acks alike).
         The server may notice at once, or only a few steps later (a "zombie" connection that swallows pushes).
  - 30%: an offline phone reconnects with its cursor and resends its outbox.
  - 5%:  a phone resends its whole outbox for no reason (a slow ack, the 3 s retry), which creates duplicates.
At the end every phone reconnects once and the outboxes drain. Then we check:
  0 lost, 0 shown twice, nothing delivered to a non-member, each message stored once, every connection in seq order.

Run:  pytest tests/test_integration.py        (about 10 seconds)
Other seeds:  SEED=7 pytest tests/test_integration.py
"""

import asyncio
import os
import pathlib
import random
import sys

ROOT = str(pathlib.Path(__file__).resolve().parents[1])
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from server.app.chat_service import ChatService  # noqa: E402
from server.app.store import Store  # noqa: E402

USERS = 20
DIRECT_CHATS = 18
GROUPS = 12
MESSAGES = 10_000
SEED = int(os.environ.get("SEED", "1"))


class FakeConn:
    def __init__(self, user):
        self.user = user
        self.protocol = "ws"
        self.frames = []  # frames that reached the phone and were not read yet
        self.dead = False
        self.last_seq = -1  # rule 6: msg seq must only increase on one connection

    def send(self, frame):
        if not self.dead:
            self.frames.append(frame)


class Phone:
    def __init__(self, name):
        self.name = name
        self.held = {}  # seq -> msg frame received from the server (after skipping repeated seqs)
        self.own = set()  # (me, cid) of messages I typed: the screen shows them at once, the server does not push them back
        self.cursor = 0  # highest seq received
        self.outbox = {}  # cid -> frame, until acked
        self.conn = None
        self.chats = set()
        self.repeats = 0  # msg frames that arrived with a seq already held (the phone skips them)
        self.counter = 0

    def read(self, lose_last=0):
        """Process the frames that reached the phone. `lose_last` frames at the end are lost in flight."""
        frames = self.conn.frames
        keep = len(frames) - lose_last if lose_last else len(frames)
        for f in frames[: max(keep, 0)]:
            self._handle(f)
        frames.clear()

    def _handle(self, f):
        t = f["t"]
        if t == "welcome":
            self.chats |= {c["chat"] for c in f["chats"]}
        elif t == "group":
            self.chats.add(f["chat"])
        elif t == "msg":
            assert f["seq"] > self.conn.last_seq, f"{self.name}: seq {f['seq']} after {self.conn.last_seq} on one connection"
            self.conn.last_seq = f["seq"]
            if f["seq"] in self.held:
                self.repeats += 1
            else:
                self.held[f["seq"]] = f
            self.cursor = max(self.cursor, f["seq"])
        elif t == "history":
            for m in f["msgs"]:
                self.held.setdefault(m["seq"], m)  # does not move the cursor
        elif t == "ack":
            self.outbox.pop(f["cid"], None)
        elif t == "err":
            raise AssertionError(f"{self.name} got an error: {f}")


def test_ten_thousand_messages_with_random_disconnects(tmp_path):
    asyncio.run(_scenario(tmp_path))


async def _scenario(tmp_path):
    rnd = random.Random(SEED)
    store = Store(tmp_path / "integration.db").start()
    service = ChatService(store, pbkdf2_iterations=1000)
    names = [f"user{i:02d}" for i in range(USERS)]
    phones = {n: Phone(n) for n in names}
    zombies = []  # (conn, steps until the server notices)

    try:
        for n in names:
            assert await service.register(n, "secret1") == {"ok": True}

        async def connect(phone):
            conn = FakeConn(phone.name)
            phone.conn = conn
            await service.on_connect(conn, phone.name, phone.cursor)
            phone.read()
            resend(phone)

        def resend(phone):
            for frame in list(phone.outbox.values()):
                service.on_message(phone.conn, dict(frame))

        for n in names:
            await connect(phones[n])

        # ---- the world: 18 direct chats and 12 groups, created through the real frames -------------------
        chat_members = {}  # chat id -> members, the ground truth
        pairs = set()
        while len(pairs) < DIRECT_CHATS:
            a, b = rnd.sample(names, 2)
            pairs.add(tuple(sorted((a, b))))
        for a, b in pairs:
            chat_members[f"dm:{a}|{b}"] = [a, b]
        for g in range(GROUPS):
            members = rnd.sample(names, rnd.randint(3, 6))
            creator, others = members[0], members[1:]
            await service.on_message(phones[creator].conn, {"t": "group.create", "cid": f"grp{g}", "name": f"group {g}", "members": others})
        await store.flush()
        for p in phones.values():
            p.read()
        for p in phones.values():
            for chat in p.chats:
                if chat.startswith("g:"):
                    chat_members.setdefault(chat, [])
        for n, p in phones.items():
            for chat in p.chats:
                if chat.startswith("g:") and n not in chat_members[chat]:
                    chat_members[chat].append(n)
        assert len([c for c in chat_members if c.startswith("g:")]) == GROUPS
        my_chats = {n: [c for c, m in chat_members.items() if n in m] for n in names}
        senders = [n for n in names if my_chats[n]]

        sent = []  # ground truth: (sender, cid, chat)
        stats = {"drops": 0, "reconnects": 0, "blind_resends": 0}

        # ---- the storm ---------------------------------------------------------------------------------
        for i in range(MESSAGES):
            # the server finally notices zombie connections
            for z in list(zombies):
                z[1] -= 1
                if z[1] <= 0:
                    service.on_disconnect(z[0])
                    zombies.remove(z)

            if rnd.random() < 0.10:
                online = [p for p in phones.values() if p.conn]
                if online:
                    p = rnd.choice(online)
                    p.read(lose_last=rnd.randint(0, 3))  # whatever was still on its way is lost
                    p.conn.dead = True
                    if rnd.random() < 0.6:
                        service.on_disconnect(p.conn)
                    else:
                        zombies.append([p.conn, rnd.randint(1, 40)])
                    p.conn = None
                    stats["drops"] += 1
            if rnd.random() < 0.30:
                offline = [p for p in phones.values() if not p.conn]
                if offline:
                    await connect(rnd.choice(offline))
                    stats["reconnects"] += 1
            if rnd.random() < 0.05:
                online = [p for p in phones.values() if p.conn and p.outbox]
                if online:
                    resend(rnd.choice(online))
                    stats["blind_resends"] += 1

            sender = phones[rnd.choice(senders)]
            chat = rnd.choice(my_chats[sender.name])
            sender.counter += 1
            cid = f"{sender.name}-{sender.counter}-{rnd.getrandbits(24):06x}"
            frame = {"t": "msg", "cid": cid, "chat": chat, "body": f"m{i}", "enc": rnd.random() < 0.3, "ts": i}
            sender.outbox[cid] = frame  # kept until acked
            sender.own.add((sender.name, cid))
            sent.append((sender.name, cid, chat))
            if sender.conn:
                service.on_message(sender.conn, dict(frame))

            if i % 20 == 0:
                await store.flush()
                for p in phones.values():
                    if p.conn:
                        p.read()
            elif i % 5 == 0:
                await asyncio.sleep(0)

        # ---- end: everyone is online, outboxes drain, everything is synced -----------------------------------
        for z in zombies:
            service.on_disconnect(z[0])
        for p in phones.values():
            if p.conn:
                p.read()
                p.conn.dead = True  # a clean reconnect for everybody, with their real cursors
                service.on_disconnect(p.conn)
                p.conn = None
        for p in phones.values():
            await connect(p)
        for _ in range(10):
            await store.flush()
            for p in phones.values():
                p.read()
            pending = [p for p in phones.values() if p.outbox]
            if not pending:
                break
            for p in pending:
                resend(p)
        await store.flush()
        for p in phones.values():
            p.read()

        # ---- the checks ----------------------------------------------------------------------------------------
        assert all(not p.outbox for p in phones.values()), "some messages were never acknowledged"

        stored = store.reader.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
        assert stored == len(sent) == MESSAGES, f"stored {stored} rows for {len(sent)} sent messages"

        expected = {n: set() for n in names}
        for sender, cid, chat in sent:
            for member in chat_members[chat]:
                expected[member].add((sender, cid))

        lost = shown_twice = leaked = 0
        for n, p in phones.items():
            received = [(m["from"], m["cid"]) for _, m in sorted(p.held.items())]
            shown_twice += len(received) - len(set(received))  # the same message under two different seqs
            lost += len(expected[n] - (set(received) | p.own))
            leaked += len(set(received) - expected[n])
        total_deliveries = sum(len(e) for e in expected.values())
        print(
            f"\n{MESSAGES} messages, {total_deliveries} deliveries expected, {stats['drops']} drops, "
            f"{stats['reconnects']} reconnects, {stats['blind_resends']} blind resends, "
            f"{sum(p.repeats for p in phones.values())} repeated frames skipped by phones"
        )
        assert lost == 0, f"{lost} messages lost"
        assert shown_twice == 0, f"{shown_twice} messages shown twice"
        assert leaked == 0, f"{leaked} messages delivered to someone outside the chat"
    finally:
        await service.aclose()
