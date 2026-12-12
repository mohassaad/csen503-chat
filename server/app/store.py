"""Owner: Assaad. SQLite (WAL) plus the single DB-writer thread with batched commits (A1, B5).

Everything that numbers or saves goes through ONE ordered path (contract section 4, rules 1 to 3):

    event loop                          writer thread
    ----------                          -------------
    store.submit(fn, callback)  --->    queue  --->  BEGIN
                                                     fn(db) for each queued op   (seq is assigned here, by INSERT)
                                                     COMMIT
    callback(result, error)     <---    call_soon_threadsafe, in the same order as the commit

So `seq` order == commit order == callback order. A callback runs only AFTER its data is committed
("save first"), and callbacks run in `seq` order, which keeps pushes to a connection in `seq` order.

Batching: the writer takes the first queued op, then drains whatever else is already waiting (up to
`batch_size`, default 100) and commits once. Under light load every op is committed alone (lowest
latency); under heavy load the queue fills and ops are committed about 100 at a time.

Reads run on the event loop thread through a second, read-only connection. In WAL mode readers never
block the writer and always see the last committed data.

Tables (the `chat` column links messages and members to chats):
    users(username, pw, created)
    chats(chat, kind, name, creator, cid)          kind is 'dm' or 'group'; UNIQUE(creator, cid) for group.create retries
    members(chat, user, history_sent)              history_sent=0 until a new member was sent the whole history (B9)
    messages(seq PRIMARY KEY, cid, sender, chat, body, enc, ts, UNIQUE(sender, cid))
"""

import asyncio
import logging
import queue
import sqlite3
import threading

log = logging.getLogger("store")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    username TEXT PRIMARY KEY,
    pw       TEXT NOT NULL,
    created  INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS chats (
    chat    TEXT PRIMARY KEY,
    kind    TEXT NOT NULL,
    name    TEXT,
    creator TEXT,
    cid     TEXT,
    UNIQUE (creator, cid)
);
CREATE TABLE IF NOT EXISTS members (
    chat         TEXT NOT NULL,
    user         TEXT NOT NULL,
    history_sent INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (chat, user)
);
CREATE INDEX IF NOT EXISTS members_by_user ON members (user, chat);
CREATE TABLE IF NOT EXISTS messages (
    seq    INTEGER PRIMARY KEY,
    cid    TEXT NOT NULL,
    sender TEXT NOT NULL,
    chat   TEXT NOT NULL,
    body   TEXT NOT NULL,
    enc    INTEGER NOT NULL,
    ts     INTEGER NOT NULL,
    UNIQUE (sender, cid)
);
CREATE INDEX IF NOT EXISTS messages_by_chat ON messages (chat, seq);
"""

_STOP = object()


class StoreClosed(RuntimeError):
    """submit() was called after close()."""


class Store:
    def __init__(self, path, *, batch_size=100):
        self.path = str(path)
        self.batch_size = batch_size
        self._q = queue.Queue()
        self._thread = None
        self._loop = None
        self._reader = None
        self._closed = False

    # ---- lifecycle ---------------------------------------------------------------------------

    def start(self, loop=None):
        """Open the database, create the tables and start the writer thread. Call from the event loop."""
        self._loop = loop or asyncio.get_running_loop()
        ready = threading.Event()
        failure = []
        self._thread = threading.Thread(target=self._run, args=(ready, failure), name="db-writer", daemon=True)
        self._thread.start()
        ready.wait()
        if failure:
            raise failure[0]
        self._reader = sqlite3.connect(self.path, isolation_level=None, check_same_thread=False)
        self._reader.row_factory = sqlite3.Row
        self._reader.execute("PRAGMA query_only=ON")
        return self

    def close(self):
        """Finish every queued write, then stop the writer thread and close the database."""
        if self._closed:
            return
        self._closed = True
        self._q.put(_STOP)
        if self._thread:
            self._thread.join()
        if self._reader:
            self._reader.close()

    async def aclose(self):
        await self.flush()
        await asyncio.get_running_loop().run_in_executor(None, self.close)

    # ---- writing -----------------------------------------------------------------------------

    def submit(self, fn, callback=None):
        """Queue `fn(db)` to run in the writer thread inside the next batch transaction.

        `callback(result, error)` is called on the event loop after the batch is committed, in queue
        order. `error` is the exception raised by `fn` (its changes are rolled back), or None.
        """
        if self._closed:
            raise StoreClosed("store is closed")
        self._q.put((fn, callback))

    async def write(self, fn):
        """Awaitable form of submit(): returns fn's result, or raises fn's exception."""
        fut = self._loop.create_future()

        def done(result, error):
            if fut.done():
                return
            if error is not None:
                fut.set_exception(error)
            else:
                fut.set_result(result)

        self.submit(fn, done)
        return await fut

    async def flush(self):
        """Wait until everything submitted so far is committed and its callbacks have run."""
        await self.write(lambda db: None)

    # ---- reading (event loop thread only) -----------------------------------------------------

    @property
    def reader(self):
        """Read-only connection for the event loop thread."""
        return self._reader

    # ---- the writer thread ---------------------------------------------------------------------

    def _run(self, ready, failure):
        try:
            db = sqlite3.connect(self.path, isolation_level=None)
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=NORMAL")
            db.executescript(SCHEMA)
        except Exception as exc:  # e.g. path not writable
            failure.append(exc)
            ready.set()
            return
        ready.set()

        stopping = False
        while not stopping:
            item = self._q.get()
            if item is _STOP:
                break
            batch = [item]
            while len(batch) < self.batch_size:
                try:
                    nxt = self._q.get_nowait()
                except queue.Empty:
                    break
                if nxt is _STOP:
                    stopping = True
                    break
                batch.append(nxt)
            results = self._execute(db, batch)
            try:
                self._loop.call_soon_threadsafe(self._deliver, results)
            except RuntimeError:  # event loop already closed during shutdown
                pass
        db.close()

    @staticmethod
    def _execute(db, batch):
        """Run one batch as a single transaction; each op is isolated by a savepoint."""
        results = []
        db.execute("BEGIN")
        for fn, callback in batch:
            try:
                db.execute("SAVEPOINT op")
                result = fn(db)
                db.execute("RELEASE op")
                results.append((callback, result, None))
            except Exception as exc:
                db.execute("ROLLBACK TO op")
                db.execute("RELEASE op")
                results.append((callback, None, exc))
        try:
            db.execute("COMMIT")
        except Exception as exc:  # the whole batch is lost: tell every caller
            log.exception("commit failed")
            try:
                db.execute("ROLLBACK")
            except Exception:
                pass
            results = [(cb, None, exc) for cb, _, _ in results]
        return results

    @staticmethod
    def _deliver(results):
        for callback, result, error in results:
            if callback is None:
                if error is not None:
                    log.error("write failed: %r", error)
                continue
            try:
                callback(result, error)
            except Exception:
                log.exception("write callback failed")
