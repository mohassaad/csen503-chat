"""One chat connection: queued, non-blocking send and idle timeout (A6). Owner: Mostafa."""
import asyncio
from collections import deque

from server.transport import metrics

TIMEOUT = 75          # seconds without a frame (contract section 9)
MAX_QUEUE = 100_000   # a client this far behind is dropped; it resyncs with lastSeq


class Conn:
    def __init__(self, writer, protocol, encode, on_disconnect, timeout=TIMEOUT):
        """encode(frame_dict) -> bytes is the WebSocket or SSE framing."""
        self.user = None
        self.protocol = protocol
        self.closed = False
        self._writer, self._encode = writer, encode
        self._on_disconnect, self._timeout = on_disconnect, timeout
        self._queue = deque()
        self._wake = asyncio.Event()
        self._loop = asyncio.get_running_loop()
        self.last_seen = self._loop.time()
        metrics.active[protocol] += 1
        self._task = self._loop.create_task(self._write_loop())
        self._timer = self._loop.call_later(timeout, self._check_idle)

    def touch(self, frame=None):
        """Call for every frame received from this client."""
        self.last_seen = self._loop.time()
        if frame and frame.get("t") == "msg":
            metrics.inc("msgs_in")

    def send(self, frame):
        """Queue a frame. Never blocks. Call only from the event loop thread."""
        if self.closed:
            return
        if len(self._queue) >= MAX_QUEUE:
            self.close(clean=False)
            return
        self._queue.append(frame)
        self._wake.set()

    async def _write_loop(self):
        try:
            while True:
                await self._wake.wait()
                self._wake.clear()
                while self._queue:
                    chunks, size = [], 0
                    # Batch waiting frames into one write: fewer syscalls, less power.
                    while self._queue and size < 65536:
                        frame = self._queue.popleft()
                        data = self._encode(frame)
                        chunks.append(data)
                        size += len(data)
                        if frame.get("t") == "msg":
                            metrics.inc("msgs_out")
                        elif frame.get("t") == "ack":
                            metrics.inc("acks_sent")
                    self._writer.write(b"".join(chunks))
                    await self._writer.drain()
        except Exception:  # only this connection fails
            self.close(clean=False)

    def _check_idle(self):
        left = self.last_seen + self._timeout - self._loop.time()
        if left <= 0:
            self.close(clean=False)
        else:
            self._timer = self._loop.call_later(left, self._check_idle)

    def close(self, clean=True):
        """Safe to call more than once. Frames still queued are dropped."""
        if self.closed:
            return
        self.closed = True
        self._timer.cancel()
        self._queue.clear()
        self._task.cancel()
        metrics.active[self.protocol] -= 1
        metrics.inc("sockets_closed_clean" if clean else "sockets_closed_error")
        if clean:
            self._writer.close()
        else:
            self._writer.transport.abort()
        try:
            self._on_disconnect(self)
        except Exception as e:
            print("on_disconnect failed:", e)
