# Reverse Engineering & Nachbau: Bosch ESI[tronic] · Stakis · GUTMANN mega macs

Stand: 30.11.2026 — Projekt: KFZ-Zentrale (privat, NAS-lokal). Ziel: die in den drei
Referenzsystemen enthaltenen **Funktionssysteme** identifizieren, nach den Vorbildern
unter einem Dach (KFZ-Zentrale) nachbauen — und die Analyse-Pipeline aus
FuckingFastFranco (`third_party/fff/referenz-tools-analyse`) als RE-Werkzeug generalisieren.

> Nutzungsrahmen: privater Nachbau fuer die eigene Werkstatt. Die RE-Pipeline ist die
> aus FFF bewaehrte (carve/strings/PE/zip-listing). Sobald Installationsmedien/Dumps der
> Referenzsysteme vorliegen, laufen sie durch dasselbe Schema (siehe 4).

---

## 1) Funktionale Blueprint der Referenzsysteme

### Bosch ESI[tronic] (KTS-Hardware + Software)
| ESI-System | Funktion | KFZ-Gegenstueck (Dach) |
|---|---|---|
| **SIS** (Service-Informations-System) | Gefuehrte Fehlersuche: Symptom/Fehlercode -> Pruefschritt-Kette mit Sollwerten, Messpunkten, Entscheidungen | ✅ `modul-sis` (NEU): gefuehrte Diagnose-Pfade (KI-generiert + kuratiert), `sis_procedures/sis_steps`, Pruefschritte mit Sollwert/Pruefmittel/Verzweigung |
| **KTS-Diagnose** | Steuergeraete-Diagnose: Fehlerspeicher, Istwerte, Stellglieder, Adaptionen, Codierungen | ✅ `modul-diagnose` (OBD/UDS via openvci + eigene ELM327-Schicht) — Stellglieder/Codierung fertig, Adaptionen ergaenzt |
| **Fahrzeugidentifikation** | HSN/TSN, Typsuche, Motorcode, Systembaum Motor/Getriebe/ABS/… | ✅ `modul-fahrzeuge` + KBA + `modul-systeme` (NEU): Steuergeraete-Baum aus openvci ecu_db + live ECU-Scan |
| **Servicedaten** | Fuellmengen, Intervalle, Anzugsdrehmomente, Oelfreigaben, Zuendkerzen-/Filterdaten | ✅ `modul-service` (Fuellmengen/Freigaben/Service-Paket fertig) |
| **Schaltplaene** | Stromlaufplaene je Fahrzeug/System | 🆕 `modul-doku`: Ablage je Fahrzeug/System (knowledge_docs, Kategorie `schaltplan`), Dateiablage + Viewer-Anbindung |
| **Teile/Arbeitswerte** | Ersatzteilzuordnung, Arbeitszeitwerte | ✅ `modul-teile` (Crossref/eBay/Worker) + `arbeitswerte_min` im Journal (Feld vorhanden) |
| **Messgeraete-Integration** | Multimeter/Oszilloskop am KTS | 🔌 vorbereitet: Live-Monitoring + openvci-Messkanäle; USB-Scope-Anbindung als Erweiterung |

### GUTMANN mega macs (Testman/SI-Check-Familie)
| mega-macs-System | Funktion | KFZ-Gegenstueck |
|---|---|---|
| **Menuegefuehrte Fahrzeugwahl** | Marke -> Modell -> Motor -> Baujahr | ✅ Fahrzeuge + KBA/Ölfinder-Suche |
| **Systemauswahl-Baum** | Motor/Getriebe/Fahrwerk/Komfort … je ECU mit Istwertgruppen | ✅ `modul-systeme` (NEU) + Live-Monitoring mit PID-Gruppen (Messwertgruppen-Anordnung wie mega macs) |
| **Gefuehrte Pruefprogramme** | SI-Check: schrittweise Anleitung mit Soll/Ist-Vergleich | ✅ `modul-sis` (NEU, gleiche Engine) |
| **Adaptionen/Grundeinstellungen** | Kanalwerte lesen/schreiben, Anlernprozeduren | ✅ `modul-codierung` + 🆕 Adaptionen-Ansicht (UDS 2E/31-Routinen ueber openvci) |
| **Geraete-Update/Datenpflege** | Update-Server, Fahrzeugdateien | ✅ fetch-data/import-data (offene Datensaetze) + Worker-Recherche statt Vendor-Update-Server |

### Stakis (referenzierte Werkstattsoftware — gefuehrte Service-/Diagnose-Systematik)
Blueprint-Anwendung identisch: **Fahrzeug -> System -> Funktion -> gefuehrter Pruef-/
Serviceablauf**. Solange keine Installationsmedien vorliegen, wird das Funktionssystem
"SIS-aehnliche gefuehrte Ablaeufe" als gemeinsames Muster aus ESI/mega macs abgedeckt.
Sobald Medien existieren: Abschnitt 4 anwenden, Ergebnis fließt in `sis_procedures`
(Kategorie `stakis`) und die System-Baum-Daten.

---

## 2) Das Dach: Modul-Landkarte der KFZ-Zentrale

```
KFZ-Zentrale (rpi8g :5100)
├── modul-fahrzeuge   (Identifikation: HSN/TSN, VIN vPIC, Motorcode, Halter, km)
├── modul-systeme     (Steuergeraete-Baum: openvci ecu_db + ECU-Scan + Systemgruppen)
├── modul-diagnose    (Fehlerspeicher lesen/loeschen, Freeze-Frame, ECU-Scan)
├── modul-messung     (Live-Istwerte in Messwertgruppen, Aufzeichnung, Sessions)
├── modul-stellglieder(Actuator-Tests: 2-Stufen-Freigabe, Audit-Log)
├── modul-codierung   (Coding + Adaptionen; Backup-Pflicht; Restore)
├── modul-sis         (GEFUEHRTE FEHLERSUCHE: Pruefpfade mit Sollwerten/Entscheidungen)
├── modul-service     (Wartungsregeln, Fälligkeit, Service-Paket: Teile+Oel+Drehmomente)
├── modul-oelfinder   (Freigaben->Produkte, Fuellmengen, Viskositaeten)
├── modul-teile       (Crossref-Artikelnummern, eBay-Preise, Worker-Recherche)
├── modul-ki          (Diagnosen mit Wahrscheinlichkeiten; SIS-Pfad-Generator)
├── modul-doku        (Schaltplaene/Handbuecher/Hesteller-Bulletins je Fahrzeug/System)
└── modul-jarvis      (Sprach-/Chat-Assistent auf ALLE Module, inkl. kfz_lookup)
```

## 3) SIS-Engine: Datenmodell & Ablauf (Nachbau des ESI-Prinzips)

Tabellen (schema.sql ergaenzt):
- `sis_procedures` — Kopf: Fahrzeug(-typ), System/ECU, Einstieg (DTC/Symptom/Aufgabe),
  Quelle (`ki|kuratiert|esi-vorbild|stakis-vorbild|megamac-vorbild`), Status.
- `sis_steps` — Schritte: Nr, Text (Was tun), messpunkt (Wo messen), sollwert,
  pruefmittel (Multimeter/CLAMP/Manometer/Diagnosegeraet), entscheidung
  (JSON: [{wenn Sollwert erfuellt -> weiter zu Schritt X}, sonst -> Schritt Y/Abbruch/Ergebnis Ursaache Z]).

Ablauf:
1. Einstieg: DTC aus Fehlerspeicher, Symptomtext oder Wartungsaufgabe.
2. `POST /api/sis/start` — KI (GLM-5.3) erzeugt aus Wissen+Recherche einen Pruefpfad
   (SIS-Stil: nummerierte Schritte, Sollwerte, Messpunkte, Entscheidungsbaum);
   Worker-Kennzeichnung `quelle:"ki"`, jede Kuration macht daraus `kuratiert`.
3. Gefuehrtes Abarbeiten in der UI: Schritt -> Messwert eintragen (`POST /api/sis/step/:id/result`)
   -> Engine folgt der Verzweigung, loggt Soll/Ist in `sis_steps.ergebnis`.
4. Abschluss: Ursache(n) + Massnahmen; Uebernahme als `diagnoses`-Eintrag und
   Arbeitsjournaleintrag; Lernspeicher (Wissen) fuer naechste Pfade.

## 4) RE-Pipeline (generalisiert aus FuckingFastFranco referenz-tools-analyse)

Verarbeitung neuer Referenzmedien (ESI[tronic]-DVDs/Updates, mega macs PC-Software,
Stakis-Builds, KTS/mega-macs-Firmware-Dumps):

```
scripts/re-toolbox.sh <medium-oder-verzeichnis> <projektname>
  1. Inventar: filetypes-extracted, tree, du (wie FFF tree.txt/filetypes-extracted.txt)
  2. Container: zip-listing (zip, cab, msitran), InnoSetup/InstallShield-Extraktion,
     sfx-filetable (7z/Rar/Installer-Carving wie FFF sfx-records.txt)
  3. Binaries: strings (ASCII/UTF-16), PE-Analyse (Imports: FTDI/USB-Serial/CAN-Treiber),
     DLL-Exports (pexports), mzmap (wie ecuflasherv2-mzmap.txt)
  4. Protokoll-Spuren: Strings nach CAN/ISO-TP/K-Line-Mustern (ST/AT-Commands? KWP?
     0x10/0x27/0x3E Services), Ini/Config (dpflash-ini-Head-Muster), Sprachdateien
  5. Datenbanken: SQLite/MS-Access (mdbtools)/Firebird — SIS-Texte, Fahrzeugtabellen,
     Messwert-Definitionen extrahieren -> knowledge/vendor/<projekt>/
  6. Bericht: reports/<projekt>-<datum>.md (Befundlage wie FFF referenz-tools-analyse)
```

Erwartete Ausbeute je System (hypothese, zu verifizieren):
- ESI[tronic]: SIS-Prueftexte + Fahrzeugdaten in Firebird/Access; KTS-Protokoll
  (USB-Seriell + proprietaere Frames — DLL-Import-Analyse FTD2XX vs. eigener Treiber).
- mega macs: Fahrzeug-/Messwerttabellen (oft Firebird embedded), Guide-Texte,
  Interface-Protokoll (BlueTooth/USB-Serie; Frames ueber Strings rekonstruierbar).
- Stakis: Build-Container + Guided-Steps + evtl. eigene ECU-Adressierung.

Ergebnis-Integration: gefundene Fahrzeug-/Sollwert-/Pruefdaten werden als
`kuratiert`-Saetze (Fuellmengen, Sollwerte, Pruefpfade) uebernommen und im
Wissen mit Herkunft markiert; Protokollbefunde fliessen in openvci-Profile
(ecu_db.json: Adresse/Protokoll je Steuergeraet).

## 5) Offene Punkte / Reihenfolge

1. ✅ SIS-Engine + System-Baum implementiert (30.11.)
2. ✅ Adaptionen-Ansicht ergaenzt (30.11.)
3. ⏳ RE-Medien bereitstellen (ESI-DVDs, mega macs PC-Software, Stakis-Build) -> `scripts/re-toolbox.sh`
4. ⏳ Schaltplan-Ablage fuellen (PDFs/Bilder je Fahrzeug -> modul-doku)
5. ⏳ KTS/mega-macs-Hardware-Protokolle nach Befunden in openvci ergaenzen
