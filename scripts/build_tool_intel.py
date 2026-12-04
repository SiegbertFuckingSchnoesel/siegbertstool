#!/usr/bin/env python3
"""
build_tool_intel.py - Funktionsmatrix, Datenartefakte und RE-Methodik
fuer professionelle Diagnosesoftware; optionaler Probe-Modus fuer Installationen.

    python build_tool_intel.py --out ./diag_pack
    python build_tool_intel.py --out ./diag_pack --probe "C:/Program Files/Bosch/ESI[tronic] 2.0"
    python build_tool_intel.py --out ./diag_pack --probe /opt/odis --extract
"""
import argparse, csv, hashlib, json, os, re, shutil, sqlite3, zipfile
from datetime import datetime, timezone
from pathlib import Path

CAPS = [
 ("ODIS Service", "VAG", "OEM", "Diagnose gefuehrt", "gefuehrte Fehlersuche je Fehlercode", "ODX-Routinen + Regelwerk", "mittel"),
 ("ODIS Service", "VAG", "OEM", "Flash", "SGO/FRF-Update, SVM-Abgleich", "Online-Abgleich, Signatur", "hoch"),
 ("ODIS Engineering", "VAG", "OEM", "Codierung", "Long Coding, Varianten, Anpassungen", "Byte-Vektoren + CRC16", "hoch"),
 ("ODIS", "VAG", "OEM", "Topologie", "Busuebersicht, Gateway-Zuordnung", "Verbindungsliste im Fahrzeugdatensatz", "mittel"),
 ("ISTA-D", "BMW", "OEM", "Diagnose gefuehrt", "Ablaufplaene, Testmodule", "SGBD + Ablaufdatenbank", "hoch"),
 ("ISTA-P", "BMW", "OEM", "Flash", "I-Stufen-Update, FA-Abgleich", "psdzdata, SWE-Liste", "hoch"),
 ("ISTA", "BMW", "OEM", "Codierung", "FA/FP, CAFD schreiben", "NCD/CAFD, Pruefsumme", "hoch"),
 ("XENTRY/DAS", "Mercedes", "OEM", "Diagnose gefuehrt", "Testablaeufe, Gefuehrte Fehlersuche", "CBF/CAESAR, Varianten", "hoch"),
 ("Vediamo", "Mercedes", "OEM", "Codierung", "Variantencodierung, Steuergeraet tauschen", "CBF-Rohdaten", "sehr hoch"),
 ("XENTRY", "Mercedes", "OEM", "SCN", "Online-Codierung mit Signatur", "Serverabgleich", "hoch"),
 ("ESI[tronic] 2.0", "Bosch", "Multimarke", "Diagnose gefuehrt", "Fehlercode-Guidance, Reparaturanleitungen", "eigene DB + SIS", "mittel"),
 ("ESI[tronic]", "Bosch", "Multimarke", "Stromlaufplan", "SIS-Schaltplaene je Bauteil", "Vektor-/Bitmap-Platten", "niedrig"),
 ("ESI[tronic]", "Bosch", "Multimarke", "Reparaturzeiten", "AZT-konforme Zeiten je Arbeitsschritt", "Zeitenkatalog", "niedrig"),
 ("ESI[tronic]", "Bosch", "Multimarke", "Drehmomente", "Anzugsdaten je Schraube", "Datenbank", "niedrig"),
 ("Mega Macs", "Gutmann", "Multimarke", "Messwerte", "Live-Werte, Oszilloskop", "VCI-Protokoll", "mittel"),
 ("Mega Macs", "Gutmann", "Multimarke", "ADAS", "Kalibrierung Fahrerassistenz", "Zieltafel-Ablaeufe", "hoch"),
 ("X431 / PAD", "Launch", "Multimarke", "Grundeinstellung", "Adaptionen, Servicefunktionen", "herstellerspezifische Routinen", "mittel"),
 ("X431 / PAD", "Launch", "Multimarke", "Schluessel", "Wegfahrsperre, Schluesselanlernen", "PIN-/Seed-Daten", "hoch"),
 ("MaxiSys", "Autel", "Multimarke", "HV", "Hochvolt-Freischaltung, Isolation", "Ablaufdaten", "hoch"),
 ("Techstream", "Toyota", "OEM", "Diagnose gefuehrt", "Datenlisten, Aktivtests", "Datenbank + MVCI", "mittel"),
 ("VCDS", "Ross-Tech", "Drittanbieter", "Labeldateien", "Messwertbloecke, Codierhinweise", ".lbl/.clb Textdateien", "niedrig"),
 ("Alle", "-", "generisch", "Bericht", "Diagnoseprotokoll, Kundenausgabe", "Template + PDF", "niedrig"),
 ("Alle", "-", "generisch", "VIN-Ident", "Fahrzeugidentifikation, FA-Ableitung", "VIN-Decoder", "niedrig"),
]

ARTIFACTS = [
 ("ESI[tronic]", "SQL-Server-Express-Datenbank (.mdf/.ldf)", "SQL", "sqlcmd -S .\\SQLEXPRESS -Q \"SELECT name FROM sys.databases\""),
 ("ESI[tronic]", "Paket-/Inhaltsdateien (.esi, .zip)", "Archiv", "unzip -l, 7z l, strings"),
 ("ESI[tronic]", "CEF-Browser-Resources (resources.pak, locales)", "Chromium", "pak entpacken, DevTools via --remote-debugging-port"),
 ("ESI[tronic]", "Lizenz-Container (Sentinel/CodeMeter)", "Dongle", "hasplm, CodeMeter WebAdmin, cmu"),
 ("Gutmann", "SQLite-Datenbanken (*.db, *.sqlite)", "SQLite", "sqlite3 file.db '.schema'"),
 ("Gutmann", "VCI-Firmware (*.bin, *.hex)", "Firmware", "binwalk -e, strings -el"),
 ("Launch", "Android-APK + JAR (dexbib, lib*.so)", "Java/Android", "apktool d, jadx, cfr, unzip classes.jar"),
 ("Launch", "SQLite-Inhaltsdatenbanken", "SQLite", "sqlite3 '.dump'"),
 ("Autel", "Android-App + verschluesselte Datenpakete", "Android", "jadx, Frida-Hooks, strings"),
 ("ODIS", "Java-OSGi-Bundles (*.jar)", "Java", "unzip, cfr --outputdir out x.jar"),
 ("ODIS", "ODX/PDX-Fahrzeugbeschreibungen", "XML", "odxtools list, xmlstarlet"),
 ("ODIS", "Postgres-Embedded-Datenverzeichnis", "SQL", "pg_dump, pg_ctl status"),
 ("ISTA", ".NET-Assemblies (*.dll, *.exe, .NET-Core)", "Managed", "dnSpy/ILSpy, monodis, strings"),
 ("ISTA", "SQL Server Compact (*.sdf)", "SQL", "CompactView, sqlce-Treiber"),
 ("ISTA", "psdzdata (SWE/ODX/BLP)", "XML/Binaer", "odxtools, Verzeichnisbaum, SWE-Liste"),
 ("EDIABAS", "SGBD-Bytecode (*.prg, *.grp)", "Bytecode", "Tool32, NCS Dummy, strings, Disassembler"),
 ("XENTRY", "CBF/CAESAR-Variantendateien", "Binaer", "Vediamo, cbf-Parser, Hexdump + Diff"),
 ("VCDS", "Labeldateien (.lbl, .clb)", "Text", "Editor, Regex-Extraktion der Blockdefinitionen"),
 ("Alle", "Diagnoseprotokolle (.xml, .log)", "Text", "grep auf 0x27, 0x2E, 0x31"),
]

METHODS = [
 ("SQLite", "Schema und Inhalt", "sqlite3 db '.schema'; sqlite3 db 'SELECT name FROM sqlite_master'; .dump"),
 ("SQL Server", "Tabellen und Sichten", "sqlcmd -Q \"SELECT TABLE_NAME FROM INFORMATION_SCHEMA.TABLES\""),
 ("SQL Server Compact", "lesen", "CompactView, LINQPad mit SqlCe-Provider"),
 (".NET", "Decompile", "dnSpy oeffnen, nach SecurityAccess/Seed/Checksum suchen, IL lesen"),
 ("Java", "Decompile", "unzip jar, cfr --outputdir out, nach 0x27-Konstanten greppen"),
 ("Android", "Decompile", "jadx -d out app.apk, native Libs mit Ghidra"),
 ("CEF/Chromium", "Inhalt und API", "DevTools-Port oeffnen, Netzwerk-Mitschnitt, resources.pak entpacken"),
 ("ODX/PDX", "strukturiert lesen", "odxtools list -d file.pdx, DID/Routine/SecurityAccess-Tabellen"),
 ("SGBD (.prg)", "Bytecode", "Tool32 Job-Liste, NCS Dummy fuer Codier-Tabellen, strings fuer Jobnamen"),
 ("CBF", "Varianten", "Vediamo oeffnen, Codierbausteine exportieren, Hex-Diff zwischen Varianten"),
 ("Protokoll", "mitschneiden", "USBPcap + Wireshark, SocketCAN + candump, tshark -i eth0 -f 'tcp port 13400'"),
 ("Seed-Key", "Algorithmus", "0x27-Paare sammeln, Tabelle bauen, Muster pruefen (linear, XOR, SA2, Zeitbezug)"),
 ("Pruefsumme", "Verfahren", "Codierblock vor/nach Aenderung diffen, CRC16/CRC32-Varianten gegenpruefen"),
 ("Flash", "Ablauf", "Sitzung 0x10 0x02, 0x34/0x36/0x37, Pruefsumme und Signatur beobachten"),
 ("Lizenz", "Bindung", "Dongle-Typ bestimmen, Abfrage im Trace identifizieren, Verhalten ohne Dongle testen"),
]

CHECKLIST = """# RE-Checkliste

1. Installation inventarisieren (probe-Modus), Hashes festhalten.
2. Datenbanken zuerst: Schemata dumpen, Tabellen mit Fahrzeugbezug identifizieren.
3. Beschreibungsdaten (ODX/PDX/CBF/SGBD) getrennt behandeln - sie enthalten Adressen, DIDs, Routinen.
4. Managed Code decompilieren, nach Dienstkonstanten greppen: 0x10, 0x22, 0x27, 0x2E, 0x31, 0x34.
5. Seed-Key-Paare sammeln (mind. 20 je Level), Muster klassifizieren.
6. Pruefsummenverfahren durch Vorher/Nachher-Diff bestimmen.
7. Protokoll mitschneiden, mit Wireshark/candump in Botschaften zerlegen.
8. Ergebnisse gegen DBC/ODX verifizieren, nicht gegen Vermutungen.
9. Jeden Fund mit Datei, Hash, Zeile/Offset und Datum protokollieren.
10. Aenderungen immer auf einer Kopie, Originalinstallation unangetastet lassen.
"""


def log(m):
    print(f"[{datetime.now():%H:%M:%S}] {m}", flush=True)


def wcsv(path, header, rows):
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


SIGS = [
 (b"SQLite format 3\x00", "sqlite"), (b"MZ", "pe"), (b"PK\x03\x04", "zip"),
 (b"%PDF", "pdf"), (b"\xd0\xcf\x11\xe0", "ole"), (b"\xca\xfe\xba\xbe", "java-class"),
 (b"\x7fELF", "elf"), (b"\x1f\x8b", "gzip"), (b"7z\xbc\xaf\x27\x1c", "7z"),
]
EXT = {".db": "sqlite", ".sqlite": "sqlite", ".sdf": "sqlce", ".mdf": "sqlserver",
       ".jar": "java-archive", ".apk": "android", ".dll": "managed?", ".exe": "pe",
       ".pdx": "odx", ".odx-d": "odx", ".cbf": "cbf", ".prg": "sgdb", ".grp": "sgdb",
       ".lbl": "label", ".clb": "label", ".dbc": "dbc", ".arxml": "arxml"}


def classify(p):
    try:
        with open(p, "rb") as f:
            head = f.read(8)
    except Exception:
        return "unreadable"
    for sig, kind in SIGS:
        if head.startswith(sig):
            return kind
    return EXT.get(p.suffix.lower(), "sonstig")


def strings_of(p, limit=4000):
    try:
        data = p.read_bytes()[: 24 * 1024 * 1024]
    except Exception:
        return []
    out = re.findall(rb"[\x20-\x7e]{6,120}", data)
    out += [m.decode("utf-16-le", "ignore").encode() for m in
            re.findall(rb"(?:[\x20-\x7e]\x00){6,80}", data)]
    seen, res = set(), []
    for s in out:
        t = s.decode("utf-8", "replace").strip()
        if t and t not in seen:
            seen.add(t)
            res.append(t)
        if len(res) >= limit:
            break
    return res


def probe(work, roots, extract):
    inv = work / "probe" / "artifact_inventory.csv"
    schemas = work / "probe" / "schemas"
    strings_dir = work / "probe" / "strings"
    schemas.mkdir(parents=True, exist_ok=True)
    strings_dir.mkdir(parents=True, exist_ok=True)
    rows, counts, dbs = [], {}, []
    for root in roots:
        rp = Path(root).resolve()
        if not rp.exists():
            log(f"pfad fehlt: {rp}")
            continue
        for p in rp.rglob("*"):
            if not p.is_file() or p.stat().st_size > 2 * 1024**3:
                continue
            kind = classify(p)
            counts[kind] = counts.get(kind, 0) + 1
            rows.append([str(p.relative_to(rp)), p.suffix.lower(), kind, p.stat().st_size,
                         hashlib.sha256(p.read_bytes()).hexdigest()[:32],
                         datetime.fromtimestamp(p.stat().st_mtime).isoformat()])
            if kind == "sqlite":
                dbs.append(p)
            if kind in ("pe", "managed?", "sgdb", "cbf", "odx"):
                st = strings_of(p)
                if st:
                    (strings_dir / (p.name + ".txt")).write_text("\n".join(st), "utf-8")
    wcsv(inv, ["rel_path", "ext", "kind", "size", "sha256_32", "mtime"], rows)

    schema_notes = []
    for db in dbs[:200]:
        try:
            con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
            ddl = "\n".join(r[0] + ";" for r in con.execute(
                "SELECT sql FROM sqlite_master WHERE sql IS NOT NULL"))
            tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")]
            lines = [f"-- {db}", f"-- Tabellen: {len(tables)}"]
            for t in tables[:400]:
                try:
                    n = con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
                    lines.append(f"-- {t}: {n} Zeilen")
                except Exception:
                    pass
            (schemas / (db.name + ".sql")).write_text(ddl + "\n" + "\n".join(lines), "utf-8")
            schema_notes.append((db.name, len(tables)))
            con.close()
        except Exception as e:
            schema_notes.append((db.name, f"fehler: {e}"))

    md = ["# Probe-Report", "", f"Stand: {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC", "",
          "## Verteilung", ""]
    md += [f"- {k}: {v}" for k, v in sorted(counts.items(), key=lambda x: -x[1])]
    md += ["", "## Datenbanken", ""]
    md += [f"- {n}: {c} Tabellen" for n, c in schema_notes] or ["- keine gefunden"]
    md += ["", "## Naechste Schritte", "", "1. Schemata in probe/schemas sichten, Fahrzeugbezug markieren.",
           "2. Strings in probe/strings nach 0x27/0x2E/Seed/CRC greppen.",
           "3. Bei Managed-Code dnSpy, bei Java cfr, bei Android jadx.",
           "4. Protokollmitschnitt parallel zum Nachbau."]
    (work / "probe" / "probe_report.md").write_text("\n".join(md), "utf-8")
    log(f"inventar: {len(rows)} Dateien, {len(dbs)} Datenbanken")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="./diag_pack")
    ap.add_argument("--probe", action="append", default=[])
    ap.add_argument("--extract", action="store_true")
    a = ap.parse_args()
    work = Path(a.out).resolve()
    (work / "csv").mkdir(parents=True, exist_ok=True)
    wcsv(work / "csv" / "tool_capabilities.csv",
         ["tool", "vendor", "class", "function", "detail", "data_source", "effort"], CAPS)
    wcsv(work / "csv" / "data_artifacts.csv", ["tool", "artifact", "kind", "access"], ARTIFACTS)
    wcsv(work / "csv" / "re_methods.csv", ["artifact", "goal", "command"], METHODS)
    (work / "re_checklist.md").write_text(CHECKLIST, "utf-8")
    if a.probe:
        probe(work, a.probe, a.extract)
    log("fertig")


if __name__ == "__main__":
    main()