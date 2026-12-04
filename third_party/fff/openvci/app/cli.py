"""openvci command line interface (German)."""

from __future__ import annotations

import argparse
import sys
import time
from typing import List, Optional

from ..backend import DEFAULT_URL, VciError
from ..backend.elm327 import BUS_NAMES, Elm327, connect
from ..backend.simulator import start_simulator
from ..diag.profiles import guess_name, default_scan_range
from ..proto import obd2
from ..proto.uds import (EXTENDED_SESSION, UdsClient, UdsError,
                         UdsNegativeResponse, dtc_status_bits, dtc_text)
from ..util import h, log, parse_hex, setup_logging

OK = "\u2714"    # ✔
BAD = "\u2718"   # ✘
WARN = "\u26A0"  # ⚠


def _backend_from(args: argparse.Namespace) -> str:
    url = args.backend
    if getattr(args, "sim", False) or url == "sim://":
        url = "sim://127.0.0.1:" + str(getattr(args, "sim_port", 35000))
    return url


def _connect(args: argparse.Namespace, required: bool = True
             ) -> Optional[Elm327]:
    url = _backend_from(args)
    if url.startswith("sim://"):
        try:
            return connect(url)
        except VciError:
            start_simulator("127.0.0.1", int(url.rsplit(":", 1)[1]))
            time.sleep(0.3)
            return connect(url)
    try:
        return connect(url, verbose=args.verbose)
    except VciError as e:
        if required:
            print(f"{BAD} {e}")
            raise SystemExit(2) from e
        return None


# --------------------------------------------------------------------- doctor


def cmd_doctor(args: argparse.Namespace) -> int:
    url = _backend_from(args)
    print(f"FuckingFastFranco (openvci-Worker) – doctor – Backend: {url}")
    print()

    def line(ok: bool, text: str, detail: str = "") -> None:
        mark = OK if ok else BAD
        print(f"  {mark} {text}" + (f"  –  {detail}" if detail else ""))

    results = []

    # 1: Verbindung
    try:
        elm = _connect(args)
        line(True, "Verbindung zum Adapter", getattr(elm, "version", "?"))
        results.append(True)
    except VciError as e:
        line(False, "Verbindung zum Adapter", str(e))
        print("\nHinweise:")
        print("  • WiFi-Adapter: mit dessen WLAN verbinden (SSID wie")
        print("    'AUTOGEN'/'OBD2'; Standard-IP 192.168.0.10:35000)")
        print("  • Erst probieren:  openvci doctor --sim   (ohne Auto testbar)")
        return 2

    # 2: Spannung
    try:
        v = elm.voltage()
        vv = float(v.replace("V", "").replace(",", "."))
        line(vv > 8.0, "Fahrzeugbatterie", f"{v} (Zündung an?)")
        results.append(vv > 8.0)
    except Exception:
        line(False, "Fahrzeugbatterie", "nicht lesbar")

    # 3: OBD-II Autodetect (Protokoll + ECU)
    proto = None
    try:
        proto = obd2.protocol_autodetect(elm)
        line(proto is not None, "OBD-II Autodetect",
             f"Protokoll {proto}: {BUS_NAMES.get(proto, '?')}"
             if proto else "keine ECU-Antwort")
        results.append(proto is not None)
    except Exception as e:
        line(False, "OBD-II Autodetect", str(e))
        results.append(False)

    # 4: VIN
    vin = None
    try:
        vin = obd2.read_vin(elm)
        line(bool(vin), "VIN (Mode 09)", vin or "nicht lesbar")
        results.append(bool(vin))
    except Exception as e:
        line(False, "VIN (Mode 09)", str(e))

    # 5: Fehlerspeicher
    try:
        dtcs = obd2.read_dtcs(elm)
        line(True, "Fehlerspeicher (Mode 03)",
             f"{len(dtcs)} Einträge" + (": " + ", ".join(d for d, _ in dtcs)
                                        if dtcs else " (leer)"))
    except Exception as e:
        line(False, "Fehlerspeicher (Mode 03)", str(e))

    # 6: UDS-Schnelltest über die Engine-Adresse
    try:
        client = UdsClient(elm, 0x7E0, 0x7E8)
        client.session(EXTENDED_SESSION)
        v2 = client.read_vin()
        line(bool(v2), "UDS Diagnose (0x7E0)", f"VIN {v2!r}")
        results.append(bool(v2))
    except (UdsError, VciError) as e:
        line(False, "UDS Diagnose (0x7E0)", str(e)[:80])
        results.append(False)

    print()
    good = sum(1 for r in results if r)
    print(f"Ergebnis: {good}/{len(results)} Kernfunktionen ok")
    return 0 if good == len(results) else 1


# --------------------------------------------------------------------- info


def cmd_info(args: argparse.Namespace) -> int:
    elm = _connect(args)
    info = elm.describe()
    print("Adapter:")
    for k, v in info.items():
        print(f"  {k:<12} {v}")
    try:
        pids = obd2.read_supported(elm)
        print("\nUnterstützte Mode-01-PIDs:",
              " ".join(f"{p:02X}" for p in pids) if pids else "keine")
        print("(04 Motorlast, 05 Kühlmittel, 0C Drehzahl, 0D Geschwindigkeit,"
              " 10 MAF, 11 Drosselklappe …)")
    except Exception as e:
        print(f"PID-Abfrage schlug fehl: {e}")
    return 0


# --------------------------------------------------------------------- scan


def cmd_scan(args: argparse.Namespace) -> int:
    elm = _connect(args)
    print("ECU-Scan (UDS 0x7E0–0x7E7, Tester Present + VIN) …\n")
    found = 0
    for tx in default_scan_range():
        rx = tx + 8
        client = UdsClient(elm, tx, rx)
        try:
            client.session(EXTENDED_SESSION)
            vin = client.read_vin()
            name = guess_name(tx)
            print(f"  {OK} 0x{tx:03X} ({name}) – VIN {vin}")
            found += 1
        except (UdsError, VciError):
            pass
    if not found:
        print(f"  {WARN} keine UDS-Steuergeräte gefunden")
        print("      (Zündung an? CAN-Fahrzeug? ältere K-Line-Fahrzeuge"
              " -> openvci uds --help)")
    else:
        print(f"\n{found} Steuergerät(e) erreichbar")
    return 0 if found else 1


# --------------------------------------------------------------------- vin / dtc / live


def cmd_vin(args: argparse.Namespace) -> int:
    elm = _connect(args)
    vin = obd2.read_vin(elm)
    print(f"OBD-II VIN (Mode 09 02): {vin or 'nicht lesbar'}")
    if args.uds:
        for tx in default_scan_range():
            client = UdsClient(elm, tx, tx + 8)
            try:
                client.session(EXTENDED_SESSION)
                v = client.read_vin()
                if v:
                    print(f"UDS 0x{tx:03X} ({guess_name(tx)}): {v}")
            except (UdsError, VciError):
                pass
    return 0


def cmd_dtc(args: argparse.Namespace) -> int:
    elm = _connect(args)
    if args.clear:
        ok = obd2.clear_dtcs(elm)
        print(("Fehlerspeicher" if ok else "Löschen") +
              ("" if ok else " konnte nicht gelöscht werden") +
              (" gelöscht" if ok else ""))
        if args.uds:
            for tx in default_scan_range():
                client = UdsClient(elm, tx, tx + 8)
                try:
                    client.clear_dtc()
                    print(f"UDS 0x{tx:03X} ({guess_name(tx)}): geleert")
                except (UdsError, VciError):
                    pass
        return 0

    total = 0
    print("== OBD-II Fehlerspeicher (Mode 03) ==")
    dtcs = obd2.read_dtcs(elm)
    for code, src in dtcs:
        print(f"  {code}  (Quelle {src})")
    total += len(dtcs)
    if not dtcs:
        print("  (leer)")

    if args.uds:
        print("\n== UDS-Fehlerspeicher (19 02) ==")
        for tx in default_scan_range():
            client = UdsClient(elm, tx, tx + 8)
            try:
                client.session(EXTENDED_SESSION)
                recs = client.read_dtc_info()
            except (UdsError, VciError):
                continue
            if not recs:
                continue
            print(f"  0x{tx:03X} ({guess_name(tx)}):")
            for dtc, status in recs:
                bits = ", ".join(dtc_status_bits(status)) or "-"
                print(f"    {dtc_text(dtc)}  [{bits}]")
            total += len(recs)
    print(f"\nGesamt: {total} DTC(s)")
    return 0


def cmd_live(args: argparse.Namespace) -> int:
    elm = _connect(args)
    wanted: List[int] = [int(p, 16) for p in args.pids.split(",") if p.strip()]
    if not wanted:
        wanted = [0x04, 0x05, 0x0C, 0x0D, 0x10, 0x11]
    specs = [obd2.PIDS[p] for p in wanted if p in obd2.PIDS]
    print("Live-Daten (Strg+C zum Beenden)")
    print("  " + " | ".join(s.name for s in specs))
    print("  " + "-" * (len(specs) * 34))
    try:
        while True:
            row = []
            for spec in specs:
                try:
                    v = obd2.read_pid(elm, spec.pid)
                except Exception:
                    v = None
                text = "?" if v is None else f"{v:g} {spec.unit}"
                row.append(f"{spec.name}={text}")
            print(" | ".join(row))
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print()
    return 0


# --------------------------------------------------------------------- uds console


HELP = """
Befehle:
  send <hex>          rohe UDS-Anfrage senden (z.B. send 22F190)
  session <01|02|03>  Diagnose-Sitzung wechseln
  did <hex>           Daten-ID lesen (z.B. did F190)
  dtc                 Fehlerspeicher lesen (19 02 FF)
  dtc clear           Fehlerspeicher löschen (14 FF FF FF)
  tester              Tester Present senden
  vin                 VIN über F190 lesen
  reset <01|02|03>    Steuergerät-Reset
  exit / quit         Konsole verlassen
"""


def cmd_uds(args: argparse.Namespace) -> int:
    elm = _connect(args)
    client = UdsClient(elm, args.tx, args.rx, ext=args.ext)
    print(f"UDS-Konsole – Anfragen an 0x{args.tx:03X}, Antworten von 0x{args.rx:03X}")
    print(HELP)
    while True:
        try:
            raw = input("uds> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not raw:
            continue
        cmd, _, rest = raw.partition(" ")
        try:
            if cmd in ("exit", "quit", "q"):
                return 0
            elif cmd == "help":
                print(HELP)
            elif cmd == "send":
                data = parse_hex(rest)
                resp = client.raw_request(data)
                print(f"  <- {h(resp)}")
            elif cmd == "session":
                client.session(int(rest or "03", 16))
                print("  <- OK")
            elif cmd == "did":
                resp = client.read_did(int(rest, 16))
                print(f"  <- {h(resp)}")
            elif cmd == "dtc":
                if rest.strip().lower() == "clear":
                    client.clear_dtc()
                    print("  <- geleert")
                else:
                    for dtc, status in client.read_dtc_info():
                        bits = ", ".join(dtc_status_bits(status)) or "-"
                        print(f"  {dtc_text(dtc)}  [{bits}]")
            elif cmd == "tester":
                print("  <- OK" if client.tester_present() else "  <- keine Antwort")
            elif cmd == "vin":
                print(f"  <- {client.read_vin()}")
            elif cmd == "reset":
                resp = client.ecu_reset(int(rest or "01", 16))
                print(f"  <- {h(resp)}")
            else:
                print("  unbekannter Befehl – 'help' zeigt alle")
        except UdsNegativeResponse as e:
            print(f"  <- {e}")
        except UdsError as e:
            print(f"  <- FEHLER: {e}")
        except VciError as e:
            print(f"  <- FEHLER: {e}")


# --------------------------------------------------------------------- serve / test


def cmd_serve(args: argparse.Namespace) -> int:
    from .server import run_server
    run_server(
        backend_url=_backend_from(args),
        simulate=args.sim,
        j2534_port=args.j2534_port,
        doip_port=args.doip_port,
        proxy=not args.no_proxy,
        proxy_port=args.proxy_port,
        logfile=args.log,
    )
    return 0


def cmd_j2534_test(args: argparse.Namespace) -> int:
    """End-to-end: J2534 client -> wire server -> ELM (Simulator) -> VIN."""
    from ..front.j2534 import (FLOW_CONTROL_FILTER, ISO15765, J2534Client,
                               J2534Server)
    url = _backend_from(args)
    if url.startswith("sim://"):
        port = int(url.rsplit(":", 1)[1])
        start_simulator("127.0.0.1", port)
        from ..backend.elm327 import connect as _c
        elm = _c(f"sim://127.0.0.1:{port}")
    else:
        elm = _connect(args)
    srv = J2534Server(elm, port=0)
    srv.start_background()
    cli = J2534Client("127.0.0.1", srv.port)
    print(f"J2534-Testclient verbindet tcp://127.0.0.1:{srv.port}")

    r = cli.call("Open", name="openvci-test")
    print("  Open:", r.get("err"), "deviceId", r.get("deviceId"))
    r = cli.call("Connect", protocolId=ISO15765, flags=0, baud=500000)
    chan = r["channelId"]
    print("  Connect: err", r["err"], "Kanal", chan)
    r = cli.call("StartMsgFilter", channelId=chan,
                 filterType=FLOW_CONTROL_FILTER,
                 maskMsg={"data": "000007FF"},
                 patternMsg={"data": "000007E8"},
                 flowControlMsg={"data": "000007E0" + "300000"})
    print("  StartMsgFilter (FLOW): err", r["err"], "Filter", r.get("filterId"))
    r = cli.call("WriteMsgs", channelId=chan, msgs=[
        {"data": "000007E0" + "22F190", "txFlags": 0}])
    print("  WriteMsgs (22 F1 90 an 0x7E0): err", r["err"])
    r = cli.call("ReadMsgs", channelId=chan, timeoutMs=3000, numMsgs=8)
    msgs = r.get("msgs", [])
    print("  ReadMsgs:", len(msgs), "Antwort(en)")
    for m in msgs:
        data = bytes.fromhex(m["data"])
        cid = int.from_bytes(data[:4], "big")
        payload = data[4:]
        print(f"    0x{cid:03X} <- {h(payload)}")
        if payload[:3] == bytes([0x62, 0xF1, 0x90]):
            print(f"    => VIN: {payload[3:20].decode('ascii', 'replace')}")
    ok = any(bytes.fromhex(m["data"])[4:7] == bytes([0x62, 0xF1, 0x90])
             for m in msgs)

    # --- long request > 7 bytes: manual ISO-TP (FF/FC/CF) over the wire ---
    long_payload = "2EF199" + "112233445566778899AABBCCDDEE"  # 18 bytes
    r = cli.call("WriteMsgs", channelId=chan, msgs=[
        {"data": "000007E0" + long_payload, "txFlags": 0}])
    print("  WriteMsgs (2E F1 99 + 15 Bytes, manueller ISO-TP): err", r["err"])
    r = cli.call("ReadMsgs", channelId=chan, timeoutMs=4000, numMsgs=8)
    msgs2 = r.get("msgs", [])
    ok_long = False
    for m in msgs2:
        payload = bytes.fromhex(m["data"])[4:]
        print(f"    <- {h(payload)}")
        if payload[:3] == bytes([0x6E, 0xF1, 0x99]):
            ok_long = True
            print("    => WriteDID über ISO-TP bestätigt (6E F1 99)")
    ok = ok and ok_long
    print(f"\n{OK if ok else BAD} J2534-Ende-zu-Ende-Test "
          + ("erfolgreich" if ok else "fehlgeschlagen"))
    return 0 if ok else 1


# --------------------------------------------------------------------- kennfeld


def _kennfeld_connect(args: argparse.Namespace):
    """UDS-Client + KennfeldManager gegen das Motorsteuergerät (0x7E0)."""
    from ..kennfeld.manager import KennfeldManager
    elm = _connect(args)
    uds = UdsClient(elm, args.tx, args.rx, ext=args.ext)
    return KennfeldManager(uds)


def _resolve_map(mgr, token: str):
    """'F201', 'Zündwinkel' oder Index → DID."""
    from ..kennfeld.manager import KennfeldManager
    t = token.strip().lower()
    if t.startswith("0x"):
        t = t[2:]
    if t.startswith("f") and len(t) == 4:
        try:
            return int(t, 16)
        except ValueError:
            pass
    for did, meta in KennfeldManager.META.items():
        if meta["name"].lower() == t or t in meta["name"].lower():
            return did
    if token.isdigit():
        idx = int(token)
        maps = mgr.list_maps()
        if 0 < idx <= len(maps):
            return maps[idx - 1]
    raise SystemExit(f"Kennfeld {token!r} nicht gefunden "
                      f"(verfügbar: {', '.join(m['name'] for m in KennfeldManager.META.values())})")


def cmd_kf_list(args) -> int:
    mgr = _kennfeld_connect(args)
    print("Kalibrier-Index des Motorsteuergeräts (0x7E0):\n")
    for i, did in enumerate(mgr.list_maps(), 1):
        from ..kennfeld.manager import KennfeldManager as K
        meta = K.META.get(did, {})
        print(f"  {i}. 0x{did:04X}  {meta.get('name', '?'):<22}"
              f" [{meta.get('type', '?')}]")
    return 0


def cmd_kf_show(args) -> int:
    mgr = _kennfeld_connect(args)
    kf = mgr.read(_resolve_map(mgr, args.map))
    print(kf.ascii(show_values=args.values))
    return 0


def cmd_kf_analyze(args) -> int:
    from ..kennfeld.advisor import Analyzer, llm_explain
    mgr = _kennfeld_connect(args)
    kf = mgr.read(_resolve_map(mgr, args.map))
    print(Analyzer().narrative(kf))
    if args.llm:
        text = llm_explain(kf)
        print("\n--- LLM-Erklärung (lokal, Ollama) ---")
        print(text or "(kein Ollama erreichbar – Überspringe, Analyse oben"
                      " ist vollständig)")
    return 0


def cmd_kf_tune(args) -> int:
    from ..kennfeld.advisor import Advisor, GOALS
    mgr = _kennfeld_connect(args)
    did = _resolve_map(mgr, args.map)
    kf = mgr.read(did)
    print(kf.ascii())
    frisur = Advisor().suggest(kf, args.goal, args.strength)
    print(f"\nFrisur '{frisur.kurzel}' – {frisur.beschreibung}")
    print(f"  geänderte Zellen : {frisur.changed_cells} / {len(kf.z_flat)}")
    print(f"  Risiko-Bewertung : {frisur.risiko_pct:.0f} %  "
          f"({WARN} Grenzwerte werden geklemmt, Kennfelder nur im"
          " offenen Betrieb/Prüfstand testen)")
    print(f"\n{OK} Ergebnis:")
    print(frisur.kf.ascii())
    if args.out:
        import json as _json
        with open(args.out, "w", encoding="utf-8") as fh:
            _json.dump(frisur.kf.to_json_dict(), fh, indent=2, ensure_ascii=False)
        print(f"\nGespeichert: {args.out}")
        print("Zurückspielen mit: openvci kennfeld write "
              f"{args.map} --file {args.out}")
    if not args.dry_run and not args.out:
        # direkt schreiben
        try:
            mgr.write(frisur.kf)
            print(f"\n{OK} Zurückgeschrieben. CRC jetzt: 0x{mgr.checksum():04X}")
        except Exception as e:
            print(f"\n{BAD} Schreiben fehlgeschlagen: {e}")
            return 1
    return 0


def cmd_kf_write(args) -> int:
    import json as _json
    mgr = _kennfeld_connect(args)
    did = _resolve_map(mgr, args.map)
    current = mgr.read(did)
    with open(args.file, "r", encoding="utf-8") as fh:
        tuned = Kennfeld.from_json_dict(_json.load(fh), base=current)
    print(f"Originalspanne {current.zmin():g}…{current.zmax():g}, "
          f"max. Differenz {current.max_abs_diff(tuned):g} "
          f"(Toleranzgrenze {tuned.write_tolerance_pct:g} % der Spanne)")
    mgr.write(tuned, force=args.force)
    verify = mgr.read(did)
    ok = verify.max_abs_diff(tuned) == 0
    print(f"{'✔' if ok else '✘'} {'bestätigt' if ok else 'ABWEICHUNG'}"
          f" – CRC jetzt 0x{mgr.checksum():04X}")
    return 0 if ok else 1


def cmd_kf_checksum(args) -> int:
    mgr = _kennfeld_connect(args)
    print(f"CRC16 über alle Kennfelder: 0x{mgr.checksum():04X}")
    return 0


def cmd_kf_scan_dump(args) -> int:
    from ..kennfeld.detect import scan_dump
    with open(args.file, "rb") as fh:
        print(scan_dump(fh.read()))
    return 0


def cmd_kf_demo(args) -> int:
    """Komplette Frisier-Pipeline gegen den Simulator."""
    from ..kennfeld.advisor import Advisor, Analyzer
    mgr = _kennfeld_connect(args)
    print("== 1) Kalibrierbereich auslesen ==")
    maps = mgr.list_maps()
    print(f"   {len(maps)} Kennfelder, CRC 0x{mgr.checksum():04X}")
    kf = mgr.read(_resolve_map(mgr, "Zündwinkel"))
    print("\n== 2) KI-Analyse ==")
    print(Analyzer().narrative(kf))
    print("\n== 3) Frisur 'power' (Stärke 0.4) ==")
    frisur = Advisor().suggest(kf, "power", 0.4)
    print(f"   {frisur.beschreibung}")
    print(f"   geänderte Zellen: {frisur.changed_cells}, "
          f"Risiko {frisur.risiko_pct:.0f} %")
    print("\n== 4) Zurückschreiben (SecurityAccess + 2E) ==")
    mgr.write(frisur.kf)
    print(f"   CRC jetzt 0x{mgr.checksum():04X}")
    print("\n== 5) Verifikation ==")
    verify = mgr.read(kf.did)
    diff = verify.max_abs_diff(frisur.kf)
    print(f"   Max. Abweichung im Steuergerät: {diff:g} → "
          f"{'✔ übernommen' if diff == 0 else '✘ FEHLGESCHLAGEN'}")
    print("\n== 6) Neuer Zustand ==")
    print(frisur.kf.ascii())
    print(f"\n{OK} Demo-Pipeline komplett. Selbst ausprobieren:")
    print("   openvci --sim kennfeld show Zündwinkel --values")
    print("   openvci --sim kennfeld tune Zündwinkel --goal smooth --dry-run")
    return 0 if diff == 0 else 1


def cmd_ecu_db(args: argparse.Namespace) -> int:
    """Listet die ECU-Familien-Datenbank (öffentliches Wissen)."""
    from ..diag.profiles import find_ecu_families
    fams = find_ecu_families(args.search)
    if not fams:
        print("keine Treffer")
        return 1
    for f in fams:
        print(f"  {f['name']}  [{f.get('hersteller', '?')}]")
        print(f"      Marken    : {', '.join(f.get('marken', []))}")
        print(f"      Baureihe  : {f.get('baureihe', '?')}")
        print(f"      Protokoll : {f.get('protokoll', '?')}")
        print(f"      Transport : {f.get('transport', '?')}")
        if f.get("hinweis"):
            print(f"      Hinweis   : {f['hinweis']}")
        print()
    print(f"{len(fams)} Familie(n)")
    return 0


def cmd_kf_autotune(args) -> int:
    """AutoTune: ausgewogenes Gesamtoptimum über alle Kennfelder."""
    from ..kennfeld.autotune import PROFILES, autotune
    mgr = _kennfeld_connect(args)
    maps = mgr.all_maps()
    result = autotune(maps, profile=args.profile,
                      strength=(args.strength if args.strength else None))
    print(result.summary())
    if args.write:
        tuned = [m.tuned for m in result.maps if m.changed_cells > 0]
        print(f"\nSchreibe {len(tuned)} Kennfeld(er) …")
        oks = mgr.write_all(tuned)
        for m, ok in zip((x for x in result.maps if x.changed_cells > 0), oks):
            print(f"  {'✔' if ok else '✘'} {m.name}")
        print(f"CRC jetzt: 0x{mgr.checksum():04X}")
        return 0 if all(oks) else 1
    print("\nVorschau only – mit --write wird geschrieben. Profile: "
          + ", ".join(PROFILES))
    return 0


# --------------------------------------------------------------------- parser


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="openvci",
        description="openvci – macht aus einem günstigen ELM327-Adapter"
                    " ein universelles Diagnose-Interface"
                    " (J2534 / DoIP / ELM327-Proxy).",
        epilog="Beispiele:\n"
               "  openvci doctor --sim            kompletter Selbsttest ohne Auto\n"
               "  openvci doctor                  Selbsttest gegen den echten Adapter\n"
               "  openvci serve                   J2534+DoIP+Proxy-Dienste starten\n"
               "  openvci dtc --uds               Fehlerspeicher lesen\n",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--backend", default=DEFAULT_URL,
                   help=f"Adapter-URL (Standard: {DEFAULT_URL}; "
                        "Alternativen: sim://, serial:///dev/ttyUSB0:38400)")
    p.add_argument("--sim", action="store_true",
                   help="nutzt den eingebauten Simulator als Backend")
    p.add_argument("--sim-port", type=int, default=35000)
    p.add_argument("--verbose", "-v", action="store_true")
    p.add_argument("--log", default=None, help="Logdatei (Mitschnitt)")
    sub = p.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("doctor", help="Adapter- und Fahrzeug-Selbsttest")
    d.add_argument("--sim", action="store_true", default=argparse.SUPPRESS)
    d.set_defaults(fn=cmd_doctor)

    i = sub.add_parser("info", help="Adapterdetails & unterstützte PIDs")
    i.set_defaults(fn=cmd_info)

    s = sub.add_parser("scan", help="UDS-Steuergeräte suchen (0x7E0–0x7E7)")
    s.set_defaults(fn=cmd_scan)

    v = sub.add_parser("vin", help="VIN lesen")
    v.add_argument("--uds", action="store_true", help="auch UDS F190 je ECU")
    v.set_defaults(fn=cmd_vin)

    dtc = sub.add_parser("dtc", help="Fehlerspeicher lesen/löschen")
    dtc.add_argument("--clear", action="store_true")
    dtc.add_argument("--uds", action="store_true", help="auch UDS 19 02 je ECU")
    dtc.set_defaults(fn=cmd_dtc)

    lv = sub.add_parser("live", help="Live-Daten anzeigen")
    lv.add_argument("--pids", default="", help="Kommaliste, z.B. 0C,0D,05")
    lv.add_argument("--interval", type=float, default=1.0)
    lv.set_defaults(fn=cmd_live)

    u = sub.add_parser("uds", help="interaktive UDS-Konsole")
    u.add_argument("--tx", type=lambda x: int(x, 16), default=0x7E0)
    u.add_argument("--rx", type=lambda x: int(x, 16), default=0x7E8)
    u.add_argument("--ext", action="store_true", help="29-Bit-IDs")
    u.set_defaults(fn=cmd_uds)

    sv = sub.add_parser("serve", help="alle Frontends starten (J2534, DoIP, Proxy)")
    sv.add_argument("--sim", action="store_true", default=argparse.SUPPRESS)
    sv.add_argument("--j2534-port", type=int, default=55555)
    sv.add_argument("--doip-port", type=int, default=13400)
    sv.add_argument("--no-proxy", action="store_true")
    sv.add_argument("--proxy-port", type=int, default=35000)
    sv.set_defaults(fn=cmd_serve)

    jt = sub.add_parser("j2534-test", help="J2534-Ende-zu-Ende-Test (Standard: Simulator)")
    jt.add_argument("--sim", action="store_true", default=argparse.SUPPRESS)
    jt.set_defaults(fn=cmd_j2534_test)

    sm = sub.add_parser("simulate", help="ELM327-Simulator starten (ohne Auto)")
    sm.add_argument("--host", default="127.0.0.1")
    sm.add_argument("--port", type=int, default=35000)
    sm.set_defaults(fn=cmd_simulate)

    edb = sub.add_parser("ecu-db", help="bekannte ECU-Familien & Protokolle "
                                        "(öffentliche Datenbank)")
    edb.add_argument("search", nargs="?", default="",
                     help="Freitext-Filter (Marke, ECU, Protokoll)")
    edb.set_defaults(fn=cmd_ecu_db)

    gu = sub.add_parser("gui", help="FuckingFastFranco GUI "
                                    "(Live-Daten + 3D-Kennfeld, Browser)")
    gu.add_argument("--sim", action="store_true", default=argparse.SUPPRESS)
    gu.add_argument("--sim-port", type=int, default=35000)
    gu.add_argument("--port", type=int, default=8181)
    gu.add_argument("--host", default="127.0.0.1")
    gu.set_defaults(fn=cmd_gui)

    kf = sub.add_parser("kennfeld", help="KI-Kennfeld-Frisierer (ECU-Kalibrierung)")
    kf.add_argument("--sim", action="store_true", default=argparse.SUPPRESS)
    kf.add_argument("--tx", type=lambda x: int(x, 16), default=0x7E0)
    kf.add_argument("--rx", type=lambda x: int(x, 16), default=0x7E8)
    kf.add_argument("--ext", action="store_true")
    kfsub = kf.add_subparsers(dest="kf_cmd", required=True)

    k1 = kfsub.add_parser("list", help="Kalibrier-DIDs anzeigen")
    k1.set_defaults(fn=cmd_kf_list)

    k2 = kfsub.add_parser("show", help="Kennfeld als Heatmap anzeigen")
    k2.add_argument("map", help="Name, DID (F201) oder Index")
    k2.add_argument("--values", action="store_true", help="Zahlen statt Heatmap")
    k2.set_defaults(fn=cmd_kf_show)

    k3 = kfsub.add_parser("analyze", help="KI-Ananalyse eines Kennfelds")
    k3.add_argument("map")
    k3.add_argument("--llm", action="store_true",
                    help="zusätzliche Erklärung über lokales Ollama")
    k3.set_defaults(fn=cmd_kf_analyze)

    k4 = kfsub.add_parser("tune", help="Frisur anwenden (smooth/power/"
                                      "economy/shift_peak)")
    k4.add_argument("map")
    k4.add_argument("--goal", default="power", choices=["smooth", "power",
                                                        "economy", "shift_peak"])
    k4.add_argument("--strength", type=float, default=0.5)
    k4.add_argument("--dry-run", action="store_true", help="nicht schreiben")
    k4.add_argument("--out", default=None, help="als JSON speichern")
    k4.set_defaults(fn=cmd_kf_tune)

    k5 = kfsub.add_parser("write", help="Kennfeld aus JSON zurückschreiben")
    k5.add_argument("map")
    k5.add_argument("--file", required=True)
    k5.add_argument("--force", action="store_true")
    k5.set_defaults(fn=cmd_kf_write)

    k6 = kfsub.add_parser("checksum", help="CRC16 des Kalibrierbereichs")
    k6.set_defaults(fn=cmd_kf_checksum)

    k7 = kfsub.add_parser("scan-dump", help="Achsen/Karten in Binärdatei suchen")
    k7.add_argument("file")
    k7.set_defaults(fn=cmd_kf_scan_dump)

    k8 = kfsub.add_parser("demo", help="komplette Frisier-Pipeline (Simulator)")
    k8.set_defaults(fn=cmd_kf_demo)

    k9 = kfsub.add_parser("autotune",
                          help="automatisch ausgewogenes Profil über ALLE "
                               "Kennfelder optimieren")
    k9.add_argument("--profile", default="balanced",
                    choices=["balanced", "eco", "power"],
                    help="balanced=Leistung+Verbrauch+Lauf, eco=sparsam, "
                         "power=leistungsbetont")
    k9.add_argument("--strength", type=float, default=None,
                    help="0..1 (Standard: Grid-Suche wählt automatisch)")
    k9.add_argument("--write", action="store_true",
                    help="ins Steuergerät schreiben (mit Verifikation)")
    k9.set_defaults(fn=cmd_kf_autotune)

    return p


def cmd_gui(args: argparse.Namespace) -> int:
    from .gui import main as gui_main
    extra = ["--port", str(args.port), "--host", args.host]
    if getattr(args, "sim", False):
        extra += ["--sim", "--sim-port", str(args.sim_port)]
    if args.backend and args.backend != DEFAULT_URL:
        extra += ["--backend", args.backend]
    if args.verbose:
        extra.append("--verbose")
    return gui_main(extra)


def cmd_simulate(args: argparse.Namespace) -> int:
    from ..backend.simulator import start_simulator as start
    srv = start(args.host, args.port)
    print(f"Simulator auf tcp://{args.host}:{args.port} – Strg+C beendet.")
    print("Verbinden mit:  openvci doctor --sim")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nSimulator beendet.")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    setup_logging(verbose=args.verbose, log_file=args.log)
    rc: int = args.fn(args)
    return rc


if __name__ == "__main__":
    sys.exit(main())
