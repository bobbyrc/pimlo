"""Message framing for the parent and worker. JSON plus raw byte blobs, never pickle.

The worker runs native core code, so the parent must not unpickle anything it sends back.
encode() returns the payload; send() puts the 8-byte length in front of it on the wire.
"""
import json
import socket
import struct
import time

MAX_MESSAGE = 256 << 20


class ProtocolError(Exception):
    """A message that does not match the wire format."""


def encode(obj) -> bytes:
    blobs: list[bytes] = []

    def walk(v):
        if v is None or isinstance(v, (bool, int, float, str)):
            return v
        if isinstance(v, (bytes, bytearray)):
            blobs.append(bytes(v))
            return {"$b": len(blobs) - 1}
        if isinstance(v, (list, tuple)):
            return [walk(x) for x in v]
        if isinstance(v, dict):
            out = {}
            for k, x in v.items():
                if not isinstance(k, str) or k == "$b":
                    raise TypeError(f"dict key {k!r} is not allowed on the wire")
                out[k] = walk(x)
            return out
        raise TypeError(f"{type(v).__name__} cannot be sent on the wire")

    walked = walk(obj)
    header = json.dumps({"v": walked, "b": [len(b) for b in blobs]},
                        separators=(",", ":")).encode()
    return struct.pack(">I", len(header)) + header + b"".join(blobs)


def decode(data: bytes):
    if len(data) < 4:
        raise ProtocolError("payload shorter than its header length")
    (hlen,) = struct.unpack(">I", data[:4])
    if 4 + hlen > len(data):
        raise ProtocolError("truncated header")
    try:
        header = json.loads(data[4:4 + hlen])
    except (ValueError, RecursionError) as e:
        raise ProtocolError(f"header is not JSON: {e}") from None
    if not isinstance(header, dict) or "v" not in header or not isinstance(header.get("b"), list):
        raise ProtocolError("header lacks v or b")
    sizes = header["b"]
    if not all(isinstance(n, int) and not isinstance(n, bool) and n >= 0 for n in sizes):
        raise ProtocolError("blob sizes must be non-negative ints")
    body = data[4 + hlen:]
    if sum(sizes) != len(body):
        raise ProtocolError("blob sizes do not match the payload length")
    blobs, pos = [], 0
    for n in sizes:
        blobs.append(body[pos:pos + n])
        pos += n

    def walk(v):
        if isinstance(v, list):
            return [walk(x) for x in v]
        if isinstance(v, dict):
            if "$b" in v:
                i = v["$b"]
                if len(v) != 1 or not isinstance(i, int) or isinstance(i, bool) \
                        or not 0 <= i < len(blobs):
                    raise ProtocolError("bad blob reference")
                return blobs[i]
            return {k: walk(x) for k, x in v.items()}
        return v

    try:
        return walk(header["v"])
    except RecursionError:
        raise ProtocolError("message nested too deeply") from None


def _arm(sock: socket.socket, deadline: float | None) -> None:
    if deadline is None:
        sock.settimeout(None)
        return
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("deadline passed")
    sock.settimeout(remaining)


def send(sock: socket.socket, obj, deadline: float | None) -> None:
    payload = encode(obj)
    view = memoryview(struct.pack(">Q", len(payload)) + payload)
    sent = 0
    while sent < len(view):
        _arm(sock, deadline)
        try:
            sent += sock.send(view[sent:])
        except socket.timeout:
            raise TimeoutError("send timed out") from None


def _recv_exact(sock: socket.socket, n: int, deadline: float | None) -> bytes:
    buf = bytearray(n)
    view = memoryview(buf)
    got = 0
    while got < n:
        _arm(sock, deadline)
        try:
            k = sock.recv_into(view[got:])
        except socket.timeout:
            raise TimeoutError("recv timed out") from None
        if k == 0:
            raise ConnectionError("worker closed the connection")
        got += k
    return bytes(buf)


def recv(sock: socket.socket, deadline: float | None):
    (n,) = struct.unpack(">Q", _recv_exact(sock, 8, deadline))
    if n > MAX_MESSAGE:
        raise ProtocolError(f"message of {n} bytes exceeds {MAX_MESSAGE}")
    return decode(_recv_exact(sock, n, deadline))
