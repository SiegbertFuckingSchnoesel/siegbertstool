"""ISO 15765-2 (ISO-TP) codec: framing, flow control, reassembly.

Pure functions + a small receive assembler. Used by the ELM327 manual mode,
the J2534 front-end and the simulator.
"""

from __future__ import annotations

from typing import Iterator, List, Optional, Tuple

MAX_CLASSIC = 4095  # 12-bit length field
CF_DATA = 7
FF_DATA = 6


# ---------------------------------------------------------------- encode


def encode_sf(payload: bytes) -> bytes:
    """Single frame for payloads 1..7 bytes."""
    assert 1 <= len(payload) <= 7, f"SF: 1..7 Bytes, nicht {len(payload)}"
    return bytes([0x00 | len(payload)]) + payload


def encode_ff(payload: bytes) -> bytes:
    """First frame (start of multi-frame message)."""
    assert 8 <= len(payload) <= MAX_CLASSIC, f"FF: 8..4095 Bytes, nicht {len(payload)}"
    length = len(payload)
    return bytes([0x10 | ((length >> 8) & 0x0F), length & 0xFF]) + payload[:FF_DATA]


def encode_cf(payload: bytes, block_size: int = 0) -> Iterator[bytes]:
    """Consecutive frames for the remainder of a multi-frame message.

    ``block_size`` mirrors the ECU's FC block size (0 = unlimited); the
    generator yields blocks and lets the caller re-negotiate FC.
    """
    rest = payload[FF_DATA:]
    seq = 1
    sent_in_block = 0
    for part in _chunks(rest, CF_DATA):
        yield bytes([0x20 | (seq & 0x0F)]) + part
        seq = (seq + 1) & 0x0F
        sent_in_block += 1
        if block_size and sent_in_block >= block_size:
            sent_in_block = 0
            yield "WAIT_FC"  # sentinel: caller must read a new FC frame


def encode_fc(bs: int = 0, stmin: int = 0, status: int = 0) -> bytes:
    """Flow control frame (FS/BS/STmin)."""
    assert 0 <= status <= 2 and 0 <= bs <= 15 and 0 <= stmin <= 0xFF
    return bytes([0x30 | status, bs & 0xFF, stmin & 0xFF])


def decode_fc(data: bytes) -> Tuple[int, int]:
    """Parse FC frame -> (block_size, stmin)."""
    return data[1] & 0xFF, data[2] & 0xFF


def stmin_seconds(stmin: int) -> float:
    """STmin byte -> seconds (0x00-0x7F ms, 0xF1-0xF9 = 100-900 µs)."""
    if 0x00 <= stmin <= 0x7F:
        return stmin / 1000.0
    if 0xF1 <= stmin <= 0xF9:
        return (stmin - 0xF0) / 10000.0
    return 0.0


def frame_type(data: bytes) -> int:
    """0=SF 1=FF 2=CF 3=FC."""
    return (data[0] >> 4) & 0x3


def sf_length(data: bytes) -> int:
    return data[0] & 0x0F


def ff_length(data: bytes) -> int:
    return ((data[0] & 0x0F) << 8) | data[1]


def expected_cf_count(total: int) -> int:
    """Number of CFs needed for a multi-frame message of *total* bytes."""
    if total <= FF_DATA:
        return 0
    rest = total - FF_DATA
    return (rest + CF_DATA - 1) // CF_DATA


# ---------------------------------------------------------------- assemble


class RxAssembler:
    """Reassembles one incoming ISO-TP message stream for one CAN ID."""

    def __init__(self, can_id: int) -> None:
        self.can_id = can_id
        self.reset()

    def reset(self) -> None:
        self.buf = bytearray()
        self.total = 0
        self.seq = 0
        self.needs_flow_control = False

    def feed(self, data: bytes) -> Optional[bytes]:
        """Feed one raw CAN payload; return full message when complete."""
        if not data:
            return None
        t = frame_type(data)
        if t == 0:  # SF
            n = sf_length(data)
            msg = bytes(data[1:1 + n])
            self.reset()
            return msg if msg else None
        if t == 1:  # FF
            self.total = ff_length(data)
            self.buf = bytearray(data[2:8])
            self.seq = 0
            self.needs_flow_control = True
            if len(self.buf) >= self.total:
                out = bytes(self.buf[:self.total])
                self.reset()
                return out
            return None
        if t == 2:  # CF
            if not self.total:
                raise ValueError("CF ohne First Frame")
            self.seq = (self.seq + 1) & 0x0F
            got = data[0] & 0x0F
            if got != self.seq:
                raise ValueError(f"Sequenzfehler CF: erwartet {self.seq:#x}, bekam {got:#x}")
            self.buf += data[1:8]
            if len(self.buf) >= self.total:
                out = bytes(self.buf[:self.total])
                self.reset()
                return out
            return None
        if t == 3:  # FC frames are handled elsewhere; ignore
            return None
        return None


def split_send(payload: bytes) -> List[bytes]:
    """Split a payload into ISO-TP frames (SF or FF+CFs, no block handling)."""
    if len(payload) <= 7:
        return [encode_sf(payload)]
    frames = [encode_ff(payload)]
    for part in _chunks(payload[FF_DATA:], CF_DATA):
        frames.append(bytes([0x20]) + part)  # seq patched by caller if needed
    # fix sequence numbers
    for i in range(1, len(frames)):
        frames[i] = bytes([0x20 | (i & 0x0F)]) + frames[i][1:]
    return frames


def _chunks(data: bytes, n: int) -> Iterator[bytes]:
    for i in range(0, len(data), n):
        yield data[i:i + n]
