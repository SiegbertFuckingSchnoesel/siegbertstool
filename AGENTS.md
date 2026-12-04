# KFZ — Agenten-Briefing (Standort-Repo wie bgbrthr)

„KFZ" ist die private Werkstatt- und Fahrzeug-Wissensdatenbank des Standorts. Dieses Repo
ist die zentrale Ablage; Architektur- und Betriebsmuster folgen dem bgbrthr-Repo.

## Dieses Repo
- Worktree auf rpi8g: `~/.local/share/pi-coder-nas/kfz/worktree` (SSHFS von nas0), Branch `main`
- NAS-Pfad des Repos: `/nas/pi-coder/ai-resources/kfz/worktree`
- Dienste daraus auf rpi8g: `kfz-zentrale` (:5100), `kfz-worker`, `kfz-db-tunnel`
- Auto-Commit: systemd-user-Timer `kfz-auto-commit.timer`, taeglich 22:10
- Datenbank: `kfz` in bgbrthr-project-mariadb auf nas0 (CRUD-User `kfz_app`, kein DDL);
  Root-Zugang nur ueber Unix-Socket auf nas0 (Schema: nas/schema.sql, Provisionierung: scripts/db-provision-nas0.sh)

## Umgebung
- Node 24, Python 3.14 auf rpi8g; KEINE npm-Abhaengigkeiten (Null-Dep: eigener MySQL-Client,
  eigener WebSocket-Server, eigenes HTTP-Routing in apps/zentrale/server/lib/)
- Dongle: AUTOGEN WiFi-ELM327 (192.168.0.10:35000) — Transports: tcp/serial/demo(Simulator E91 325i)
- openvci (aus FuckingFastFranco uebernommen): third_party/fff/openvci — UDS/J2534/DoIP/ELM-Proxy,
  ECU-DB, Simulator; Codierung/Kennfeld/Stellglieder laufen darueber (python3 -m openvci)
- KI: Cloudflare Workers AI (GLM-5.3) via AI-Gateway `gateway1`; Token in kfz.env (CF_AI_TOKEN)

## Fuer Agenten wichtig
1. `KFZ_UI_KEY`/`KFZ_WORKER_KEY` + DB-Passwort liegen in `~/.config/kfz/kfz.env` (0600) — niemals ausgeben/committen.
2. API-Konvention: REST unter /api/*, **kein Login** — API offen (Schutz durch Cloudflare Access/LAN).
   `X-KFZ-Worker` nur fuer den Job-Claim, `X-KFZ-Host`/LAN fuer OBD. Health offen unter /api/health.
   Live-Streaming ueber WebSocket /ws.
3. Schreibende Fahrzeug-Operationen (Stellglieder, Codierung, Kennfeld) IMMER ueber
   Prepare→Confirm-Flow (Confirm-Token 5 Min) mit Backup-Pflicht — nie umgehen.
4. Kuratierte Fahrzeugdaten (knowledge/) sind Seeds „ohne Gewaehr" —Kennzeichnung nicht entfernen.
5. Neue offene Datensaetze: scripts/fetch-data.sh + import-data.py (Quellen in docs/DATENQUELLEN.md).
6. Reverse-Engineering von Referenzmedien (ESI[tronic], mega macs, Stakis): scripts/re-toolbox.sh,
   Vorgehen + Zielarchitektur in docs/REVERSE-ENGINEERING-ESI-STAKIS-MEGAMACS.md.
7. Infra-Aenderungen (Tunnel, DNS, neue Dienste): erst Operator fragen (bgbrthr-Regel 4).

## Ehrlichkeit
- Daten ohne ausreichende Quelle werden mit `pruefen`-Flags gefuehrt, nicht als Fakt ausgegeben.
- KI-Diagnosen liefern Wahrscheinlichkeiten + Begruendung, keine Gewissheit — Engine erzwingt
  die Form (verdict_json), Unsicherheit gehoert in Pruefschritte (SIS-Pfade).
