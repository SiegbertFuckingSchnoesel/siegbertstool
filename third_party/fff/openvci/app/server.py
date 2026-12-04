"""Orchestrator: brings backend + all frontends up (`openvci serve`)."""

from __future__ import annotations

import threading
import time
from typing import Any, Optional

from ..backend import DEFAULT_URL, VciError
from ..backend.elm327 import Elm327, connect
from ..backend.simulator import start_simulator
from ..front.doip import DoipGateway
from ..front.elmproxy import ElmProxy
from ..front.j2534 import DEFAULT_PORT as J2534_PORT, J2534Server
from ..util import log
from .. import WORKER_NAME


class LazyElm:
    """Connects to the adapter on first use, keeps retrying afterwards.

    All frontends hold this object; J2534 ops surface the original
    ERR_DEVICE_NOT_CONNECTED while the adapter is unreachable.
    """

    def __init__(self, url: str = DEFAULT_URL, verbose: bool = False) -> None:
        object.__setattr__(self, "_url", url)
        object.__setattr__(self, "_elm", None)
        object.__setattr__(self, "_verbose", verbose)
        object.__setattr__(self, "_lock", threading.Lock())

    def _connect(self) -> Elm327:
        with getattr(self, "_lock"):  # type: ignore[arg-type]
            elm: Optional[Elm327] = getattr(self, "_elm")  # type: ignore[arg-type]
            if elm is not None:
                return elm
            try:
                elm = connect(getattr(self, "_url"), verbose=getattr(self, "_verbose"))  # type: ignore[arg-type]
                object.__setattr__(self, "_elm", elm)
                log.info("Adapter verbunden: %s (%s)",
                         elm.version, getattr(self, "_url"))
                return elm
            except Exception as e:
                raise VciError(f"Adapter {getattr(self, '_url')} nicht erreichbar: {e}")  # type: ignore[arg-defined]

    def __getattr__(self, item: str) -> Any:
        return getattr(self._connect(), item)

    def is_connected(self) -> bool:
        return getattr(self, "_elm") is not None  # type: ignore[no-any-return]


def run_server(backend_url: str = DEFAULT_URL,
               simulate: bool = False,
               j2534_port: int = J2534_PORT,
               doip_port: int = 13400,
               proxy: bool = True,
               proxy_port: int = 35000,
               logfile: Optional[str] = None) -> None:
    """Start every front-end and serve until interrupted."""
    log.info("%s (openvci-Worker) startet …", WORKER_NAME)

    if simulate or backend_url.startswith("sim://"):
        from ..backend.simulator import start_simulator as start_sim
        # the simulator *is* the local 35000 endpoint – a proxy makes no sense
        start_sim("127.0.0.1", proxy_port if proxy else 35000)
        if proxy:
            log.info("Proxy im Simulator-Modus deaktiviert (Sim lauscht bereits lokal)")
            proxy = False

    elm = LazyElm(backend_url)

    if j2534_port:
        J2534Server(elm, port=j2534_port).start_background()
    if doip_port:
        DoipGateway(elm, port=doip_port).start()
    if proxy:
        ElmProxy(backend_url, listen_port=proxy_port, logfile=logfile).start()

    log.info("Worker läuft – Strg+C beendet.")
    print()
    print("  ┌─────────────────────────────────────────────────────────┐")
    print(f"  │ {WORKER_NAME} läuft!                                     │")
    if j2534_port:
        print(f"  │   J2534 (ODIS/XENTRY PassThru)   tcp://127.0.0.1:{j2534_port:<5}    │")
    if doip_port:
        print(f"  │   DoIP-Gateway (ISO 13400)       udp+tcp :{doip_port:<5}         │")
    if proxy:
        print(f"  │   ELM327-Proxy (Torque & Co.)    tcp://127.0.0.1:{proxy_port:<5}    │")
    print(f"  │   Backend                        {backend_url:<26}│")
    print("  └─────────────────────────────────────────────────────────┘")
    print()
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        log.info("Beende openvci …")
