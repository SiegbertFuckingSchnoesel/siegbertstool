"""openvci – universal VCI translator.

Makes a cheap ELM327-compatible adapter (AUTOGEN WiFi, clones, OBDLink …)
usable as:

* a J2534 pass-thru device  → ODIS PassThru, XENTRY Pass Thru, …
* a DoIP gateway (ISO 13400)
* a transparent ELM327 proxy with traffic logging

…all on this machine, against the standard AT command set of the adapter.
"""

__version__ = "0.1.0"
#: Name des Workers – so meldet er sich in Logs, J2534-Gerätelisten
#: (ODIS/XENTRY PassThru) und im Banner.
WORKER_NAME = "FuckingFastFranco"
__all__ = ["__version__", "WORKER_NAME"]
