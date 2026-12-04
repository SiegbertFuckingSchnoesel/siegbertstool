#!/usr/bin/env python3
"""
add_copyright_sources.py
Ergänzt ein bestehendes vehicle_data_pack um urheberrechtlich geschützte,
aber scrapebare Quellen sowie um einen Katalog lizenzpflichtiger APIs.

    python add_copyright_sources.py --out ./vehicle_data_pack --all
    python add_copyright_sources.py --out ./vehicle_data_pack --carfolio --max-cars 500
    python add_copyright_sources.py --out ./vehicle_data_pack --wikipedia --wiki-limit 500
"""
import argparse, csv, hashlib, html, json, os, re, time, urllib.parse, urllib.request
import urllib.robotparser
from datetime import datetime, timezone
from pathlib import Path

UA = "KFZ-Datenpack/1.2 (private Werkstatt-Wissensdatenbank; kontakt: user@example.com)"
DELAY = 1.2
TIMEOUT = 60

CARFOLIO = "https://www.carfolio.com"
AUTODATA = "https://www.auto-data.net"
WIKI = "https://{lang}.wikipedia.org/api/rest_v1/page/summary/{title}"
WDQS = "https://query.wikidata.org/sparql"

RE_CARF_BRAND = re.compile(r'href="(/specifications/models/\?man=\d+)"')
RE_CARF_CAR = re.compile(r'href="(/specifications/models/car/\?car=(\d+))"')
RE_AD_BRAND = re.compile(r'href="(/en/[a-z0-9\-]+-brand-\d+)"')
RE_AD_MODEL = re.compile(r'href="(/en/[^"#?]*-model-\d+)"')
RE_AD_LEAF = re.compile(r'href="(/en/[^"#?]*(?:-generation-\d+|-modification-\d+))"')

ROBOTS = {}
S = {}


def log(m):
    print(f"[{datetime.now():%H:%M:%S}] {m}", flush=True)


def robots_ok(url):
    if not S["robots"]:
        return True
    p = urllib.parse.urlsplit(url)
    host = f"{p.scheme}://{p.netloc}"
    if host not in ROBOTS:
        rp = urllib.robotparser.RobotFileParser()
        try:
            req = urllib.request.Request(host + "/robots.txt", headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                rp.parse(r.read().decode("utf-8", "replace").splitlines())
        except Exception:
            rp = None
        ROBOTS[host] = rp
    rp = ROBOTS[host]
    return True if rp is None else rp.can_fetch(UA, url)


def get(url, retries=3):
    if not robots_ok(url):
        log(f"robots-disallow {url}")
        return None
    for a in range(1, retries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "de,en"})
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:
            log(f"fehler {a}/{retries} {url}: {e}")
            time.sleep(2 * a)
    return None


def strip_tags(s):
    s = re.sub(r"<script.*?</script>|<style.*?</style>", " ", s, flags=re.S | re.I)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s))).strip()


def parse_kv(html_text):
    out = {}
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", html_text, re.S | re.I):
        cells = re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", tr, re.S | re.I)
        if len(cells) == 2:
            k, v = strip_tags(cells[0]), strip_tags(cells[1])
            if k and v and len(k) < 90:
                out[k] = v
    return out


def write_csv(path, header, rows):
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)
    log(f"{path.name}: {len(rows)}")


def merge(path, header, rows, key):
    """Idempotent: bestehende Zeilen per Key aktualisieren."""
    old = {}
    if path.exists():
        with open(path, encoding="utf-8-sig", newline="") as f:
            rd = csv.DictReader(f)
            for r in rd:
                old[r.get(key, "")] = r
    for r in rows:
        old[str(r[header.index(key)])] = dict(zip(header, r))
    write_csv(path, header, [[v.get(h, "") for h in header] for v in old.values()])


# ---------- carfolio ----------
def src_carfolio(csv_dir):
    base = CARFOLIO + "/specifications/"
    idx = get(base)
    if not idx:
        return
    brands = sorted(set(RE_CARF_BRAND.findall(idx)))[: S["max_brands"]]
    log(f"carfolio marken: {len(brands)}")
    rows, n = [], 0
    for b in brands:
        page = get(CARFOLIO + b)
        if not page:
            continue
        for link, cid in RE_CARF_CAR.findall(page)[: S["per_brand"]]:
            if n >= S["max_cars"]:
                break
            detail = get(CARFOLIO + link)
            n += 1
            if not detail:
                continue
            kv = parse_kv(detail)
            title = strip_tags(re.search(r"<title>(.*?)</title>", detail, re.S).group(1)) if re.search(
                r"<title>(.*?)</title>", detail, re.S) else ""
            rows.append([cid, CARFOLIO + link, title, json.dumps(kv, ensure_ascii=False),
                         "carfolio.com", datetime.now(timezone.utc).isoformat()])
            time.sleep(DELAY)
        if n >= S["max_cars"]:
            break
    merge(csv_dir / "specs_carfolio.csv",
          ["carfolio_id", "source_url", "title", "specs_json", "attribution", "fetched_utc"], rows, "carfolio_id")


# ---------- auto-data.net ----------
def src_autodata(csv_dir):
    idx = get(AUTODATA + "/en/allbrands")
    if not idx:
        return
    brands = sorted(set(RE_AD_BRAND.findall(idx)))[: S["max_brands"]]
    log(f"autodata marken: {len(brands)}")
    rows, n = [], 0
    for b in brands:
        page = get(AUTODATA + b)
        if not page:
            continue
        for m in sorted(set(RE_AD_MODEL.findall(page)))[: S["per_brand"]]:
            mp = get(AUTODATA + m)
            if not mp:
                continue
            leaves = sorted(set(RE_AD_LEAF.findall(mp)))
            for leaf in leaves[: S["per_model"]]:
                if n >= S["max_cars"]:
                    break
                d = get(AUTODATA + leaf)
                n += 1
                if not d:
                    continue
                kv = parse_kv(d)
                rows.append([AUTODATA + leaf, m.strip("/").split("/")[-1], json.dumps(kv, ensure_ascii=False),
                             "auto-data.net", datetime.now(timezone.utc).isoformat()])
                time.sleep(DELAY)
            if n >= S["max_cars"]:
                break
        if n >= S["max_cars"]:
            break
    merge(csv_dir / "specs_autodata.csv",
          ["source_url", "page_slug", "specs_json", "attribution", "fetched_utc"], rows, "source_url")


# ---------- Wikipedia ----------
def src_wikipedia(csv_dir, lang="de"):
    pairs = []
    makes_csv, models_csv = csv_dir / "makes.csv", csv_dir / "models.csv"
    if models_csv.exists():
        with open(models_csv, encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                pairs.append((r.get("make_name", ""), r.get("model_name", "")))
    if not pairs and makes_csv.exists():
        with open(makes_csv, encoding="utf-8-sig", newline="") as f:
            pairs = [(r.get("make_name", ""), "") for r in csv.DictReader(f)]
    seen, rows = set(), []
    for make, model in pairs:
        if len(rows) >= S["wiki_limit"]:
            break
        title = urllib.parse.quote((f"{make} {model}" if model else make).replace(" ", "_"))
        if title in seen:
            continue
        seen.add(title)
        raw = get(WIKI.format(lang=lang, title=title))
        if not raw:
            continue
        try:
            j = json.loads(raw)
        except Exception:
            continue
        if j.get("type") == "disambiguation":
            continue
        rows.append([make, model, j.get("title", ""), j.get("extract", ""),
                     j.get("content_urls", {}).get("desktop", {}).get("page", ""),
                     "CC BY-SA 4.0", f"wikipedia:{lang}"])
        time.sleep(DELAY / 2)
    merge(csv_dir / "wiki_summaries.csv",
          ["make", "model", "page_title", "extract", "source_url", "license", "attribution"], rows, "source_url")


# ---------- Wikidata ----------
WD_QUERY = """
SELECT ?item ?itemLabel ?mfrLabel ?inception ?discontinued ?mass ?length ?width ?height WHERE {
  ?item wdt:P31/wdt:P279* wd:Q3231690 .
  OPTIONAL { ?item wdt:P176 ?mfr . }
  OPTIONAL { ?item wdt:P571 ?inception . }
  OPTIONAL { ?item wdt:P2669 ?discontinued . }
  OPTIONAL { ?item wdt:P2067 ?mass . }
  OPTIONAL { ?item wdt:P2043 ?length . }
  OPTIONAL { ?item wdt:P2049 ?width . }
  OPTIONAL { ?item wdt:P2048 ?height . }
  SERVICE wikibase:label { bd:serviceParam wikibase:language "de,en". }
} LIMIT %d
"""


def src_wikidata(csv_dir):
    url = WDQS + "?format=json&query=" + urllib.parse.quote(WD_QUERY % S["wd_limit"])
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/sparql-results+json"})
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            j = json.loads(r.read().decode("utf-8", "replace"))
    except Exception as e:
        log(f"wikidata fehler: {e}")
        return
    rows = []
    for b in j.get("results", {}).get("bindings", []):
        rows.append([b.get("item", {}).get("value", ""), b.get("itemLabel", {}).get("value", ""),
                     b.get("mfrLabel", {}).get("value", ""), b.get("inception", {}).get("value", ""),
                     b.get("discontinued", {}).get("value", ""), b.get("mass", {}).get("value", ""),
                     b.get("length", {}).get("value", ""), b.get("width", {}).get("value", ""),
                     b.get("height", {}).get("value", ""), "CC0"])
    merge(csv_dir / "wikidata_models.csv",
          ["qid", "label", "manufacturer", "inception", "discontinued", "mass_kg",
           "length_mm", "width_mm", "height_mm", "license"], rows, "qid")


# ---------- Katalog lizenzpflichtiger Quellen ----------
CATALOG = [
    ("TecDoc / TecAlliance", "https://www.tecalliance.net/solutions/tecdoc", "Lizenzvertrag (kommerziell)",
     "Fahrzeug- und Teiledaten, KTyp-ID-Systematik, Verschleißteile, Reparaturzeiten",
     "developer.tecalliance.cn für API-Doku; Lizenz über TecAlliance-Partner. Kein Weiterverkauf."),
    ("HaynesPro WorkshopData", "https://www.infopro-digital-automotive.com/haynespro/", "Abo (1-4 User)",
     "Servicepläne, Reparaturzeiten, Stromlaufpläne, Diagnose, Drehmomente",
     "Cloud-Produkt; Export meist nur manuell/PDF. Lizenz jährlich."),
    ("ALLDATA", "https://www.alldata.com/", "Abo",
     "OEM-Reparaturanleitungen, TSBs, Diagnose, Kalibrierungen", "US-Markt, Fahrzeug-Level-Lizenz."),
    ("Autodata", "https://www.autodata-group.com/", "Abo",
     "Serviceintervalle, Reparaturzeiten, Riemenpläne, Achsvermessung", "EU-weit verbreitet, mehrere Module."),
    ("Bosch ESI[tronic]", "https://www.bosch-professional.com/", "Abo/Lizenz",
     "Diagnose, Fehlercode-Guidance, Reparaturhinweise", "An ESI[tronic]-Workstation gebunden."),
    ("erWin (VW/Audi/Seat/Skoda)", "https://erwin.volkswagen.de/", "Zeitabo",
     "Reparaturanleitungen, Stromlaufpläne, Service-Aktionen", "Flatrate pro Stunde/Tag; PDF-Download erlaubt."),
    ("BMW TIS / AOS", "https://www.bmwtis.com/", "Zeitabo",
     "Werkstattanleitungen, Diagnose, Kodierung", "VIN-basiert, stundengenau buchbar."),
    ("Mercedes WIS/ASRA", "https://me.secure.mercedes-benz.com/", "Abo",
     "Reparatur- und Serviceanleitungen, Wartungsblätter", "Zugang für Freie Werkstätten."),
    ("Toyota TechDoc / TIS", "https://techinfo.toyota.com/", "Zeitabo",
     "Reparaturhandbücher, TSBs, Stromlaufpläne", "2-Tage-Pass gängig; Lexus/Scion enthalten."),
    ("Ford Motorcraft Service", "https://www.motorcraftservice.com/", "Abo",
     "Service-Info, TSBs, Diagnose", "US/CA."),
    ("Stellantis IO-Portal", "https://www.acea.auto/fact/rmi-service-information/", "Abo",
     "Reparatur- und Diagnoseinfo (Fiat, PSA, Opel, Jeep, ...)", "Sammelportal für RMI-Zugänge."),
    ("Tesla Service Manuals", "https://service.tesla.com/", "kostenlos",
     "Service-Manuals, Wiring Diagrams, Teilekatalog", "Ohne Login; einzige große Gratisquelle dieser Art."),
    ("KBA Typdaten", "https://www.kba.de/", "kostenpflichtig/Anfrage",
     "Typgenehmigungsdaten, technische Spezifikationen DE", "Nicht als Bulk-API; Antrag nötig."),
    ("ACEA RMI-Liste", "https://www.acea.auto/fact/rmi-service-information/", "Verzeichnis",
     "Alle EU-Hersteller-RMI-Portale", "Einstiegspunkt für Volltext-Handbücher aller EU-Marken."),
]


def write_catalog(work):
    rows = [[n, u, a, w, t] for n, u, a, w, t in CATALOG]
    write_csv(work / "csv" / "licensed_sources.csv",
              ["source", "url", "access_model", "content", "note"], rows)
    md = ["# Lizenzpflichtige Quellen", "", "Kein Download im Skript enthalten - Zugang manuell oder per Key.", ""]
    md += [f"## {n}\n- Zugang: {a}\n- Inhalt: {w}\n- URL: {u}\n- Hinweis: {t}\n" for n, u, a, w, t in CATALOG]
    (work / "licensed_sources.md").write_text("\n".join(md), "utf-8")


def write_attribution(work):
    txt = f"""ATTRIBUTION / QUELLENNACHWEIS
erstellt: {datetime.now(timezone.utc).isoformat()}

1) carfolio.com - Daten urheberrechtlich geschuetzt.
   Bei jeder Weitergabe muss die CarfolioID (Spalte carfolio_id) mitgefuehrt werden.
   -> https://www.carfolio.com/legal/

2) auto-data.net - urheberrechtlich geschuetzt.
   Bulk-Nutzung ausserhalb des Privatgebrauchs nur mit Erlaubnis des Rechteinhabers.
   -> https://www.auto-data.net/en/terms-of-use

3) Wikipedia - CC BY-SA 4.0.
   Namensnennung + Quell-URL (Spalte source_url) + Share-alike bei Bearbeitungen.

4) Wikidata - CC0, keine Pflichten.

5) NHTSA/ODI, vPIC, RDW - oeffentliche Daten, gemeinfrei bzw. offene Lizenz.
"""
    (work / "ATTRIBUTION.txt").write_text(txt, "utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="./vehicle_data_pack")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--carfolio", action="store_true")
    ap.add_argument("--autodata", action="store_true")
    ap.add_argument("--wikipedia", action="store_true")
    ap.add_argument("--wikidata", action="store_true")
    ap.add_argument("--lang", default="de")
    ap.add_argument("--max-brands", type=int, default=40)
    ap.add_argument("--per-brand", type=int, default=25)
    ap.add_argument("--per-model", type=int, default=10)
    ap.add_argument("--max-cars", type=int, default=400)
    ap.add_argument("--wiki-limit", type=int, default=500)
    ap.add_argument("--wd-limit", type=int, default=20000)
    ap.add_argument("--no-robots", dest="robots", action="store_false")
    a = ap.parse_args()
    S.update(vars(a))
    work = Path(a.out).resolve()
    (work / "csv").mkdir(parents=True, exist_ok=True)
    if not (work / "csv").exists():
        log("kein Pack gefunden - erst build_vehicle_data_pack.py laufen lassen")
    write_catalog(work)
    write_attribution(work)
    if a.all or a.carfolio:
        log("=== carfolio ===");  src_carfolio(work / "csv")
    if a.all or a.autodata:
        log("=== auto-data.net ==="); src_autodata(work / "csv")
    if a.all or a.wikipedia:
        log("=== wikipedia ==="); src_wikipedia(work / "csv", a.lang)
    if a.all or a.wikidata:
        log("=== wikidata ==="); src_wikidata(work / "csv")
    log("fertig - ZIP im Build-Skript neu erzeugen oder Pack-Verzeichnis erneut archivieren")


if __name__ == "__main__":
    main()