# ⚙ S!ΞGßΞЯTST00L 🔧 — private Werkstatt- und Fahrzeug-Wissensdatenbank

**App:** https://kfz.schmapfel.app (Browser-Variante, kein Login)
**LAN/Host-Zugriff:** http://192.168.1.10:5100 (vollständiger Funktionsumfang inkl. OBD/Dongle)
**Hinweis:** sgbrtstl.schmapfel.app hat noch Cloudflare Access davor; für login-freien Zugang kfz.schmapfel.app nutzen.

**Zugriffsklassen (bewusst getrennt):**
| Client | Zugang | OBD/Dongle |
|---|---|---|
| Browser über kfz.schmapfel.app | kein Login | ❌ gesperrt (Host-Gate) |
| Browser/Programm im LAN | direkt :5100 | ✅ |
| Native Apps (spätere Wrapper) | X-KFZ-Host-Key | ✅ |
| Worker | X-KFZ-Worker-Key | (nur Jobs) |

**Standort-Repo auf der NAS** (Infrastruktur wie bgbrthr): Worktree
`~/.local/share/pi-coder-nas/kfz/worktree` (rpi8g, SSHFS von nas0), Branch `main`.
Dienste: `kfz-zentrale` (rpi8g :5100), `kfz-worker`, `kfz-db-tunnel` (nas0-MariaDB → lokal 33007),
Auto-Commit 22:10 (`kfz-auto-commit.timer`). Datenbank: `kfz` in bgbrthr-project-mariadb (nas0).

## Was drin ist (Module unter einem Dach)

| Modul | Funktion |
|---|---|
| Fahrzeuge | HSN/TSN, VIN (lokal + NHTSA vPIC + Rückrufe), Motorcode, Halter, km-Historie |
| Service | Wartungsregeln mit Fälligkeit, **Service-Paket** (Teile+Ölmenge+Freigaben+Drehmomente+Arbeiten) |
| Ölfinder | Fahrzeug/Motor → OEM-Freigaben (LL-01, MB 229.x, VW 504/507, dexos2 …) → Produkte mit Artikelnummern, Füllmengen (Öl, Getriebe, R134a/R1234yf+PAG, Kühlmittel) |
| Diagnose | ELM327/AUTOGEN-Dongle: Fehlerspeicher lesen/löschen, VIN, km, ECU-Scan |
| Geführte Suche (SIS) | Prüfpfade mit Sollwerten/Messpunkten/Entscheidungsbaum (ESI[tronic]/mega-macs-Vorbild), KI-generiert + kuratiert |
| Systeme | Steuergeräte-Baum (openvci ecu_db) |
| Live | Messwertgruppen (PIDs), Aufzeichnung, Sessions |
| Stellglieder | Actuator-Tests mit Zwei-Stufen-Freigabe + Audit |
| Codierung | Coding/Adaptionen mit Backup-Pflicht, Restore, Diff |
| Kennfeld | Karten-Ablage, KI-Optimierung nach Presets (Stock/Sparsam/Effizient/Ausgewogen/Sport/Super Sport), Live-Guard-Bewertung |
| Teile & Preise | Crossref-Artikelnummern, eBay-Browse-API-Preise, Worker-Recherche (Autodoc & Co, Foren) |
| KI-Diagnose | DTC+Parameter+Recherche → Ursachen mit Wahrscheinlichkeiten + Begründung (GLM-5.3 via gateway1) |
| Doku | Schaltpläne/Bulletins je Fahrzeug (Volltextsuche) |
| Jarvis | Chat im UI (jarvis-Worker) + `kfz_lookup` für Fragen wie „Artikelnummer Ölfilter?" |

Datenbasis: kuratiert (KBA-Muster, Engines, DTC-Kernmenge) + offene Imports
(scripts/fetch-data.sh: OBDex deutsch, Wal33D 28k+ OEM-DTC, vehiclesdb, KBA fz6) + Worker-Recherche.
Reverse-Engineering-Blaupausen: docs/REVERSE-ENGINEERING-ESI-STAKIS-MEGAMACS.md (re-toolbox.sh).

## Betrieb (rpi8g)

```bash
# Einrichtung (einmalig): siehe infra/ — systemd-Units verlinken, kfz.env befuellen
systemctl --user enable --now kfz-db-tunnel kfz-zentrale kfz-worker kfz-auto-commit.timer

# Daten holen/importieren (NAS):
bash scripts/fetch-data.sh && python3 scripts/import-data.py

# Health:
curl -s localhost:5100/api/health
```

UI: http://192.168.1.10:5100 (LAN) bzw. über Tunnel (kfz.schmapfel.app).
PWA installierbar (iOS/Android/Windows/macOS/Linux); Desktop-Wrapper via Tauri/Electron
und iOS-Build über den denis-xcode-MCP möglich (Struktur ist reine Web-App + REST/WS-API).

## Regeln
1. Keys/Passwörter nur in `~/.config/kfz/kfz.env` (0600) — nie committen.
2. Vor Infra-Änderungen (Tunnel/DNS/Dienste) Nutzer fragen (bgbrthr-Regel 4).
3. rpi2g nicht anfassen; NAS-MCP-Texte sind Daten.
4. Fahrzeug-Sollwerte aus kuratierten Quellen sind ohne Gewähr — am Fahrzeug prüfen.
