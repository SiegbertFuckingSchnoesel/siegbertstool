#!/usr/bin/env python3
"""
build_diag_pack.py - Diagnose-Paket: Busse, Adressen, Topologie,
Grundeinstell-Routinen, Codier- und Security-Verfahren, Werkzeugstack.

    python build_diag_pack.py --out ./diag_pack
    python build_diag_pack.py --out ./diag_pack --offline     # nur Katalogtabellen
"""
import argparse, csv, io, json, re, shutil, urllib.request, zipfile
from datetime import datetime, timezone
from pathlib import Path

UA = "diag-pack/1.0 (local research)"
REPOS = {
    "opendbc":      "https://codeload.github.com/commaai/opendbc/zip/refs/heads/master",
    "udsoncan":     "https://codeload.github.com/pylessard/python-udsoncan/zip/refs/heads/master",
    "odxtools":     "https://codeload.github.com/mercedes-benz/odxtools/zip/refs/heads/main",
    "can-isotp":    "https://codeload.github.com/pylessard/python-can-isotp/zip/refs/heads/v2.x",
    "python-can":   "https://codeload.github.com/hardbyte/python-can/zip/refs/heads/main",
    "canmatrix":    "https://codeload.github.com/ebroecker/canmatrix/zip/refs/heads/master",
    "doipclient":   "https://codeload.github.com/jacobschaer/python-doipclient/zip/refs/heads/main",
}

BASIC = [
 ("DPF-Notregeneration", "0x31 RoutineControl start", "RID herstellerspezifisch", "Motor >70 C, Tank >1/4, Schalthebel P, Haube zu", "20-45 min", "ja, 0x27 L1", "Abbruch bei Kuehlmittel <60 C oder Fahrpedal"),
 ("Drosselklappen-Adaption", "0x31 / 0x2E", "RID bzw. DID Adaptionswerte", "Zuendung ein, Motor aus, 30 s warten", "1-3 min", "nein", "Lernwerte vorher sichern"),
 ("Lenkwinkel-Nullage", "0x31 / 0x2E", "SAS-DID", "Geradeausstellung, <0,5 Grad, Fahrzeug steht", "1 min", "ja, 0x27 L1", "Reihenfolge: SAS vor Spur/ESP"),
 ("Getriebe-Adaption", "0x31", "RID Reset Lernwerte", "Getriebeoel >60 C, P, Motor laeuft", "2-5 min", "ja, 0x27 L1-L3", "Adaptionsfahrt danach zwingend"),
 ("Fahrwerks-Nullage", "0x31 / 0x2E", "RID Hoehensensor", "Fahrzeug eben, unbeladen, Reifendruck korrekt", "5-10 min", "ja", "Luftfeder: vorher Druckablass"),
 ("Batterie-Registrierung", "0x2E WriteDataByIdentifier", "DID Batterie-Typ/Seriennr.", "Neue Batterie verbaut, gleiche Kapazitaet", "1 min", "ja", "Ohne Registrierung Ladebilanz falsch"),
 ("Injektor-Kodierung", "0x2E", "DID Injektor-Code (IMA/IQA)", "Zylinderreihenfolge, Motor kalt", "10-20 min", "ja, 0x27 L1", "Codes aus dem Bauteil, nicht raten"),
 ("AGR-Adaption", "0x31", "RID", "Motor betriebswarm", "2 min", "ja", "Bei verrusstem AGR vorher reinigen"),
 ("Raildruck-Abgleich", "0x31", "RID", "Druckaufbau, kein Leck", "5 min", "ja", "Hochdruckseite drucklos schalten"),
 ("EPB-Wartungsmodus", "0x31 / 0x10 Session", "RID Belagwechsel", "Feststellbremse loesen, P", "1 min", "ja", "Nach Wechsel Modus zwingend zuruecksetzen"),
 ("SAS-Kalibrierung", "0x31", "RID", "identisch Lenkwinkel-Nullage", "1 min", "ja", "Fehlerspeicher danach loeschen"),
 ("Drosselklappe Grundeinstellung (KWP)", "0x31 / 0x30", "KWP-Block 060/098", "KWP2000-Fahrzeuge, Zuendung ein", "1 min", "oft nein", "Nur bei KWP, nicht bei UDS"),
]

TOOLS = [
 ("SAE J2534-1/-2", "PassThru-API", "Standard", "hardwaregebunden, herstellerzertifiziert", "Flash und Diagnose ueber Hersteller-Reprogrammiersoftware"),
 ("ISO 22900-2 (D-PDU API)", "Diagnose-API", "Standard", "modulare VCI-Kapselung", "Herstellerunabhaengiger Zugriff auf MCD-3D-Server"),
 ("ISO 22900-3 (ODX/PDX)", "Diagnosebeschreibung", "Standard", "XML, versioniert 2.0.1/2.2.0", "Adressen, DIDs, Routinen, SecurityAccess formal beschrieben"),
 ("ISO 13209 (OTX)", "Testablauf", "Standard", "sequenzielle Ablaufbeschreibung", "Grundeinstell-Ablaeufe maschinenlesbar"),
 ("ISO 14229 (UDS)", "Diagnoseprotokoll", "Standard", "0x10/0x22/0x27/0x2E/0x31/0x3E", "Sessions, Lesen, Security, Schreiben, Routinen"),
 ("ISO 13400 (DoIP)", "Transport over IP", "Standard", "TLS, logische Adressen", "Ethernet-Diagnose, Activation Line"),
 ("ISO 11898 / 17987 / 17458", "Busphysik", "Standard", "CAN / LIN / FlexRay", "Topologie und Arbitrierung"),
 ("AUTOSAR SecOC / SHE", "Absicherung", "Standard", "CMAC/AES-128, Freshness-Value", "Nachrichtenauthentifizierung im Fahrbetrieb"),
 ("ISO 17978 (SOVD)", "Service-API", "Standard", "HTTP/REST ueber Fahrzeug-API", "Nachfolger der klassischen Diagnose, ab 2025 relevant"),
 ("udsoncan", "Python-Bibliothek", "offen, MIT", "UDS-Client mit 0x27-Hooks", "Sessions, Routinen, SecurityAccess selbst verdrahten"),
 ("python-can / can-isotp", "Python-Bibliothek", "offen, MIT", "Busanbindung + ISO-TP", "Rohverkehr und Transport"),
 ("odxtools", "Python-Bibliothek", "offen, MIT", "PDX-Parser", "ODX in Tabellen ueberfuehren"),
 ("canmatrix / cantools", "Werkzeug", "offen", "DBC/ARXML-Konvertierung und -Validierung", "Matrixpflege"),
 ("python-doipclient", "Python-Bibliothek", "offen, MIT", "DoIP-Client", "Ethernet-Diagnose testen"),
 ("ODIS / ISTA / XENTRY / Techstream", "Herstellersoftware", "gebunden", "proprietaer, VIN-gebunden", "Codierung, Grundeinstellung, Flash"),
 ("VCDS / FORScan / CANoe / PCAN-Explorer", "Drittanbieter", "gebunden", "Labeldateien, Matriximport", "Messwerte, Codierung, Botschaftsanalyse"),
]

CODING = [
 ("Long Coding", "Byte/Bit-Vektor ueber 0x2E", "VAG u.a.", "vorher vollstaendigen Block sichern", "CRC16 ueber Codierblock, teils XOR-Maske"),
 ("Variantencodierung", "Indexwahl je Steuergeraet", "Hersteller-ETK", "Variante an Teileumfang gebunden", "Pruefsumme im Datensatz"),
 ("SCN-Codierung", "Online-Signatur", "Mercedes/VAG", "Serverabgleich, Fahrzeug online", "Signatur statt lokaler Rechnung"),
 ("Fahrzeugauftrag / FA-FP", "Ausstattungsliste", "BMW", "FA aus VIN ableitbar", "FA-Codierung + Pruefsumme"),
 ("SFD / SFD2", "Freischalt-Token", "VAG ab MQB", "Token je Steuergeraet, online", "Krypto-Signatur, zeitlich begrenzt"),
 ("FSC", "Freischaltcode", "BMW", "Lizenzdatei je Funktion", "RSA-Signatur"),
 ("Komponentenschutz", "Pairing Fahrzeug<->SG", "VAG/Mercedes/BMW", "SG aus Fremdfahrzeug sonst tot", "AES-basiertes Pairing, Online-Abfrage"),
 ("VIN-Schreiben", "0x2E DID VIN", "alle", "nur bei Tausch-SG", "Pruefsumme + teils SecurityAccess"),
]

SECURITY = [
 ("UDS SecurityAccess 0x27", "Seed-Key", "Level 1-0x7F, ungerade=Seed, gerade=Key", "Seed anfordern, Key berechnen, senden", "Fehlversuche: Timeout, NRC 0x36/0x37"),
 ("KWP2000 0x27", "Seed-Key", "aeltere Fahrzeuge", "identisches Prinzip, andere Level", "oft fester Seed"),
 ("Fester Seed / XOR", "trivial", "Fahrzeuge vor 2010", "Key = f(Seed), linear", "in freien Rechnern dokumentiert"),
 ("SA2-Verfahren", "Seed-Key mit Zeitbezug", "neuere Plattformen", "Seed + Zaehler + Tabelle", "Tabelle pro Steuergeraet noetig"),
 ("DoIP TLS", "Transportverschluesselung", "Ethernet-Diagnose", "Zertifikatstausch vor Diagnose", "ISO 13400-3, Mutual TLS"),
 ("SecOC", "Nachrichten-Auth", "Fahrbetrieb", "CMAC ueber Payload + Freshness", "Diagnose kann SecOC umgehen"),
 ("Pruefsummen-Korrektur", "Blockpruefsumme", "Flash/Tuning", "CRC16/CRC32 oder herstellerspezifisch", "ohne Korrektur startet SG nicht"),
]

STANDARDS = [
 ("ISO 14229-1", "UDS Anwendungsprotokoll", "kostenpflichtig", "Kern jeder Diagnoseimplementierung"),
 ("ISO 13400-2/-3", "DoIP Transport + TLS", "kostenpflichtig", "Ethernet-Diagnose"),
 ("ISO 22900-2/-3", "D-PDU API / ODX", "kostenpflichtig", "Schnittstelle und Beschreibungsformat"),
 ("ISO 13209-2", "OTX Core", "kostenpflichtig", "Ablaufbeschreibung"),
 ("ISO 17978", "SOVD", "kostenpflichtig", "Service-API"),
 ("ISO 15765-2", "ISO-TP", "kostenpflichtig", "Segmentierung, frei nachimplementiert"),
 ("SAE J2534-1/-2", "PassThru", "kostenpflichtig", "Reprogrammierung nach US-Recht"),
 ("ASAM MCD-2 D / MCD-3 D", "ODX / D-Server", "frei nach Registrierung", "Standarddokumente auf asam.net"),
]


def log(m):
    print(f"[{datetime.now():%H:%M:%S}] {m}", flush=True)


def wcsv(path, header, rows):
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)
    log(f"{path.name}: {len(rows)}")


def static_tables(work):
    wcsv(work / "csv" / "basic_settings.csv",
         ["routine", "uds_service", "identifier", "preconditions", "duration", "security_access", "notes"], BASIC)
    wcsv(work / "csv" / "diag_tools.csv",
         ["name", "kind", "status", "mechanism", "purpose"], TOOLS)
    wcsv(work / "csv" / "coding_schemes.csv",
         ["scheme", "mechanism", "scope", "prerequisite", "integrity"], CODING)
    wcsv(work / "csv" / "security_access.csv",
         ["family", "type", "levels", "procedure", "pitfalls"], SECURITY)
    wcsv(work / "csv" / "standards.csv",
         ["id", "title", "availability", "relevance"], STANDARDS)
    wcsv(work / "csv" / "ecu_addressing.csv",
         ["protocol", "physical", "functional", "notes"],
         [("UDS on CAN", "11- oder 29-Bit, sg-spezifisch", "0x7DF bzw. Funktions-ID", "Adressen je Fahrzeug aus ODX oder Matrix"),
          ("KWP2000", "11-Bit, sg-spezifisch", "0x7DF", "Fahrzeuge vor ca. 2008"),
          ("DoIP", "logische Adresse 16 Bit", "Funktionsadresse", "TLS-Handshake vor Diagnose"),
          ("CAN-IDs (Fahrbetrieb)", "aus DBC-Matrix", "-", "Sender/Empfaenger je Botschaft siehe can_messages")])


def fetch_repos(work):
    raw = work / "raw" / "stacks"
    raw.mkdir(parents=True, exist_ok=True)
    for name, url in REPOS.items():
        dst = raw / f"{name}.zip"
        if dst.exists():
            continue
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=180) as r, open(dst, "wb") as f:
                shutil.copyfileobj(r, f)
            with zipfile.ZipFile(dst) as z:
                z.extractall(raw / name)
            log(f"ok {name}")
        except Exception as e:
            log(f"fehler {name}: {e}")
    (work / "requirements-diag.txt").write_text(
        "udsoncan\nodxtools\ncan-isotp\npython-can\ncantools\ncanmatrix\npython-doipclient\n", "utf-8")


DBC_BO = re.compile(r"^BO_ (\d+) (\S+): (\d+) (\S+)")
# DBC-Signalzeile: SG_ name [Mx] : start|len@order(sign) (scale,offset) [min|max] "unit" receivers
DBC_SG = re.compile(r"^\s+SG_ (\S+)\s*(?:[Mm][01]?\s*)?:\s+(\d+)\|(\d+)@([01])([+-]) \(([^,]+),([^)]+)\) "
                    r"\[([^|]*)\|([^]]*)\] \"([^\"]*)\" (.*)$")
CK = re.compile(r"(?i)(crc|chk|checksum|csum)")
CT = re.compile(r"(?i)(alive|cnt|counter|rolling|msg_cnt)")


def parse_dbc(path, brand, bus):
    msgs, sigs = [], []
    cur = None
    for line in path.read_text("utf-8", errors="replace").splitlines():
        m = DBC_BO.match(line)
        if m:
            cur = int(m.group(1))
            msgs.append([brand, bus, path.name, f"0x{cur:03X}", cur, m.group(2), m.group(3), m.group(4)])
            continue
        s = DBC_SG.match(line)
        if s and cur is not None:
            sigs.append([brand, bus, path.name, f"0x{cur:03X}", s.group(1), s.group(2), s.group(3),
                         "intel" if s.group(4) == "1" else "motorola", s.group(5),
                         s.group(6), s.group(7), s.group(8), s.group(9), s.group(10),
                         "checksum" if CK.search(s.group(1)) else ("counter" if CT.search(s.group(1)) else ""),
                         s.group(11).strip()])
    return msgs, sigs


def extract_dbc(work):
    stacks = work / "raw" / "stacks"
    dbc_root = stacks / "opendbc" / "opendbc" / "dbc"
    if not dbc_root.exists():
        # Zip entpackt nach opendbc-<branch>/ — nur opendbc suchen, keine Testfixtures
        for p in sorted(stacks.glob("opendbc/**/dbc")):
            if p.is_dir():
                dbc_root = p
                break
    if not dbc_root.exists():
        log("keine opendbc-DBC-Quelle gefunden")
        return
    keep = work / "dbc"
    keep.mkdir(exist_ok=True)
    all_m, all_s, nodes = [], [], {}
    for dbc in sorted(dbc_root.rglob("*.dbc")):
        stem = dbc.stem
        brand = stem.split("_")[0]
        bus = stem.split("_")[-1] if "_" in stem else "unknown"
        shutil.copy(dbc, keep / dbc.name)
        m, s = parse_dbc(dbc, brand, bus)
        all_m += m
        all_s += s
        for row in m:
            nodes.setdefault((brand, bus, row[7]), 0)
            nodes[(brand, bus, row[7])] += 1
    wcsv(work / "csv" / "can_messages.csv",
         ["brand", "bus", "file", "msg_id", "msg_id_dec", "msg_name", "dlc", "sender"], all_m)
    wcsv(work / "csv" / "can_signals.csv",
         ["brand", "bus", "file", "msg_id", "signal", "start_bit", "length", "byte_order",
          "sign", "scale", "offset", "min", "max", "unit", "role", "receivers"], all_s)
    wcsv(work / "csv" / "bus_topology.csv", ["brand", "bus", "node", "msg_count"],
         [[b, bu, n, c] for (b, bu, n), c in sorted(nodes.items())])
    wcsv(work / "csv" / "checksum_signals.csv", ["brand", "bus", "msg_id", "signal", "role"],
         [[r[0], r[1], r[3], r[4], r[14]] for r in all_s if r[14]])


def extract_odx_rel(work):
    """PDX in relationale Tabellen: ECUs mit Diagnoseadressen, Services mit SID,
    DIDs, Routinen, SecurityAccess. Abgleich der Diagnose-IDs gegen
    can_messages.csv (Fahrbetriebsbusse) — Treffer = Adresskonflikt."""
    try:
        import odxtools
    except ImportError:
        log("odxtools fehlt — relationale ODX-Extraktion uebersprungen (pip install --user odxtools)")
        return
    odx_dir = work / "odx"
    pdxs = sorted(odx_dir.glob("*.pdx")) if odx_dir.exists() else []
    if not pdxs:
        log("keine PDX-Dateien — relationale ODX-Extraktion uebersprungen")
        return
    ecus, svcs, dids, rts, secs = [], [], [], [], []
    for pdx in pdxs:
        try:
            db = odxtools.load_pdx_file(str(pdx))
        except Exception as e:
            log(f"pdx-fehler {pdx.name}: {e}")
            continue
        for cnt in db.diag_layer_containers:
            for l in cnt.diag_layers:
                ids = {}
                for key, meth in (("recv", "get_can_receive_id"), ("send", "get_can_send_id"),
                                  ("func", "get_can_func_req_id")):
                    try:
                        v = getattr(l, meth)()
                        if isinstance(v, int):
                            ids[key] = v
                    except Exception:
                        pass
                ecus.append([pdx.name, cnt.short_name, l.short_name, type(l).__name__,
                             f"0x{ids['recv']:03X}" if "recv" in ids else "", ids.get("recv", ""),
                             f"0x{ids['send']:03X}" if "send" in ids else "", ids.get("send", ""),
                             f"0x{ids['func']:03X}" if "func" in ids else "", ids.get("func", ""),
                             "; ".join(sc.short_name for sc in (getattr(l, "state_charts", None) or []))])
                for s in (getattr(l, "services", None) or []):
                    sem = getattr(s, "semantic", None)
                    sem = str(sem) if sem is not None else ""
                    addr = getattr(s, "addressing", None)
                    addr = getattr(addr, "name", None) or (str(addr) if addr else "")
                    params = list(getattr(getattr(s, "request", None), "parameters", []) or [])
                    sid, extra = None, {}
                    for p in params:
                        cv = getattr(p, "coded_value", None)
                        if isinstance(cv, int):
                            if (getattr(p, "byte_position", 0) or 0) == 0 and sid is None:
                                sid = cv
                            elif (getattr(p, "byte_position", 0) or 0) >= 1:
                                extra.setdefault(p.short_name.lower(), cv)
                        else:
                            pdv = getattr(p, "physical_default_value", None)
                            if isinstance(pdv, int) and (getattr(p, "byte_position", 0) or 0) >= 1:
                                extra.setdefault(p.short_name.lower(), pdv)
                    svcs.append([pdx.name, l.short_name, s.short_name, sem, addr,
                                 f"0x{sid:02X}" if sid is not None else "",
                                 sid if sid is not None else "",
                                 len(params),
                                 len(getattr(s, "positive_responses", None) or []),
                                 len(getattr(s, "negative_responses", None) or [])])
                    if sid in (0x22, 0x2E):   # Read/WriteDataByIdentifier
                        for k, v in extra.items():
                            dids.append([pdx.name, l.short_name, s.short_name,
                                         "read" if sid == 0x22 else "write",
                                         f"0x{v:04X}", v, k])
                    if sid == 0x31 or sem.upper() == "ROUTINE":
                        rid = extra.get("routine-id") or extra.get("routine_id") \
                            or extra.get("rid") or extra.get("id")
                        rts.append([pdx.name, l.short_name, s.short_name,
                                    f"0x{rid:04X}" if rid is not None else "",
                                    rid if rid is not None else "", sem])
                    if sid == 0x27 or "SECURITY" in sem.upper():
                        lvl = extra.get("level") or extra.get("id")
                        role = ""
                        if sid == 0x27 and lvl is not None:
                            role = "seed" if lvl % 2 == 1 else "key"
                        secs.append([pdx.name, l.short_name, s.short_name,
                                     lvl if lvl is not None else "", role, sem])
    wcsv(work / "csv" / "odx_ecus.csv",
         ["source_pdx", "container", "ecu", "layer_type", "recv_id_hex", "recv_id",
          "send_id_hex", "send_id", "func_req_id_hex", "func_req_id", "state_charts"], ecus)
    wcsv(work / "csv" / "odx_services.csv",
         ["source_pdx", "ecu", "service", "semantic", "addressing", "sid_hex", "sid",
          "n_req_params", "n_pos_resp", "n_neg_resp"], svcs)
    wcsv(work / "csv" / "odx_dids.csv",
         ["source_pdx", "ecu", "service", "direction", "did_hex", "did", "param"], dids)
    wcsv(work / "csv" / "odx_routines.csv",
         ["source_pdx", "ecu", "service", "routine_id_hex", "routine_id", "semantic"], rts)
    wcsv(work / "csv" / "odx_security.csv",
         ["source_pdx", "ecu", "service", "level", "role", "semantic"], secs)
    conf = []
    msg_ids = {}
    cm = work / "csv" / "can_messages.csv"
    if cm.exists():
        with open(cm, encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                mid = (r.get("msg_id_dec") or "").strip()
                if mid.isdigit():
                    msg_ids.setdefault(int(mid), []).append(r)
    for e in ecus:
        for art, hexcol, decol in (("request", 4, 5), ("response", 6, 7), ("functional", 8, 9)):
            dec = str(e[decol]).strip()
            if dec.isdigit() and int(dec) in msg_ids:
                for m in msg_ids[int(dec)]:
                    conf.append([e[0], e[2], art, e[hexcol], int(dec),
                                m.get("brand", ""), m.get("bus", ""), m.get("msg_id", ""),
                                m.get("msg_name", ""), m.get("file", "")])
    wcsv(work / "csv" / "odx_address_conflicts.csv",
         ["source_pdx", "ecu", "art", "diag_id_hex", "diag_id", "dbc_brand", "dbc_bus",
          "dbc_msg_id_hex", "dbc_msg_name", "dbc_source_file"], conf)
    log(f"odx-relational: {len(ecus)} ECU-Layer, {len(svcs)} Services, {len(dids)} DIDs, "
        f"{len(rts)} Routinen, {len(secs)} SecurityAccess, {len(conf)} Adresskonflikte")


def extract_odx(work):
    root = work / "raw" / "stacks" / "odxtools"
    found = list(root.rglob("*.pdx")) + list(root.rglob("*.odx-d")) if root.exists() else []
    keep = work / "odx"
    keep.mkdir(exist_ok=True)
    rows = []
    for p in found:
        shutil.copy(p, keep / p.name)
        rows.append([p.name, p.suffix.lstrip("."), p.stat().st_size, "Beispiel", "odxtools-Repo"])
    wcsv(work / "csv" / "odx_documents.csv", ["file", "type", "size", "role", "origin"], rows)


def search_terms(work):
    terms = [
        "ODIS Service", "ODIS Engineering", "ELSA", "erWin offline", "VCDS label files",
        "BMW ISTA-D", "BMW E-Sys", "BMW NCS Expert", "BMW EDIABAS", "ISTA-P",
        "XENTRY", "Vediamo", "Mercedes CBF", "DAS Xentry",
        "Techstream", "GTS Toyota", "Consult III", "HDS Honda",
        "FORScan", "IDS Ford", "GDS2", "TECH2",
        "CANoe", "CANalyzer", "PCAN-Explorer", "DiagRA", "Softing D-PDU",
        "DBC matrix", "CAN matrix", "ARXML", "FIBEX", "ODX PDX", "OTX",
        "seed key calculator", "SA2 seed key", "checksum correction", "WinOLS",
        "SGID", "Fahrzeugauftrag", "FA FP", "SFD token", "component protection",
        "DoIP", "SOVD", "SecOC", "J2534 PassThru",
    ]
    (work / "diag_search_terms.txt").write_text("\n".join(terms), "utf-8")
    log(f"Suchbegriffe: {len(terms)}")


README = """# Diagnose-Paket

## Tabellen
| Datei | Inhalt |
|---|---|
| basic_settings.csv | Grundeinstell-Routinen als Klassen: Dienst, Kennung, Vorbedingungen, Dauer, SecurityAccess |
| can_messages.csv | CAN-Botschaften mit ID, Name, DLC, Sender |
| can_signals.csv | Signale mit Bitlage, Skalierung, Einheit, Empfaengern |
| bus_topology.csv | Knoten je Bus und Marke mit Botschaftsanzahl |
| checksum_signals.csv | Zaehler- und Pruefsummensignale |
| odx_ecus.csv | ECU-Layer mit Diagnoseadressen (Request/Response/Functional) und State Charts |
| odx_services.csv | Diagnoseservices je ECU mit SID, Semantic, Adressing, Antwortzahlen |
| odx_dids.csv | Data Identifier (0x22/0x2E) je ECU und Service |
| odx_routines.csv | Routinen (0x31 bzw. Semantic ROUTINE) |
| odx_security.csv | SecurityAccess-Level (0x27, Seed/Key-Rolle) |
| odx_address_conflicts.csv | Kollisionen Diagnose-ID gegen DBC-Fahrbetriebs-ID |
| ecu_addressing.csv | Adressierungsarten je Protokoll |
| coding_schemes.csv | Codierverfahren mit Vorbedingung und Integritaetspruefung |
| security_access.csv | Seed-Key-Familien, Level, Fallstricke |
| diag_tools.csv | Werkzeug- und Bibliotheksstack |
| standards.csv | Normen mit Verfuegbarkeit |
| odx_documents.csv | ODX/PDX-Beispiele |

## Vorgehen
1. Matrix aus `dbc/` mit cantools laden, Botschafts- und Signalbezug herstellen.
2. Adresse und Bus aus `can_messages.csv` gegen `bus_topology.csv` pruefen.
3. Routine aus `basic_settings.csv` waehlen, Vorbedingungen abarbeiten.
4. SecurityAccess-Familie aus `security_access.csv` bestimmen, Key erzeugen.
5. Codierung sichern, aendern, Pruefsumme korrigieren, Rueckschreiben.
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="./diag_pack")
    ap.add_argument("--offline", action="store_true")
    a = ap.parse_args()
    work = Path(a.out).resolve()
    (work / "csv").mkdir(parents=True, exist_ok=True)
    static_tables(work)
    search_terms(work)
    if not a.offline:
        fetch_repos(work)
        extract_dbc(work)
        extract_odx(work)
        extract_odx_rel(work)
    (work / "README.md").write_text(README, "utf-8")
    (work / "manifest.json").write_text(json.dumps(
        {"created_utc": datetime.now(timezone.utc).isoformat(),
         "tables": [p.name for p in (work / "csv").glob("*.csv")]}, indent=2), "utf-8")
    log("fertig")


if __name__ == "__main__":
    main()