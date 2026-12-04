"""Backend abstraction: one physical diagnostic interface, multiple front-ends."""

from __future__ import annotations

import socket
import threading
from abc import ABC, abstractmethod
from typing import Optional


class VciError(Exception):
    """Base error for all backend/transport problems."""


class Transport(ABC):
    """A byte pipe to the adapter (ELM327-compatible)."""

    @abstractmethod
    def write(self, data: bytes) -> None: ...

    @abstractmethod
    def read_until_prompt(self, timeout: float) -> str:
        """Read until the ELM prompt '>' (or timeout). Returns raw text."""

    @abstractmethod
    def flush_input(self) -> None: ...

    @abstractmethod
    def close(self) -> None: ...

    def __enter__(self) -> "Transport":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


class TcpTransport(Transport):
    """ELM327 over TCP (WiFi adapters such as AUTOGEN 192.168.0.10:35000)."""

    def __init__(self, host: str, port: int) -> None:
        self.host, self.port = host, port
        try:
            self.sock = socket.create_connection((host, port), timeout=5.0)
        except OSError as e:
            raise VciError(f"TCP-Verbindung zu {host}:{port} fehlgeschlagen: {e}") from e
        self.sock.settimeout(0.2)
        self.lock = threading.Lock()

    def write(self, data: bytes) -> None:
        with self.lock:
            self.sock.sendall(data)

    def read_until_prompt(self, timeout: float) -> str:
        buf = bytearray()
        deadline = _deadline(timeout)
        with self.lock:
            while True:
                remaining = deadline - _now()
                if remaining <= 0:
                    break
                self.sock.settimeout(remaining)
                try:
                    chunk = self.sock.recv(4096)
                except socket.timeout:
                    break
                if not chunk:
                    raise VciError("Adapter hat die Verbindung geschlossen")
                buf += chunk
                if buf.endswith(b">"):
                    break
        return buf.decode("ascii", "replace")

    def flush_input(self) -> None:
        with self.lock:
            self.sock.settimeout(0.05)
            try:
                while True:
                    if not self.sock.recv(4096):
                        break
            except socket.timeout:
                pass
            except OSError:
                pass

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


class SerialTransport(Transport):
    """ELM327 over USB/Bluetooth serial (needs pyserial)."""

    def __init__(self, device: str, baud: int = 38400) -> None:
        try:
            import serial  # type: ignore
        except ImportError as e:  # pragma: no cover
            raise VciError("pyserial fehlt: pip install pyserial") from e
        self.ser = serial.Serial(device, baud, timeout=0.2)
        self.lock = threading.Lock()

    def write(self, data: bytes) -> None:
        with self.lock:
            self.ser.write(data)

    def read_until_prompt(self, timeout: float) -> str:
        buf = bytearray()
        deadline = _deadline(timeout)
        with self.lock:
            while _now() < deadline:
                self.ser.timeout = max(0.01, deadline - _now())
                chunk = self.ser.read(4096)
                if chunk:
                    buf += chunk
                    if buf.endswith(b">"):
                        break
        return buf.decode("ascii", "replace")

    def flush_input(self) -> None:
        with self.lock:
            self.ser.reset_input_buffer()

    def close(self) -> None:
        try:
            self.ser.close()
        except Exception:
            pass


def _now() -> float:
    import time

    return time.monotonic()


def _deadline(timeout: float) -> float:
    return _now() + timeout


def open_transport(url: str) -> Transport:
    """Open a transport from a URL.

    Supported:
      tcp://HOST:PORT          ELM327 WiFi adapter (default 192.168.0.10:35000)
      serial://DEVICE[:BAUD]   USB/serial adapter (pyserial), default 38400
      sim://[HOST]:PORT        build-in ELM327 simulator (see `openvci simulate`)
    """
    url = url.strip()
    scheme, _, rest = url.partition("://")
    scheme = scheme.lower()
    if scheme == "tcp":
        host, port = _split_host_port(rest or "192.168.0.10:35000", 35000)
        return TcpTransport(host, port)
    if scheme == "serial":
        parts = rest.split(":")
        baud = int(parts[1]) if len(parts) > 1 else 38400
        return SerialTransport(parts[0], baud)
    if scheme == "sim":
        host, port = _split_host_port(rest or "127.0.0.1:35000", 35000)
        return TcpTransport(host, port)
    raise VciError(f"Unbekanntes Transport-Schema: {scheme!r} ({url})")


def _split_host_port(s: str, default_port: int) -> tuple[str, int]:
    if ":" in s:
        host, _, p = s.rpartition(":")
        return host or "192.168.0.10", int(p or default_port)
    return s, default_port


class Backend(ABC):
    """Base class for logical backends built on top of a transport."""

    def __init__(self, transport: Transport) -> None:
        self.transport = transport
        self.lock = threading.RLock()

    @abstractmethod
    def describe(self) -> dict: ...

    def close(self) -> None:
        self.transport.close()


#: Default AUTOGEN / generic ELM327 WiFi adapter endpoint
DEFAULT_URL = "tcp://192.168.0.10:35000"
