#!/bin/bash
# KFZ — RE-Toolbox: Referenzmedien-Analyse (ESI[tronic]/mega macs/Stakis & Co.)
# Generalisiert aus FuckingFastFranco referenz-tools-analyse (30.11.2026)
# Nutzung: bash scripts/re-toolbox.sh <medium-oder-verzeichnis> <projektname>
set -euo pipefail
SRC="${1:?Nutzung: re-toolbox.sh <medium-oder-verzeichnis> <projektname>}"
NAME="${2:-referenz}"
HERE="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$HERE/knowledge/vendor/re/$NAME-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$OUT"

echo "== 1/6 Inventar =="
find "$SRC" -type f 2>/dev/null | head -4000 > "$OUT/tree.txt"
du -sh "$SRC" > "$OUT/du.txt" 2>/dev/null || true
find "$SRC" -type f 2>/dev/null | sed 's/.*\.//' | tr 'A-Z' 'a-z' | sort | uniq -c | sort -rn | head -60 > "$OUT/filetypes-extracted.txt"

echo "== 2/6 Container entpacken (zip/cab/sfx/msi) =="
MOUNT="$OUT/container"
mkdir -p "$MOUNT"
# ZIP-artige direkt auflisten; 7z falls vorhanden
if command -v 7z >/dev/null 2>&1; then
  while IFS= read -r f; do
    case "$(file -b --mime-type "$f" 2>/dev/null)" in
      application/zip|application/x-7z-compressed|application/x-rar|application/x-cab|application/x-msi|application/x-executable)
        case "$f" in
          *.zip|*.7z|*.rar|*.cab|*.msi|*.exe|*.EXE|*.MSI|*.CAB|*.ZIP)
            7z l "$f" > "$OUT/zip-$(basename "$f").txt" 2>/dev/null || true
            7z x -y -o"$MOUNT/$(basename "$f")" "$f" > "$OUT/unpack-$(basename "$f").log" 2>/dev/null || true ;;
        esac ;;
    esac
  done < <(find "$SRC" -type f \( -iname '*.zip' -o -iname '*.7z' -o -iname '*.rar' -o -iname '*.cab' -o -iname '*.msi' -o -iname '*.exe' \) 2>/dev/null)
else
  echo "   7z fehlt — nur ZIP-Listing:"; find "$SRC" -iname '*.zip' > "$OUT/zip-liste.txt" || true
fi

echo "== 3/6 Strings + PE-Analyse =="
find "$MOUNT" "$SRC" -type f \( -iname '*.exe' -o -iname '*.dll' -o -iname '*.sys' -o -iname '*.so' -o -iname '*.bin' -o -iname '*.rom' -o -iname '*.dat' \) 2>/dev/null | while IFS= read -r f; do
  b=$(basename "$f")
  strings -n 6 "$f" 2>/dev/null | head -3000 > "$OUT/strings-$b.txt" || true
  strings -e l -n 6 "$f" 2>/dev/null | head -1500 > "$OUT/stringsU-$b.txt" || true
  if command -v objdump >/dev/null 2>&1 && file "$f" | grep -qi 'PE'; then
    objdump -x "$f" > "$OUT/pe-$b.txt" 2>/dev/null || true
  fi
done

echo "== 4/6 Protokoll-Spuren (CAN/ISO-TP/K-Line/ELM/UDS-Muster) =="
grep -riaE "ATSH|ATSP|0100|7E0|7E8|ISO.?TP|K-Line|KWP|0x10A0|0x3E|UDS|DiagSession|FTDI|ftd2xx|CP210|CH340" \
  "$OUT"/strings-*.txt 2>/dev/null | head -300 > "$OUT/protokoll-spuren.txt" || true

echo "== 5/6 Datenbanken (sqlite/access/firebird) =="
find "$MOUNT" "$SRC" -type f \( -iname '*.db' -o -iname '*.sqlite*' -o -iname '*.mdb' -o -iname '*.fdb' -o -iname '*.gdb' -o -iname '*.dbf \) 2>/dev/null > "$OUT/db-files.txt" || true
while IFS= read -r db; do
  if command -v sqlite3 >/dev/null 2>&1 && file "$db" | grep -qi sqlite; then
    sqlite3 "$db" ".tables" > "$OUT/db-$(basename "$db")-tables.txt" 2>/dev/null || true
  fi
done < "$OUT/db-files.txt"

echo "== 6/6 Bericht =="
{
  echo "# RE-Bericht: $NAME ($(date))"
  echo
  echo "## Dateitypen"; head -20 "$OUT/filetypes-extracted.txt"
  echo "## Protokoll-Spuren"; head -60 "$OUT/protokoll-spuren.txt" 2>/dev/null
  echo "## DB-Dateien"; head -30 "$OUT/db-files.txt" 2>/dev/null
  echo "## Objekte (PE)"; ls "$OUT"/pe-*.txt 2>/dev/null | head -20
  echo
  echo "Naechste Schritte laut docs/REVERSE-ENGINEERING-ESI-STAKIS-MEGAMACS.md Abschnitt 4."
} > "$OUT/BERICHT.md"
echo "FERTIG: $OUT/BERICHT.md"
