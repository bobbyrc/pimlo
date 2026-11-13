"""Wire framing for the libretro worker: round trips, malformed input and deadlines."""
import socket
import struct
import time

import pytest

from pimlo.libretro import wire
from pimlo.libretro.wire import ProtocolError


def _payload(header: bytes, body: bytes = b"") -> bytes:
    return struct.pack(">I", len(header)) + header + body


def test_round_trip_nested_value():
    value = {"a": b"\x00\xff\x10", "n": 3, "f": 1.5, "none": None, "t": True, "f2": False,
             "s": "héllo", "l": [1, [2, b"x"]], "d": {"k": -7, "blob": bytearray(b"ab")}}
    back = wire.decode(wire.encode(value))
    assert back == {"a": b"\x00\xff\x10", "n": 3, "f": 1.5, "none": None, "t": True,
                    "f2": False, "s": "héllo", "l": [1, [2, b"x"]],
                    "d": {"k": -7, "blob": b"ab"}}


def test_tuples_come_back_as_lists():
    assert wire.decode(wire.encode((1, (2, 3)))) == [1, [2, 3]]


def test_unsupported_type_is_type_error():
    with pytest.raises(TypeError):
        wire.encode({"x": object()})
    with pytest.raises(TypeError):
        wire.encode({1: "non-string key"})


def test_truncated_header():
    with pytest.raises(ProtocolError):
        wire.decode(struct.pack(">I", 16) + b"abc")


def test_bad_json_header():
    with pytest.raises(ProtocolError):
        wire.decode(_payload(b"{not json"))


def test_blob_index_out_of_range():
    with pytest.raises(ProtocolError):
        wire.decode(_payload(b'{"v":{"$b":5},"b":[1]}', b"x"))


def test_length_mismatch():
    with pytest.raises(ProtocolError):
        wire.decode(_payload(b'{"v":null,"b":[3]}'))


def test_oversized_message_rejected_before_body():
    a, b = socket.socketpair()
    try:
        b.sendall(struct.pack(">Q", wire.MAX_MESSAGE + 1))
        with pytest.raises(ProtocolError):
            wire.recv(a, time.monotonic() + 2)
    finally:
        a.close()
        b.close()


def test_eof_raises_connection_error():
    a, b = socket.socketpair()
    b.close()
    try:
        with pytest.raises(ConnectionError):
            wire.recv(a, None)
    finally:
        a.close()


def test_recv_with_past_deadline_times_out():
    a, b = socket.socketpair()
    try:
        with pytest.raises(TimeoutError):
            wire.recv(a, time.monotonic() - 1)
    finally:
        a.close()
        b.close()


def test_send_deadline_bounds_a_stalled_reader():
    a, b = socket.socketpair()  # b never reads
    try:
        t0 = time.monotonic()
        with pytest.raises(TimeoutError):
            wire.send(a, {"blob": b"\0" * (8 << 20)}, time.monotonic() + 0.3)
        assert time.monotonic() - t0 < 0.8
    finally:
        a.close()
        b.close()


def test_send_and_recv_over_socketpair():
    a, b = socket.socketpair()
    try:
        wire.send(a, {"op": "status", "args": {"x": b"\x01"}}, time.monotonic() + 2)
        assert wire.recv(b, time.monotonic() + 2) == {"op": "status", "args": {"x": b"\x01"}}
    finally:
        a.close()
        b.close()
