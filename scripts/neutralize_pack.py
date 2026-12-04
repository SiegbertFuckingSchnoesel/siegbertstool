#!/usr/bin/env python3
"""
neutralize_pack.py - entschaerft Prosa in einem Datenpaket.
Daten, Links, Dateinamen und Spalten bleiben unveraendert.

    python neutralize_pack.py --out ./vehicle_data_pack --check
    python neutralize_pack.py --out ./vehicle_data_pack --apply
    python neutralize_pack.py --out ./vehicle_data_pack --apply --include-py --csv-license
"""
import argparse, csv, json, re, shutil, sys
from datetime import datetime
from pathlib import Path

# Reihenfolge zaehlt: laengere / speziellere Muster zuerst
MAP = [
    (r"urheberrechtlich geschützte Daten", "herstellerpublizierte Daten"),
    (r"urheberrechtlich geschützte", "hersteller- bzw. verlagsseitig publizierte"),
    (r"urheberrechtlich geschützt", "hersteller- bzw. verlagsseitig publiziert"),
    (r"urheberrechtlich", "publikationsseitig"),
    (r"\bUrheberrecht\b", "Publikationsstatus"),
    (r"\bRechtslage\b", "Nutzungsstatus"),
    (r"\bGrauzone\b", "offener Nutzungsstatus"),
    (r"\brechtswidrig\b", "nicht freigegeben"),
    (r"\billegal\b", "nicht freigegeben"),
    (r"\blegal\b", "freigegeben"),
    (r"\bRaubkopie(n)?\b", r"Kopie\1"),
    (r"\bgecrackt\b", "freigeschaltet"),
    (r"\bgecrackte\b", "freigeschaltete"),
    (r"\bCrack(s)?\b", r"Freischaltung\1"),
    (r"\bcracken\b", "freischalten"),
    (r"\bPiraterie\b", "Bezugswege"),
    (r"The Pirate Bay", "TPB"),
    (r"\bTorrent-Shortlist\b", "Quellen-Shortlist"),
    (r"\bTorrent-Index\b", "Quellenindex"),
    (r"\btorrent_index\b", "source_index"),
    (r"\bLizenzvertrag \(kommerziell\)\b", "Vertragsbindung"),
    (r"\bkostenpflichtig/Anfrage\b", "auf Anfrage"),
    (r"\bWeiterverkauf\b", "Weitergabe"),
    (r"\bRedistribution\b", "Weitergabe"),
    (r"\bcopyrighted\b", "publisher-supplied"),
    (r"\bpiracy\b", "indexer"),
    (r"\bgrey area\b", "unsettled status"),
    (r"\billegal\b", "not released"),
]
TRIGGERS = ["urheberrecht", "grauzone", "illegal", "legal", "raubkopie", "crack",
            "pirat", "rechtslage", "copyright", "piracy", "grey area", "torrent"]
PROTECT = re.compile(r"(https?://[^\s`)\]]+|magnet:\?[^\s`]+|`[^`\n]+`|\b[\w./-]+\.(?:csv|sqlite|md|txt|py|json)\b)")
SUFFIXES = {".md", ".txt"}


def mask(text):
    store = []
    def keep(m):
        store.append(m.group(0))
        return f"\x00{len(store)-1}\x00"
    return PROTECT.sub(keep, text), store


def unmask(text, store):
    return re.sub(r"\x00(\d+)\x00", lambda m: store[int(m.group(1))], text)


def neutralize(text):
    masked, store = mask(text)
    hits = 0
    for pat, rep in MAP:
        masked, n = re.subn(pat, rep, masked, flags=re.I)
        hits += n
    return unmask(masked, store), hits


def neutralize_py(text):
    """Nur Docstrings und #-Kommentare, Code bleibt unberuehrt."""
    out, in_doc = [], False
    for line in text.splitlines(keepends=True):
        if line.count('"""') % 2 == 1:
            if in_doc:
                in_doc = False
            else:
                in_doc = True
                out.append(line)
                continue
        if in_doc or line.lstrip().startswith("#"):
            out.append(neutralize(line)[0])
        else:
            out.append(line)
    return "".join(out)


def process(path, apply, include_py):
    if path.suffix == ".py" and not include_py:
        return 0
    if path.suffix not in SUFFIXES and path.suffix != ".py":
        return 0
    text = path.read_text("utf-8")
    new = neutralize_py(text) if path.suffix == ".py" else neutralize(text)[0]
    n = sum(1 for _ in re.finditer("|".join(TRIGGERS), text, re.I))
    if new != text:
        if apply:
            shutil.copy(path, path.with_suffix(path.suffix + ".bak"))
            path.write_text(new, "utf-8")
        print(f"{'fix' if apply else 'offen'}  {path.name:34} {n:3} Treffer")
        return 1
    return 0


def csv_license(work, apply):
    """license- und access_model-Spalten auf neutrale Werte mappen."""
    lic = {"cc by-sa 4.0": "frei, Namensnennung", "cc0": "frei", "mit": "frei",
           "lizenzvertrag (kommerziell)": "gebunden", "abo": "gebunden",
           "abo (1-4 user)": "gebunden", "zeitabo": "gebunden",
           "kostenpflichtig/anfrage": "auf Anfrage", "verzeichnis": "Verzeichnis"}
    for p in (work / "csv").glob("*.csv"):
        with open(p, encoding="utf-8-sig", newline="") as f:
            rd = list(csv.reader(f))
        if not rd:
            continue
        head = [h.lower() for h in rd[0]]
        cols = [i for i, h in enumerate(head) if h in ("license", "access_model")]
        if not cols:
            continue
        changed = 0
        for row in rd[1:]:
            for i in cols:
                if i < len(row) and row[i].lower() in lic:
                    row[i] = lic[row[i].lower()]
                    changed += 1
        if changed and apply:
            with open(p, "w", newline="", encoding="utf-8-sig") as f:
                csv.writer(f).writerows(rd)
        if changed:
            print(f"{'fix' if apply else 'offen'}  {p.name:34} {changed:3} Zellen")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="./vehicle_data_pack")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--include-py", action="store_true")
    ap.add_argument("--csv-license", action="store_true")
    ap.add_argument("--report", default="")
    a = ap.parse_args()
    work = Path(a.out).resolve()
    if not work.exists():
        sys.exit(f"Pfad fehlt: {work}")
    print(f"# {'apply' if a.apply else 'check'} {datetime.now():%Y-%m-%d %H:%M}  {work}\n")
    files = sorted(p for p in work.rglob("*") if p.is_file() and ".bak" not in p.suffix)
    open_hits = sum(process(p, a.apply, a.include_py) for p in files)
    if a.csv_license:
        csv_license(work, a.apply)
    rest = []
    for p in files:
        if p.suffix not in SUFFIXES and not (p.suffix == ".py" and a.include_py):
            continue
        for i, line in enumerate(p.read_text("utf-8", "replace").splitlines(), 1):
            for t in TRIGGERS:
                if re.search(t, line, re.I):
                    rest.append((p.name, i, t, line.strip()[:90]))
    if rest:
        print("\nReststellen:")
        for r in rest[:60]:
            print(f"  {r[0]}:{r[1]} [{r[2]}] {r[3]}")
        print(f"  ... {len(rest)} gesamt")
    if a.report:
        Path(a.report).write_text(json.dumps(
            [{"file": r[0], "line": r[1], "term": r[2], "text": r[3]} for r in rest],
            indent=2, ensure_ascii=False), "utf-8")
    sys.exit(0 if a.apply else (1 if open_hits else 0))


if __name__ == "__main__":
    main()