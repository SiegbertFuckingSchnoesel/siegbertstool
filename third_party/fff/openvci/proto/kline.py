"""ISO 14230-2 (KWP2000) / ISO 9141 frame codec for K-Line work."""

from __future__ import annotations

from typing import Optional


class KwpError(Exception):
    pass


def checksum(data: bytes) -> int:
    cs = 0
    for b in data:
        cs ^= b
    return cs & 0xFF


def build(target: int, source: int, payload: bytes,
          hdr_fmt: Optional[int] = None) -> bytes:
    """Build a KWP2000 header + payload + checksum.

    Format byte: 0x80 | len<0x80 (1-byte length) or 0x80 | 0x00 (PCI) ...
    We use the simple 1-byte-length form (len < 128) and the 3-byte form
    otherwise.
    """
    if hdr_fmt is None:
        hdr_fmt = 0x80 if len(payload) < 0x80 else 0x00
    if hdr_fmt & 0x3F:  # length encoded in format byte
        if len(payload) != (hdr_fmt & 0x3F):
            raise KwpError("Format-Byte passt nicht zur Nutzdatenlänge")
        hdr = bytes([hdr_fmt, target, source])
    else:
        hdr = bytes([hdr_fmt, target, source, len(payload)])
    body = hdr + payload
    return body + bytes([checksum(body)])


def parse(data: bytes) -> tuple[int, int, bytes]:
    """Parse a KWP frame -> (target, source, payload). Verifies checksum."""
    if len(data) < 4:
        raise KwpError(f"KWP-Rahmen zu kurz: {data.hex()}")
    fmt = data[0]
    if fmt & 0x80 and (fmt & 0x3F):
        # length inside format byte
        hdr_len = 3
        plen = fmt & 0x3F
    else:
        hdr_len = 4
        plen = data[3]
    if len(data) < hdr_len + plen + 1:
        raise KwpError(f"KWP-Rahmen unvollständig: {data.hex()}")
    body = data[:hdr_len + plen]
    if checksum(body) != data[hdr_len + plen]:
        raise KwpError("Prüfsummenfehler")
    return data[1], data[2], data[hdr_len:hdr_len + plen]


#: 5-baud init address -> ECU 2-byte keybytes (typical values)
KEYBYTES = {
    0x01: (0x8F, 0xEB),  # engine block 01 (VAG-like)
    0x17: (0x01, 0x8A),  # dash
}


def five_baud_byte(addr: int) -> int:
    """The 5-baud address byte as sent by the ELM (ATIIA)."""
    return addr & 0x7F
