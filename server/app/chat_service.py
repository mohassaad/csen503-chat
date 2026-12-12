"""Owner: Assaad. on_connect / on_message / on_disconnect (contract section 7). Implements the 10 rules of contract section 4: save first, replay then live then 'synced', ack, fan-out.

Spec: docs/contract.md and docs/decisions.pdf.

How the pieces fit
------------------
    transport (Mostafa, Ahmed)            this file                           store.py
    --------------------------            ---------                           --------
    POST /api/register  ------------->    await service.register(...)
    POST /api/login     ------------->    await service.login(...)  -> token
    hello / SSE url     --token------>    service.user_for_token(token) -> user
                        ------------->    service.on_connect(conn, user, last_seq)
    each client frame   ------------->    service.on_message(conn, frame)  --submit-->  writer thread
    socket closed/timeout ----------->    service.on_disconnect(conn)      <--callback-- (after COMMIT)
                                          conn.send(frame)  to phones

The contract's rules, and where they are enforced here:
  1  seq comes from the database counter (store.py), never from a client
  2  one ordered path: store.submit() queue -> commit order -> callback order -> push order
  3  save first: ack and pushes are sent from the callback, which runs only after COMMIT
  4  lastSeq is the phone's cursor, passed to on_connect
  5  replay then live: `_ConnState.replaying` holds live frames in `held` until `synced` is sent
  6  frames of one connection leave in seq order (see `_deliver`: seq must always increase)
  7  duplicates: UNIQUE(sender, cid) in messages.save(); the original ack is re-sent
  8  gaps are normal: nothing here relies on seq being consecutive

Interface notes for the transport (things the contract leaves open):
  - `on_connect(conn, user, last_seq=None)`: if `last_seq` is not given, `conn.last_seq` is used (0 if missing).
  - on_connect sends `welcome`, then the replay, then `synced`. The transport must not send `welcome` itself.
  - `on_message` handles `ping` too (replies `pong`), in case the transport forwards it.
  - `err` frames carry the `cid` of the failed request when there is one, so a phone can stop retrying it.
  - `group.create` and `group.add` are answered with `ack{cid, seq: 0}` (there is no message number for them)
    plus a `group` frame; the SSE `POST /api/send` needs an ack/err to put in its response.
  - All three on_* methods return an awaitable (a Future/Task). The transport may ignore it or await it.
  - `metrics` may be any object with `incr(name, n=1)`; we report `acks_sent` and `duplicates_dropped`.
"""

import asyncio
import logging
import os
import time

from . import chats, messages, users
from .messages import BadFrame
from .sessions import Sessions

log = logging.getLogger("chat")

# Demo aid: LOG_MESSAGES=1 python -m server.main prints every stored message as the server sees it
# (an encrypted chat shows only ciphertext), so the encryption check can be shown in the server log.
LOG_MESSAGES = os.environ.get("LOG_MESSAGES") == "1"

REPLAY_CHUNK = 500  # rows read per step; between steps the event loop serves other phones


def err(code, msg, cid=None):
    frame = {"t": "err", "code": code, "msg": msg}
    if cid is not None:
        frame["cid"] = cid
    return frame


class _NullMetrics:
    def incr(self, name, n=1):
        pass


class _ConnState:
    """What the service remembers about one open connection."""

    __slots__ = ("conn", "user", "replaying", "held", "high_seq", "hist_cut", "closed")

    def __init__(self, conn, user, last_seq):
        self.conn = conn
        self.user = user
        self.replaying = True  # rule 5: live frames wait in `held` until the replay is finished
        self.held = []
        self.high_seq = last_seq  # highest seq already sent on this connection; a msg frame must go beyond it
        self.hist_cut = {}  # chat -> highest seq covered by a `history` frame sent on this connection
        self.closed = False


class ChatService:
    def __init__(self, store, *, sessions=None, metrics=None, pbkdf2_iterations=users.DEFAULT_ITERATIONS):
        self.store = store
        self.sessions = sessions or Sessions()
        self.metrics = metrics or _NullMetrics()
        self.iterations = pbkdf2_iterations
        self._states = {}  # id(conn) -> _ConnState
        self._online = {}  # username -> set of _ConnState (one user can have several devices)
        self._tasks = set()  # keeps background tasks alive until they finish
        self._dummy_hash = None

    # ---- accounts (called by the HTTP endpoints) -------------------------------------------------

    async def register(self, user, password):
        """POST /api/register. Returns {'ok': True} or an `err` frame."""
        try:
            name = users.validate_username(user)
            users.validate_password(password)
        except ValueError as exc:
            return err("bad_frame", str(exc))
        loop = asyncio.get_running_loop()
        pw_hash = await loop.run_in_executor(None, users.hash_password, password, self.iterations)
        created = await self.store.write(lambda db: users.insert_user(db, name, pw_hash, int(time.time() * 1000)))
        if not created:
            return err("bad_frame", "username is already taken")
        return {"ok": True}

    async def login(self, user, password):
        """POST /api/login. Returns {'token', 'user'} or an `err` frame."""
        failure = err("bad_frame", "wrong username or password")
        if not isinstance(user, str) or not isinstance(password, str) or len(password) > users.MAX_PASSWORD:
            return failure
        name = user.lower()
        stored = users.get_hash(self.store.reader, name)
        loop = asyncio.get_running_loop()
        if stored is None:
            # same work as a real check, so the response time does not reveal which usernames exist
            if self._dummy_hash is None:
                self._dummy_hash = users.dummy_hash(self.iterations)
            await loop.run_in_executor(None, users.verify_password, password, self._dummy_hash)
            return failure
        if not await loop.run_in_executor(None, users.verify_password, password, stored):
            return failure
        return {"token": self.sessions.create(name), "user": name}

    def user_for_token(self, token):
        """Username for a session token (hello, SSE url, POST header), or None."""
        return self.sessions.user_for(token)

    def logout(self, token):
        self.sessions.drop(token)

    # ---- the interface of contract section 7 -----------------------------------------------------------

    def on_connect(self, conn, user, last_seq=None):
        """A valid hello/stream arrived. Sends welcome, replays what the phone missed, sends synced."""
        if last_seq is None:
            last_seq = getattr(conn, "last_seq", 0)
        if isinstance(last_seq, bool) or not isinstance(last_seq, int) or last_seq < 0:
            last_seq = 0
        user = user.lower()
        state = _ConnState(conn, user, last_seq)
        self._states[id(conn)] = state
        self._online.setdefault(user, set()).add(state)  # registered first, so live pushes are held, not lost
        return self._spawn(self._connect(state), conn)

    def on_message(self, conn, frame):
        """One client frame. Always returns an awaitable that finishes when the frame is handled."""
        state = self._states.get(id(conn))
        user = state.user if state else getattr(conn, "user", None)
        t = frame.get("t") if isinstance(frame, dict) else None
        if t == "ping":
            conn.send({"t": "pong"})
            return _done()
        if t not in ("msg", "group.create", "group.add"):
            return _done()  # unknown frame types are ignored (contract section 3)
        cid = frame.get("cid") if isinstance(frame.get("cid"), str) and frame.get("cid") else None
        if not isinstance(user, str) or not user:
            conn.send(err("bad_token", "not logged in", cid))
            return _done()
        user = user.lower()
        handler = {"msg": self._on_msg, "group.create": self._on_group_create, "group.add": self._on_group_add}[t]
        fut = asyncio.get_running_loop().create_future()
        try:
            handler(conn, state, user, frame, cid, fut)
        except BadFrame as exc:
            conn.send(err("bad_frame", str(exc), cid))
            _finish(fut)
        except Exception:
            log.exception("on_message failed")
            conn.send(err("server", "internal error", cid))
            _finish(fut)
        return fut

    def on_disconnect(self, conn):
        """The socket closed or timed out. Forgets this connection only; others are not affected."""
        state = self._states.pop(id(conn), None)
        if state is None:
            return _done()
        state.closed = True
        state.held.clear()
        group = self._online.get(state.user)
        if group is not None:
            group.discard(state)
            if not group:
                del self._online[state.user]
        return _done()

    async def aclose(self):
        for task in list(self._tasks):
            task.cancel()
        await self.store.aclose()

    def online_users(self):
        return sorted(self._online)

    # ---- connect: welcome, history, replay, synced, then live -------------------------------------------

    async def _connect(self, state):
        db = self.store.reader
        conn = state.conn
        conn.send({"t": "welcome", "user": state.user, "chats": chats.chats_for(db, state.user)})

        # B9: groups this user joined while offline: send the whole history once
        for chat in chats.pending_history(db, state.user):
            self._send_history(state, chat, direct=True)

        # Rule 5: replay everything newer than the phone's cursor, in seq order, in chunks so other
        # phones are served between chunks. Live frames that arrive meanwhile wait in state.held.
        cursor = state.high_seq
        while not state.closed:
            batch = messages.replay_batch(db, state.user, cursor, REPLAY_CHUNK)
            for m in batch:
                if m.seq <= state.hist_cut.get(m.chat, 0):
                    continue  # already inside a `history` frame
                conn.send(m.to_frame())
            if batch:
                cursor = batch[-1].seq
                state.high_seq = cursor
            if len(batch) < REPLAY_CHUNK:
                break
            await asyncio.sleep(0)
        if state.closed:
            return

        # No `await` from the last read to here, so no live frame can slip in between.
        conn.send({"t": "synced", "seq": state.high_seq})
        state.replaying = False
        held, state.held = state.held, []
        for frame in held:
            self._deliver(state, frame)

    def _send_history(self, state, chat, direct=False):
        """B9: the whole history of `chat` as one `history` frame. It does not move the phone's cursor."""
        msgs = messages.history(self.store.reader, chat)
        state.hist_cut[chat] = max((m.seq for m in msgs), default=0)
        frame = {"t": "history", "chat": chat, "msgs": [m.to_frame() for m in msgs]}
        if direct:
            state.conn.send(frame)
        else:
            self._deliver(state, frame)
        self.store.submit(lambda db: chats.mark_history_sent(db, chat, state.user))

    # ---- delivering frames to connections ----------------------------------------------------------------

    def _deliver(self, state, frame):
        """Send a live frame to one connection, keeping rules 5 and 6."""
        if state.closed:
            return
        if state.replaying:
            state.held.append(frame)
            return
        if frame["t"] == "msg":
            seq = frame["seq"]
            if seq <= state.high_seq or seq <= state.hist_cut.get(frame["chat"], 0):
                return  # the replay or a history frame already delivered it
            state.high_seq = seq
        state.conn.send(frame)

    def _push_to_users(self, usernames, frame, skip=None):
        for username in usernames:
            for state in list(self._online.get(username, ())):
                if state is not skip:
                    self._deliver(state, frame)

    # ---- msg --------------------------------------------------------------------------------------------

    def _on_msg(self, conn, origin, user, frame, cid, fut):
        cid, chat, body, enc, ts = messages.parse_msg(frame)
        db = self.store.reader
        dm_pair = None
        if chat.startswith("dm:"):
            dm_pair = chats.parse_dm(chat)
            if dm_pair is None:
                raise BadFrame("malformed direct chat id")
            if user not in dm_pair:
                conn.send(err("not_member", "you are not part of this chat", cid))
                return _finish(fut)
            other = dm_pair[1] if dm_pair[0] == user else dm_pair[0]
            if not users.exists(db, other):
                raise BadFrame("unknown user")
            chat = chats.dm_id(*dm_pair)
        elif chats.is_group(chat):
            if not chats.is_member(db, chat, user):
                conn.send(err("not_member", "you are not a member of this group", cid))
                return _finish(fut)
        else:
            raise BadFrame("unknown chat")

        def work(w):  # writer thread
            if dm_pair:
                chats.ensure_dm(w, *dm_pair)
            seq, duplicate = messages.save(w, user, cid, chat, body, enc, ts)
            return seq, duplicate, chats.members_of(w, chat)

        def done(result, error):  # event loop, after COMMIT, in seq order
            try:
                if error is not None:
                    log.error("save failed: %r", error)
                    conn.send(err("server", "could not save the message", cid))
                    return
                seq, duplicate, members = result
                conn.send({"t": "ack", "cid": cid, "seq": seq})  # rule 3: only after the commit
                self.metrics.incr("acks_sent")
                if duplicate:
                    self.metrics.incr("duplicates_dropped")
                    return  # rule 7: not stored again, not pushed again
                if LOG_MESSAGES:
                    print(f"[server log] seq={seq} {user} -> {chat} enc={enc} body={body}", flush=True)
                live = {"t": "msg", "seq": seq, "cid": cid, "chat": chat, "from": user, "body": body, "enc": enc, "ts": ts}
                self._push_to_users(members, live, skip=origin)
            finally:
                _finish(fut)

        self.store.submit(work, done)

    # ---- groups -----------------------------------------------------------------------------------------

    def _on_group_create(self, conn, origin, user, frame, cid, fut):
        cid, name, members = chats.parse_group_create(frame)
        members = [m for m in members if m != user]
        if not members:
            raise BadFrame("pick at least one other member")
        unknown = users.missing(self.store.reader, members)
        if unknown:
            raise BadFrame("unknown user: " + ", ".join(unknown))

        def work(w):
            chat, created = chats.create_group(w, user, cid, name, members)
            return chat, created, chats.members_of(w, chat), w.execute("SELECT name FROM chats WHERE chat = ?", (chat,)).fetchone()[0]

        def done(result, error):
            try:
                if error is not None:
                    log.error("group.create failed: %r", error)
                    conn.send(err("server", "could not create the group", cid))
                    return
                chat, created, everyone, saved_name = result
                conn.send({"t": "ack", "cid": cid, "seq": 0})
                self.metrics.incr("acks_sent")
                group = {"t": "group", "chat": chat, "name": saved_name, "members": everyone}
                if created:
                    self._push_to_users(everyone, group)
                else:  # a retry of a request that already succeeded: answer only the asker
                    conn.send(group)
            finally:
                _finish(fut)

        self.store.submit(work, done)

    def _on_group_add(self, conn, origin, user, frame, cid, fut):
        cid, chat, members = chats.parse_group_add(frame)
        db = self.store.reader
        if not chats.is_member(db, chat, user):
            conn.send(err("not_member", "you are not a member of this group", cid))
            return _finish(fut)
        unknown = users.missing(db, members)
        if unknown:
            raise BadFrame("unknown user: " + ", ".join(unknown))

        def work(w):
            added = chats.add_members(w, chat, members)
            return added, chats.members_of(w, chat), w.execute("SELECT name FROM chats WHERE chat = ?", (chat,)).fetchone()[0]

        def done(result, error):
            try:
                if error is not None:
                    log.error("group.add failed: %r", error)
                    conn.send(err("server", "could not add members", cid))
                    return
                added, everyone, name = result
                conn.send({"t": "ack", "cid": cid, "seq": 0})
                self.metrics.incr("acks_sent")
                if not added:
                    return  # everyone was already a member: nothing changed
                self._push_to_users(everyone, {"t": "group", "chat": chat, "name": name, "members": everyone})
                for new_user in added:  # B9: the whole history, once, for the ones who just joined
                    for state in list(self._online.get(new_user, ())):
                        self._send_history(state, chat)
            finally:
                _finish(fut)

        self.store.submit(work, done)

    # ---- helpers ---------------------------------------------------------------------------------------

    def _spawn(self, coro, conn):
        async def guarded():
            try:
                await coro
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("connect failed")
                conn.send(err("server", "internal error"))

        task = asyncio.get_running_loop().create_task(guarded())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task


def _done():
    fut = asyncio.get_running_loop().create_future()
    fut.set_result(None)
    return fut


def _finish(fut):
    if not fut.done():
        fut.set_result(None)
