"""WebSocket (RFC 6455) by hand (decisions A2, A5): handshake, framing, masking, ping/pong, close,
payloads over 65,535 bytes and fragmented messages. Text frames carry one JSON object.

Owner: Ahmed. Spec: docs/contract.md. Standard library only.
"""
import asyncio
import base64
import hashlib
import os
import struct

GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
OP_CONT, OP_TEXT, OP_BINARY, OP_CLOSE, OP_PING, OP_PONG = 0x0, 0x1, 0x2, 0x8, 0x9, 0xA
MAX_MESSAGE_BYTES = 4 * 1024 * 1024


class WsError(Exception):
    """Protocol violation; the connection must be closed (code 1002 or 1009)."""
    def __init__(self, message, code=1002):
        super().__init__(message)
        self.code = code


def accept_key(client_key: str) -> str:
    return base64.b64encode(hashlib.sha1(client_key.encode() + GUID).digest()).decode()


def handshake_response(client_key: str) -> bytes:
    return ("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Accept: {accept_key(client_key)}\r\n\r\n").encode()


def is_upgrade(headers) -> bool:
    return ("websocket" in headers.get("upgrade", "").lower()
            and "upgrade" in headers.get("connection", "").lower()
            and "sec-websocket-key" in headers)


def encode_frame(payload: bytes, opcode=OP_TEXT, mask=False, fin=True) -> bytes:
    """Build one frame. Servers send unmasked frames; mask=True is for tests and clients."""
    n = len(payload)
    b0 = (0x80 if fin else 0) | opcode
    mbit = 0x80 if mask else 0
    if n < 126:
        head = struct.pack(">BB", b0, mbit | n)
    elif n < 65536:
        head = struct.pack(">BBH", b0, mbit | 126, n)
    else:
        head = struct.pack(">BBQ", b0, mbit | 127, n)
    if not mask:
        return head + payload
    key = os.urandom(4)
    return head + key + unmask(payload, key)


def unmask(data: bytes, key: bytes) -> bytes:
    if not data:
        return data
    # XOR with the repeating 4-byte key using big integers (much faster than a Python loop)
    n = len(data)
    full = (key * (n // 4 + 1))[:n]
    return (int.from_bytes(data, "big") ^ int.from_bytes(full, "big")).to_bytes(n, "big")


def close_frame(code=1000, reason=b"") -> bytes:
    return encode_frame(struct.pack(">H", code) + reason, OP_CLOSE)


async def _read_frame(reader):
    b0, b1 = await reader.readexactly(2)
    fin, rsv, opcode = bool(b0 & 0x80), b0 & 0x70, b0 & 0x0F
    if rsv:
        raise WsError("reserved bits set")
    if not b1 & 0x80:
        raise WsError("client frames must be masked")
    n = b1 & 0x7F
    if n == 126:
        n = struct.unpack(">H", await reader.readexactly(2))[0]
    elif n == 127:
        n = struct.unpack(">Q", await reader.readexactly(8))[0]
    if n > MAX_MESSAGE_BYTES:
        raise WsError("frame too large", 1009)
    if opcode >= 0x8 and (n > 125 or not fin):
        raise WsError("bad control frame")
    key = await reader.readexactly(4)
    data = unmask(await reader.readexactly(n), key) if n else b""
    return fin, opcode, data


async def read_message(reader, send_raw):
    """Return the next complete text message (str), or None when the peer closed.

    Answers ping with pong itself via send_raw(bytes). Reassembles fragments. Raises WsError on a
    protocol violation and asyncio.IncompleteReadError if the socket dies mid-frame.
    """
    parts, total = [], 0
    while True:
        fin, opcode, data = await _read_frame(reader)
        if opcode == OP_PING:
            send_raw(encode_frame(data, OP_PONG)); continue
        if opcode == OP_PONG:
            continue
        if opcode == OP_CLOSE:
            send_raw(close_frame(1000)); return None
        if opcode in (OP_TEXT, OP_BINARY):
            if parts:
                raise WsError("new message inside a fragmented one")
            parts = [(opcode, data)]
        elif opcode == OP_CONT:
            if not parts:
                raise WsError("continuation without start")
            parts.append((OP_CONT, data))
        else:
            raise WsError("unknown opcode")
        total += len(data)
        if total > MAX_MESSAGE_BYTES:
            raise WsError("message too large", 1009)
        if fin:
            first = parts[0][0]
            raw = b"".join(p[1] for p in parts)
            parts, total = [], 0
            try:
                return raw.decode("utf-8") if first == OP_TEXT else raw.decode("utf-8", "replace")
            except UnicodeDecodeError:
                raise WsError("invalid utf-8", 1007)
