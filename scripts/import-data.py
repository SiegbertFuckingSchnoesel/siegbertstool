#!/usr/bin/env python3
"""KFZ — import-data.py: gefetchte offene Datensaetze in die MariaDB (kfz) importieren.

Quellen (siehe scripts/fetch-data.sh):
  - OBDex generic.min.json   -> knowledge_docs (DTC deutsch, je Code ein Doc)
  - Wal33D *_codes.txt       -> knowledge_docs (OEM-DTC je Hersteller)
  - vehiclesdb vehicles.csv -> Tabelle ( vehicles_db ) — Modellschatz
  - KBA fz6_2024.xlsx        -> Tabellen hsn (Hersteller) + tsn (Typen) — offiziell

Laeuft auf der NAS/rpi8g mit DB-Zugang aus ~/.config/kfz/kfz.env (KFZ_DB_*).
Idempotent: INSERT IGNORE / vor Import Loeschung je Quelle.
"""
import csv
import io
import json
import os
import re
import sqlite3
import sys
import zipfile
import xml.etree.ElementTree as ET
from urllib.parse import unquote

import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ZIEL = os.path.join(HERE, "..", "knowledge", "vendor")


def env():
    d = {}
    p = os.path.expanduser("~/.config/kfz/kfz.env")
    if os.path.exists(p):
        for line in open(p, encoding="utf-8"):
            m = re.match(r"\s*([A-Z_][A-Z0-9_]*)\s*=\s*(.*)", line)
            if m:
                d[m.group(1)] = m.group(2).strip()
    return d


def db_conn():
    import pymysql  # pip install pymysql (NAS: python3 -m pip install --user pymysql)
    e = env()
    conn = pymysql.connect(
        host=e.get("KFZ_DB_HOST", "127.0.0.1"), port=int(e.get("KFZ_DB_PORT", "33007")),
        user=e.get("KFZ_DB_USER", "kfz_app"), password=e.get("KFZ_DB_PASS", ""),
        database=e.get("KFZ_DB_NAME", "kfz"), charset="utf8mb4")
    with conn.cursor() as c:  # MariaDB 11.8-Default uca1400_ai_ci gegen Spalten unicode_ci
        c.execute("SET NAMES utf8mb4 COLLATE utf8mb4_unicode_ci")
    return conn


def esc(s):
    return "'" + str(s).replace("\\", "\\\\").replace("'", "''").replace("\x00", "") + "'"


def imp_obdex(cur):
    p = os.path.join(ZIEL, "obdex", "generic.min.json")
    if not os.path.exists(p):
        print("  OBDex nicht gefetcht — uebersprungen"); return
    codes = json.load(open(p, encoding="utf-8"))
    n = 0
    cur.execute("DELETE FROM knowledge_docs WHERE category=%s", ("dtc",))  # idempotent je Quelle
    for c in codes:
        code = c.get("code");
        if not code: continue
        title_de = (c.get("title") or {}).get("de") or (c.get("title") or {}).get("en") or ""
        desc = json.dumps(c, ensure_ascii=False)[:16000]
        cur.execute(
            "INSERT INTO knowledge_docs (category, title, content, source, tags) VALUES "
            f"({esc('dtc')}, {esc(code + ' ' + title_de[:200])}, {esc(desc)}, {esc('OBDex (offen)')}, {esc(code)})")
        n += 1
    print(f"  OBDex: {n} DTC-Docs")


def imp_wal33d(cur):
    base = os.path.join(ZIEL, "wal33d")
    if not os.path.isdir(base):
        print("  Wal33D nicht gefetcht — uebersprungen"); return
    n = 0
    cur.execute("DELETE FROM knowledge_docs WHERE category=%s", ("dtc-oem",))  # idempotent je Quelle
    for f in sorted(os.listdir(base)):
        brand = f.replace("_codes.txt", "").replace(".txt", "")
        for line in open(os.path.join(base, f), encoding="utf-8", errors="replace"):
            m = re.match(r"\s*([PCBU][0-3][0-9A-F]{3}|[0-9A-F]{4,6})\s*[-:]\s*(.+)$", line.strip())
            if not m: continue
            code, text = m.group(1), m.group(2)[:400]
            cur.execute(
                "INSERT INTO knowledge_docs (category, title, content, source, tags) VALUES "
                f"({esc('dtc-oem')}, {esc(brand.upper() + ' ' + code + ' ' + text[:180])}, {esc(text)}, "
                f"{esc('Wal33D/dtc-database (' + brand + ')')}, {esc(code + ' ' + brand)})")
            n += 1
    print(f"  Wal33D: {n} OEM-DTC-Docs")


def imp_vehiclesdb(cur):
    p = os.path.join(ZIEL, "vehiclesdb", "vehicles.csv")
    if not os.path.exists(p):
        print("  vehiclesdb nicht gefetcht — uebersprungen"); return
    n = 0
    cur.execute("DELETE FROM vehicles_db")  # idempotent: Quelldatei ist einzige Wahrheit (16.442 distinct)
    def _num(v):
        v = (v or "").strip()
        return int(v) if v.isdigit() else None
    with open(p, encoding="utf-8") as fh:
        rd = csv.DictReader(fh)
        for row in rd:
            cur.execute(
                "INSERT INTO vehicles_db VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (row.get("kind"), row.get("make_slug"), row.get("make_name"), row.get("model_slug"),
                 row.get("model_name"), row.get("body_types"), row.get("countries"),
                 _num(row.get("global_popularity_decile")), row.get("lifecycle_status"),
                 row.get("year_start"), row.get("year_end")))
            n += 1
            if n % 20000 == 0: print(f"    ... {n}")
    print(f"  vehiclesdb: {n} Modelle")


def _xlsx_rows(path):
    """Minimaler XLSX-Leser (zip + sharedStrings + sheet1) — ohne Dependencies."""
    with zipfile.ZipFile(path) as z:
        shared = []
        if "xl/sharedStrings.xml" in z.namelist():
            root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
            for si in root.findall(f"{ns}si"):
                shared.append("".join(t.text or "" for t in si.iter(f"{ns}t")))
        sheet = [n for n in z.namelist() if n.startswith("xl/worksheets/sheet")][0]
        root = ET.fromstring(z.read(sheet))
        ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
        for row in root.iter(f"{ns}row"):
            out = []
            for c in row.iter(f"{ns}c"):
                v = c.find(f"{ns}v")
                t = c.get("t")
                if v is None:
                    out.append("")
                elif t == "s":
                    out.append(shared[int(v.text)])
                else:
                    out.append(unquote(v.text or ""))
            yield out


def imp_kba(cur):
    p = os.path.join(ZIEL, "kba", "fz6_2024.xlsx")
    if not os.path.exists(p):
        print("  KBA nicht gefetcht — uebersprungen"); return
    n = 0
    cur.execute("DELETE FROM kba_typen")  # idempotent je Quelle
    for row in _xlsx_rows(p):
        if len(row) < 5: continue
        if not re.match(r"^\d{3,4}$", str(row[0] or "")): continue  # Kopf-/Seitenzeilen raus
        # FZ6.1-Spalten: HSN | Herstellerklartext | TSN | Handelsname | Anzahl
        cur.execute("INSERT INTO kba_typen VALUES (%s,%s,%s,%s,%s,%s)",
                    (row[0], row[2], row[1], row[3], row[4],
                     " | ".join(row)[:2000]))
        n += 1
        if n % 20000 == 0: print(f"    ... {n}")
    print(f"  KBA: {n} Typzeilen (hsn, tsn, hersteller, handelsname, bestand)")


def imp_pack(cur):
    """vehicle_data_pack: auto-data-Spezifikationen als knowledge_docs.
    Kollaps je Titel (page_slug): Zeilen mit identischem specs_json werden zu einem
    Doc zusammengefasst, alle Provenienz-URLs landen '; '-getrennt in tags (max 255).
    Abweichende Inhalte gleicher Titel bekommen Varianten-Suffix '#n'."""
    p = os.path.join(ZIEL, "vehicle_data_pack", "csv", "specs_autodata.csv")
    if not os.path.exists(p):
        print("  Pack nicht gefetcht — uebersprungen"); return
    groups = {}
    with open(p, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            title = (r.get("page_slug", "") or "")[:80]
            content = (r.get("specs_json") or "")[:15000]
            u = (r.get("source_url") or "").strip()
            for g in groups.setdefault(title, []):
                if g[0] == content:
                    if u and u not in g[1]:
                        g[1].append(u)
                    break
            else:
                groups[title].append([content, [u] if u else []])
    cur.execute("DELETE FROM knowledge_docs WHERE category=%s", ("specs",))  # idempotent je Quelle
    n = 0
    for title, variants in sorted(groups.items()):
        for i, (content, urls) in enumerate(variants):
            tags = ""
            for u in urls:
                cand = u if not tags else tags + "; " + u
                if len(cand) > 250: break
                tags = cand
            cur.execute("INSERT INTO knowledge_docs (category, title, content, source, tags) VALUES (%s,%s,%s,%s,%s)",
                        ("specs", f"Specs {title}" if i == 0 else f"Specs {title} #{i + 1}",
                         content, "auto-data.net (privat gesammelt)", tags))
            n += 1
    print(f"  Pack/auto-data: {n} Spezifikations-Dokumente (URLs je Titel konsolidiert)")


def imp_diagpack(cur):
    """diag_pack (build_diag_pack.py): Diagnose-Katalog als knowledge_docs
    (Pruefablaeufe/Grundeinstellungen, Adressierung, Codier-/Security-Verfahren,
    Standards, Werkzeugstack) + DBC-Matrizen in can_messages/can_signals.
    Idempotent je Quelle: vor Import Loeschung je Kategorie/Tabelle."""
    base = os.path.join(ZIEL, "diag_pack", "csv")
    if not os.path.isdir(base):
        print("  diag_pack nicht gebaut — uebersprungen"); return
    kats = {
        "basic_settings.csv":  ("diag-routine",    "routine",  "diag_pack (kuratiert, Werkstatt-Wissen)"),
        "ecu_addressing.csv":  ("diag-addressing", "protocol", "diag_pack (kuratiert, Werkstatt-Wissen)"),
        "coding_schemes.csv":  ("diag-coding",     "scheme",   "diag_pack (kuratiert, Werkstatt-Wissen)"),
        "security_access.csv": ("diag-security",   "family",   "diag_pack (kuratiert, Werkstatt-Wissen)"),
        "standards.csv":       ("diag-standards",  "id",       "diag_pack (Standard-Referenzen, Dokumente kostenpflichtig)"),
        "diag_tools.csv":      ("diag-tools",      "name",     "diag_pack (Werkzeugstack, offene Tools MIT/LGPL)"),
    }
    for fname, (cat, key, src) in kats.items():
        p = os.path.join(base, fname)
        if not os.path.exists(p):
            print(f"  diag_pack/{fname} fehlt — uebersprungen"); continue
        rows = list(csv.DictReader(open(p, encoding="utf-8-sig", newline="")))
        cur.execute("DELETE FROM knowledge_docs WHERE category=%s", (cat,))
        for r in rows:
            cur.execute("INSERT INTO knowledge_docs (category, title, content, source, tags) VALUES (%s,%s,%s,%s,%s)",
                        (cat, (r.get(key) or "")[:200],
                         json.dumps(r, ensure_ascii=False)[:16000], src,
                         "; ".join(str(v) for v in r.values() if v)[:250]))
        print(f"  diag_pack/{fname}: {len(rows)} Docs -> {cat}")
    topo = os.path.join(base, "bus_topology.csv")
    if os.path.exists(topo):
        rows = list(csv.DictReader(open(topo, encoding="utf-8-sig", newline="")))
        gr = {}
        for r in rows:
            gr.setdefault((r.get("brand", ""), r.get("bus", "")), []).append(
                {k: r.get(k, "") for k in ("node", "msg_count")})
        cur.execute("DELETE FROM knowledge_docs WHERE category=%s", ("diag-topologie",))
        for (brand, bus), nodes in sorted(gr.items()):
            cur.execute("INSERT INTO knowledge_docs (category, title, content, source, tags) VALUES (%s,%s,%s,%s,%s)",
                        ("diag-topologie", f"Bus-Topologie {brand} {bus}"[:200],
                         json.dumps({"brand": brand, "bus": bus, "nodes": nodes}, ensure_ascii=False)[:16000],
                         "diag_pack/opendbc (MIT)", f"{brand} {bus} topologie knoten"))
        print(f"  diag_pack/bus_topology.csv: {len(gr)} Docs -> diag-topologie")
    chks = os.path.join(base, "checksum_signals.csv")
    if os.path.exists(chks):
        rows = list(csv.DictReader(open(chks, encoding="utf-8-sig", newline="")))
        gr = {}
        for r in rows:
            gr.setdefault((r.get("brand", ""), r.get("bus", "")), []).append(
                {k: r.get(k, "") for k in ("msg_id", "signal", "role")})
        cur.execute("DELETE FROM knowledge_docs WHERE category=%s", ("diag-checksummen",))
        for (brand, bus), sigs in sorted(gr.items()):
            cur.execute("INSERT INTO knowledge_docs (category, title, content, source, tags) VALUES (%s,%s,%s,%s,%s)",
                        ("diag-checksummen", f"Checksummen/Counter {brand} {bus}"[:200],
                         json.dumps({"brand": brand, "bus": bus, "signals": sigs}, ensure_ascii=False)[:16000],
                         "diag_pack/opendbc (MIT)", f"{brand} {bus} crc counter checksum"))
        print(f"  diag_pack/checksum_signals.csv: {len(gr)} Docs -> diag-checksummen")
    odxf = os.path.join(base, "odx_documents.csv")
    if os.path.exists(odxf):
        rows = list(csv.DictReader(open(odxf, encoding="utf-8-sig", newline="")))
        cur.execute("DELETE FROM knowledge_docs WHERE category=%s", ("diag-odx",))
        for r in rows:
            cur.execute("INSERT INTO knowledge_docs (category, title, content, source, tags) VALUES (%s,%s,%s,%s,%s)",
                        ("diag-odx", (r.get("file", "") or "ODX")[:200],
                         json.dumps(r, ensure_ascii=False)[:16000],
                         "diag_pack/odxtools (MIT)", "; ".join(str(v) for v in r.values() if v)[:250]))
        print(f"  diag_pack/odx_documents.csv: {len(rows)} Docs -> diag-odx")
    for fname, table in (("can_messages.csv", "can_messages"), ("can_signals.csv", "can_signals"),
                         ("odx_ecus.csv", "odx_ecus"), ("odx_services.csv", "odx_services"),
                         ("odx_dids.csv", "odx_dids"), ("odx_routines.csv", "odx_routines"),
                         ("odx_security.csv", "odx_security"),
                         ("odx_address_conflicts.csv", "odx_conflicts")):
        p = os.path.join(base, fname)
        if not os.path.exists(p):
            print(f"  diag_pack/{fname} fehlt — uebersprungen"); continue
        cur.execute(f"DELETE FROM {table}")
        n, batch, N = 0, [], 500
        with open(p, encoding="utf-8-sig", newline="") as f:
            rd = csv.reader(f)
            head = next(rd)
            ph = ",".join(["%s"] * len(head))
            for row in rd:
                batch.append(row)
                if len(batch) >= N:
                    cur.executemany(f"INSERT INTO {table} VALUES ({ph})", batch)
                    n += len(batch); batch = []
            if batch:
                cur.executemany(f"INSERT INTO {table} VALUES ({ph})", batch)
                n += len(batch)
        print(f"  diag_pack/{fname}: {n} Zeilen -> {table}")


def imp_wikidata(cur):
    """vehicle_data_pack: Wikidata-Modelljahre (CC0) als Tabelle wikidata_models
    plus konservative Anreicherung von vehicles_db.year_start/year_end —
    nur exakte Normalisiert-Treffer (make+model), nur bisher leere Felder."""
    p = os.path.join(ZIEL, "vehicle_data_pack", "csv", "wikidata_models.csv")
    if not os.path.exists(p):
        print("  wikidata_models.csv fehlt — uebersprungen"); return
    rows = list(csv.DictReader(open(p, encoding="utf-8-sig", newline="")))
    cur.execute("DELETE FROM wikidata_models")
    n, batch = 0, []
    for r in rows:
        qid = r.get("qid", "")
        if "/" in qid:                       # SPARQL liefert volle Entity-URI -> nacktes Q-ID
            qid = qid.rsplit("/", 1)[-1]
        batch.append((qid, r.get("label", ""), r.get("manufacturer", ""),
                      r.get("inception", ""), r.get("discontinued", ""), r.get("mass_kg", ""),
                      r.get("length_mm", ""), r.get("width_mm", ""), r.get("height_mm", ""),
                      r.get("license", "")))
        if len(batch) >= 500:
            cur.executemany("INSERT INTO wikidata_models VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)", batch)
            n += len(batch); batch = []
    if batch:
        cur.executemany("INSERT INTO wikidata_models VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)", batch)
        n += len(batch)
    cur.execute("""
        UPDATE vehicles_db v JOIN (
          SELECT LOWER(manufacturer) m, LOWER(label) l,
                 MIN(LEFT(inception, 4)) y0, MAX(LEFT(NULLIF(discontinued, ''), 4)) y1
            FROM wikidata_models
           WHERE inception IS NOT NULL AND inception != ''
        GROUP BY manufacturer, label) w
          ON (w.l = LOWER(CONCAT(v.make_name, ' ', v.model_name)))
          OR (w.m = LOWER(v.make_name) AND w.l = LOWER(v.model_name))
         SET v.year_start = w.y0, v.year_end = COALESCE(w.y1, '')
        WHERE (v.year_start IS NULL OR v.year_start = '')""")
    enriched = cur.rowcount
    print(f"  Wikidata: {n} Modelle, {enriched} vehicles_db-Zeilen mit Baujahren angereichert")


def imp_toolintel(cur):
    """diag_pack (build_tool_intel.py): Tool-Funktionsmatrix, Datenartefakte,
    RE-Methodik und -Checkliste als knowledge_docs. Idempotent je Kategorie."""
    base = os.path.join(ZIEL, "diag_pack", "csv")
    if not os.path.isdir(base):
        print("  diag_pack nicht gebaut — uebersprungen"); return
    kats = {
        "tool_capabilities.csv": ("tool-funktionen", lambda r: f"{r.get('tool','')} — {r.get('function','')}"),
        "data_artifacts.csv":    ("tool-artefakte",   lambda r: f"{r.get('tool','')}: {r.get('artifact','')}"),
        "re_methods.csv":        ("re-methoden",      lambda r: f"{r.get('artifact','')} — {r.get('goal','')}"),
    }
    for fname, (cat, titler) in kats.items():
        p = os.path.join(base, fname)
        if not os.path.exists(p):
            print(f"  diag_pack/{fname} fehlt — uebersprungen"); continue
        rows = list(csv.DictReader(open(p, encoding="utf-8-sig", newline="")))
        cur.execute("DELETE FROM knowledge_docs WHERE category=%s", (cat,))
        for r in rows:
            cur.execute("INSERT INTO knowledge_docs (category, title, content, source, tags) VALUES (%s,%s,%s,%s,%s)",
                        (cat, titler(r)[:200],
                         json.dumps(r, ensure_ascii=False)[:16000],
                         "diag_pack/build_tool_intel (kuratiert, Werkstatt-Wissen)",
                         "; ".join(str(v) for v in r.values() if v)[:250]))
        print(f"  diag_pack/{fname}: {len(rows)} Docs -> {cat}")
    chk = os.path.join(ZIEL, "diag_pack", "re_checklist.md")
    if os.path.exists(chk):
        txt = open(chk, encoding="utf-8").read()
        cur.execute("DELETE FROM knowledge_docs WHERE category=%s", ("re-checkliste",))
        cur.execute("INSERT INTO knowledge_docs (category, title, content, source, tags) VALUES (%s,%s,%s,%s,%s)",
                    ("re-checkliste", "RE-Checkliste Referenzmedien", txt[:16000],
                     "diag_pack/build_tool_intel (kuratiert)", "reverse engineering checkliste methodik"))
        print("  diag_pack/re_checklist.md: 1 Doc -> re-checkliste")
    probe_md = os.path.join(ZIEL, "diag_pack", "probe", "probe_report.md")
    if os.path.exists(probe_md):
        txt = open(probe_md, encoding="utf-8").read()
        cur.execute("DELETE FROM knowledge_docs WHERE category=%s", ("tool-probe",))
        cur.execute("INSERT INTO knowledge_docs (category, title, content, source, tags) VALUES (%s,%s,%s,%s,%s)",
                    ("tool-probe", "Probe-Report Installation", txt[:16000],
                     "diag_pack/build_tool_intel --probe (vor Ort)", "probe inventar installation"))
        print("  diag_pack/probe/probe_report.md: 1 Doc -> tool-probe")


def main():
    print("KFZ import-data — Ziel-DB aus ~/.config/kfz/kfz.env")
    mods = sys.argv[1:] or ["obdex", "wal33d", "vehiclesdb", "kba", "pack", "diagpack"]
    todo = {"obdex": imp_obdex, "wal33d": imp_wal33d, "vehiclesdb": imp_vehiclesdb,
            "kba": imp_kba, "pack": imp_pack, "diagpack": imp_diagpack, "toolintel": imp_toolintel,
            "wikidata": imp_wikidata}
    unbekannt = [m for m in mods if m not in todo]
    if unbekannt:
        sys.exit(f"Unbekannte Module: {unbekannt}. Verfuegbar: {', '.join(todo)}")
    print(f"Module: {', '.join(mods)}")
    conn = db_conn()
    try:
        cur = conn.cursor()
        for m in mods:
            todo[m](cur)
        conn.commit()
        print("FERTIG.")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
