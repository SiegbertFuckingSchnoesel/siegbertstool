"""Transparent ELM327 proxy: lets any number of ELM-speaking apps (Torque,
Car Scanner, your own scripts ...) share the single WiFi adapter and logs
every byte for reverse-engineering / debugging."""

from __future__ import annotations

import socket
import socketserver
import threading
import time
from typing import Optional

from ..backend import DEFAULT_URL, open_transport
from ..util import LineLogger, log
from .. import WORKER_NAME


class ElmProxy:
    """TCP server: many clients in, one adapter session out (serialized)."""

    def __init__(self, target_url: str = DEFAULT_URL,
                 listen_port: int = 35000, listen_host: str = "127.0.0.1",
                 logfile: Optional[str] = None) -> None:
        self.target_url = target_url
        self.listen_host, self.listen_port = listen_host, listen_port
        self.logger = LineLogger("proxy", logfile)
        self.session_lock = threading.Lock()
        self.current: Optional[socket.socket] = None

    def start(self) -> None:
        class Srv(socketserver.ThreadingTCPServer):
            allow_reuse_address = True
            daemon_threads = True

        srv = Srv((self.listen_host, self.listen_port), _Handler)
        srv.proxy = self  # type: ignore[attr-defined]
        threading.Thread(target=srv.serve_forever, daemon=True,
                        name=f"{WORKER_NAME}-elmproxy").start()
        log.info("%s: ELM327-Proxy auf tcp://%s:%d -> %s",
                 WORKER_NAME, self.listen_host, self.listen_port,
                 self.target_url)

    # -- session handling ------------------------------------------------

    def run_session(self, client: socket.socket) -> None:
        """Pump bytes between one client and the adapter."""
        with self.session_lock:
            try:
                tr = open_transport(self.target_url)
            except Exception as e:
                log.error("Proxy: Zieladapter nicht erreichbar (%s)", e)
                try:
                    client.sendall(b"\rUNABLE TO CONNECT>")
                except OSError:
                    pass
                return
            sock = getattr(tr, "sock", None)
            if sock is None:  # serial transport: no fd pump
                log.error("Proxy: nur TCP-Backends unterstützt")
                tr.close()
                return
            try:
                sock.settimeout(None)
                client.settimeout(None)
                stop = threading.Event()

                def pump(src: socket.socket, dst: socket.socket,
                         direction: str) -> None:
                    try:
                        while not stop.is_set():
                            data = src.recv(4096)
                            if not data:
                                break
                            self.logger.log(direction, data.decode("ascii",
                                                                   "replace"))
                            dst.sendall(data)
                    except OSError:
                        pass
                    finally:
                        stop.set()

                t1 = threading.Thread(target=pump, args=(client, sock, "C->A"),
                                      daemon=True)
                t2 = threading.Thread(target=pump, args=(sock, client, "A->C"),
                                      daemon=True)
                t1.start()
                t2.start()
                t1.join()
                stop.set()
                try:
                    sock.close()
                except OSError:
                    pass
            finally:
                try:
                    client.close()
                except OSError:
                    pass


class _Handler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        self.server.proxy.run_session(self.request)  # type: ignore[attr-defined]
