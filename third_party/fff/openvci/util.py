"""Shared helpers: hex parsing, logging, small utilities."""

from __future__ import annotations

import logging
import re
import time
from typing import Iterable

log = logging.getLogger("openvci")

# --------------------------------------------------------------------------
# hex helpers
# --------------------------------------------------------------------------

_HEX_RE = re.compile(r"[0-9A-Fa-f]{2}")


def h(data: bytes) -> str:
    """bytes -> 'AA BB CC'"""
    return " ".join(f"{b:02X}" for b in data)


def hx(data: bytes) -> str:
    """bytes -> 'AABBCC'"""
    return "".join(f"{b:02X}" for b in data)


def parse_hex(text: str) -> bytes:
    """Extract all hex byte pairs from a string, ignoring separators."""
    return bytes(int(m.group(0), 16) for m in _HEX_RE.finditer(text.upper()))


def looks_like_hex(text: str) -> bool:
    t = text.replace(" ", "").replace(":", "")
    return bool(t) and all(c in "0123456789abcdefABCDEF" for c in t)


def can_id_str(cid: int, ext: bool = False) -> str:
    return f"{cid:08X}" if ext else f"{cid:03X}"


# --------------------------------------------------------------------------
# time
# --------------------------------------------------------------------------


def monotonic() -> float:
    return time.monotonic()


def timestamp_ms() -> int:
    """J2534-style timestamp in microseconds since DLL load; here: epoch µs."""
    return int(time.time() * 1_000_000)


# --------------------------------------------------------------------------
# logging
# --------------------------------------------------------------------------


def setup_logging(verbose: bool = False, log_file: str | None = None) -> None:
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if log_file:
        handlers.append(logging.FileHandler(log_file, encoding="utf-8"))
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%H:%M:%S")
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        handlers=handlers,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
        force=True,
    )
    if not verbose:
        logging.getLogger().setLevel(logging.INFO)
    for hnd in logging.getLogger().handlers:
        hnd.setFormatter(fmt)
    # silence chatter
    for noisy in ("socketserver",):
        logging.getLogger(noisy).setLevel(logging.WARNING)


class LineLogger:
    """Pretty traffic logger used by the proxy front-end."""

    def __init__(self, name: str, logfile: str | None = None) -> None:
        self.name = name
        self._fh = open(logfile, "a", encoding="utf-8", buffering=1) if logfile else None

    def log(self, direction: str, text: str) -> None:
        text = text.replace("\r", "\\r").replace("\n", "\\n")
        line = f"{time.strftime('%H:%M:%S')} [{self.name}] {direction} {text}"
        log.info(line)
        if self._fh:
            self._fh.write(line + "\n")

    def close(self) -> None:
        if self._fh:
            self._fh.close()


def clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def chunks(seq: bytes, n: int) -> Iterable[bytes]:
    for i in range(0, len(seq), n):
        yield seq[i : i + n]
