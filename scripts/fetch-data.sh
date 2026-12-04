#!/bin/bash
# KFZ — Daten-Fetch: offene Fahrzeug-Datensaetze auf die NAS ziehen (laeuft auf rpi8g/NAS)
# Quellen: OBDex (DTC deutsch), Wal33D (OEM-DTC), vehiclesdb (CC-BY), KBA fz6-XLSX (offiziell)
# Nutzung: bash scripts/fetch-data.sh [ziel]   Ziel-Default: knowledge/vendor/
set -euo pipefail
ZIEL="${1:-$(dirname "$0")/../knowledge/vendor}"
mkdir -p "$ZIEL"/{obdex,wal33d,vehiclesdb,kba}
UA="KFZ-Wissensdatenbank (privat; kontakt: user@example.com)"

echo "== 1/4 OBDex: generische OBD-II-Codes (deutsch, JSON) =="
curl -fsSL --max-time 300 -A "$UA" \
  "https://foerbsnavi.github.io/OBDex/generic.min.json" -o "$ZIEL/obdex/generic.min.json" \
  && echo "   OK: $(wc -c < "$ZIEL/obdex/generic.min.json") Bytes"

echo "== 2/4 Wal33D: OEM-DTC-Sammlung je Hersteller (TXT) =="
BASE="https://raw.githubusercontent.com/Wal33D/dtc-database/main/data/source-data"
for f in bmw_codes.txt volkswagen_codes.txt audi_codes.txt mercedes_codes.txt ford_codes.txt \
         chevy_codes.txt gm_codes.txt honda_codes.txt toyota_codes.txt nissan_codes.txt \
         mazda_codes.txt subaru_codes.txt kia_codes.txt dodge_codes.txt jeep_codes.txt \
         chrysler_codes.txt jaguar_codes.txt lexus_codes.txt mitsubishi_codes.txt \
         p_codes.txt b_codes.txt c_codes.txt u_codes.txt other_codes.txt \
         acura_codes.txt buick_codes.txt cadillac_codes.txt geo_codes.txt gmc_codes.txt \
         infiniti_codes.txt lincoln_codes.txt mercury_codes.txt oldsmobile_codes.txt \
         plymouth_codes.txt pontiac_codes.txt saturn_codes.txt suzuki_codes.txt; do
  curl -fsSL --max-time 120 -A "$UA" "$BASE/$f" -o "$ZIEL/wal33d/$f" 2>/dev/null \
    && echo "   OK: $f" || echo "   UEBERSPRUNGEN: $f"
done

echo "== 3/4 vehiclesdb: offener Fahrzeugstamm (CC-BY 4.0) =="
curl -fsSL --max-time 600 -A "$UA" -L \
  "https://github.com/vehiclesdb/vehiclesdb/releases/latest/download/vehicles.csv" \
  -o "$ZIEL/vehiclesdb/vehicles.csv" \
  && echo "   OK: $(wc -l < "$ZIEL/vehiclesdb/vehicles.csv") Zeilen"

echo "== 4/4 KBA: offizielles Schlueselverzeichnis (fz6 XLSX) =="
curl -fsSL --max-time 300 -A "$UA" -L \
  "https://www.kba.de/SharedDocs/Downloads/DE/Statistik/Fahrzeuge/FZ6/fz6_2024.xlsx?__blob=publicationFile&v=2" \
  -o "$ZIEL/kba/fz6_2024.xlsx" \
  && echo "   OK: $(wc -c < "$ZIEL/kba/fz6_2024.xlsx") Bytes"

echo "FERTIG. Ziel: $ZIEL"
echo "Import (DB): python3 scripts/import-data.py   (nach Deploy auf der NAS)"
