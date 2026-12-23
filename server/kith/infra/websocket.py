"""A websocket client, enough for one JSON session over TLS, in the standard library.

One thread owns a `Socket`: it sends, and it asks for what has arrived with a short wait. Nothing
here locks, and nothing here reads a half frame as a whole one — `Frames` keeps what it was given
until a frame is complete, so a wait that runs out in the middle of one loses nothing.
"""

from __future__ import annotations

import base64
import json
import os
import socket
import ssl
import struct
from urllib.parse import urlsplit

TEXT, BINARY, CLOSE, PING, PONG = 1, 2, 8, 9, 10


class Refused(Exception):
    """The far end answered the upgrade with something other than 101."""

    def __init__(self, status: int, body: str):
        super().__init__(f"{status}: {body[:300]}")
        self.status = status
        self.body = body


class Closed(Exception):
    """It is over: the far end closed it, or the connection went."""

    def __init__(self, code: int = 0, reason: str = ""):
        super().__init__(f"{code} {reason}".strip())
        self.code = code
        self.reason = reason


class Frames:
    """Bytes in, whole messages out."""

    def __init__(self) -> None:
        self._buf = bytearray()
        self._parts: list[bytes] = []
        self._kind = 0

    def feed(self, data: bytes) -> list[tuple[int, bytes]]:
        self._buf += data
        out: list[tuple[int, bytes]] = []
        while True:
            frame = self._one()
            if frame is None:
                return out
            final, opcode, payload = frame
            if opcode >= 8:  # control frames are never split, and may sit between the parts of a message
                out.append((opcode, payload))
                continue
            if opcode:
                self._kind, self._parts = opcode, []
            self._parts.append(payload)
            if final:
                out.append((self._kind, b"".join(self._parts)))
                self._parts = []

    def _one(self) -> tuple[bool, int, bytes] | None:
        buf = self._buf
        if len(buf) < 2:
            return None
        n, at = buf[1] & 0x7F, 2
        if n == 126:
            if len(buf) < 4:
                return None
            (n,), at = struct.unpack(">H", buf[2:4]), 4
        elif n == 127:
            if len(buf) < 10:
                return None
            (n,), at = struct.unpack(">Q", buf[2:10]), 10
        masked = bool(buf[1] & 0x80)
        if masked:
            at += 4
        if len(buf) < at + n:
            return None
        payload = bytes(buf[at : at + n])
        if masked:
            payload = _mask(payload, bytes(buf[at - 4 : at]))
        final, opcode = bool(buf[0] & 0x80), buf[0] & 0x0F
        del buf[: at + n]
        return final, opcode, payload


def frame(opcode: int, payload: bytes, mask: bytes | None = None) -> bytes:
    """One whole frame as a client sends it: masked, as the protocol asks of clients."""
    mask = os.urandom(4) if mask is None else mask
    n = len(payload)
    head = bytes([0x80 | opcode])
    if n < 126:
        head += bytes([0x80 | n])
    elif n < 65536:
        head += bytes([0x80 | 126]) + struct.pack(">H", n)
    else:
        head += bytes([0x80 | 127]) + struct.pack(">Q", n)
    return head + mask + _mask(payload, mask)


def _mask(payload: bytes, mask: bytes) -> bytes:
    n = len(payload)
    if not n:
        return b""
    key = (mask * (n // 4 + 1))[:n]
    return (int.from_bytes(payload, "big") ^ int.from_bytes(key, "big")).to_bytes(n, "big")


class Socket:
    def __init__(self, url: str, headers: dict[str, str], timeout: float = 20):
        parts = urlsplit(url)
        host = parts.hostname or ""
        raw = socket.create_connection((host, parts.port or 443), timeout=timeout)
        self._sock = _context().wrap_socket(raw, server_hostname=host)
        self._frames = Frames()
        self._waiting: list[tuple[int, bytes]] = []
        key = base64.b64encode(os.urandom(16)).decode()
        path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        lines = [
            f"GET {path} HTTP/1.1",
            f"Host: {host}",
            "Upgrade: websocket",
            "Connection: Upgrade",
            f"Sec-WebSocket-Key: {key}",
            "Sec-WebSocket-Version: 13",
            *[f"{name}: {value}" for name, value in headers.items()],
            "",
            "",
        ]
        try:
            self._sock.sendall("\r\n".join(lines).encode())
            answer = b""
            while b"\r\n\r\n" not in answer:
                more = self._sock.recv(4096)
                if not more:
                    raise Closed(0, "closed during the handshake")
                answer += more
            head, _, rest = answer.partition(b"\r\n\r\n")
            status = int(head.split(b" ", 2)[1])
            if status != 101:
                self._sock.settimeout(2)
                try:
                    rest += self._sock.recv(4096)
                except OSError:
                    pass
                raise Refused(status, rest.decode("utf-8", "replace"))
        except BaseException:
            self._sock.close()
            raise
        self._waiting = self._frames.feed(rest)

    def send(self, event: dict) -> None:
        try:
            self._sock.settimeout(20)
            self._sock.sendall(frame(TEXT, json.dumps(event, separators=(",", ":")).encode()))
        except OSError as exc:
            raise Closed(0, str(exc)) from exc

    def recv(self, wait: float) -> dict | None:
        """The next event, or None when `wait` seconds pass without one. Raises `Closed`."""
        while True:
            while self._waiting:
                opcode, payload = self._waiting.pop(0)
                if opcode == TEXT:
                    return json.loads(payload)
                if opcode == CLOSE:
                    code = struct.unpack(">H", payload[:2])[0] if len(payload) >= 2 else 0
                    raise Closed(code, payload[2:].decode("utf-8", "replace"))
                if opcode == PING:
                    try:
                        self._sock.sendall(frame(PONG, payload))
                    except OSError as exc:
                        raise Closed(0, str(exc)) from exc
            try:
                self._sock.settimeout(max(wait, 0.001))
                data = self._sock.recv(65536)
            except (TimeoutError, ssl.SSLWantReadError):
                return None
            except OSError as exc:
                raise Closed(0, str(exc)) from exc
            if not data:
                raise Closed(0, "the connection ended")
            self._waiting = self._frames.feed(data)

    def close(self) -> None:
        try:
            self._sock.settimeout(2)
            self._sock.sendall(frame(CLOSE, struct.pack(">H", 1000)))
        except OSError:
            pass
        try:
            self._sock.close()
        except OSError:
            pass


def _context() -> ssl.SSLContext:
    # The same authorities `requests` trusts: a python.org build of Python has none of its own.
    import certifi

    return ssl.create_default_context(cafile=certifi.where())
