# Serviceanzeige-Rückstellung (OBD oder Anleitung)

Übersicht je Hersteller: erst OBD-Weg (wenn verfügbar), sonst Anleitung am Kombi-Instrument.
Privater Werkstattgebrauch; Reihenfolge immer: Fehlerspeicher prüfen → Wartung DURCHFÜHREN → erst dann Rückstellung.

## BMW (E-Serie: E46/E60/E90/E91 — CBS)
- **OBD (bevorzugt):** Steuergerät KOMBI → „CBS-Rückstellung" → Ölservice/Inspektion/Zeitintervall → auf „ja" setzen.
  Über openvci (UDS auf KOMBI 0x600/0x610 je Modell) oder Werkstattgerät; im KFZ-UI: Diagnose → „Serviceanzeige zurückstellen".
- **Ohne OBD (Instrument):** Zündung St. 1, Tacho-Reset-Taste gedrückt halten, „RÜCKSTELLUNG?" erscheinen lassen,
  Ölservice wählen, lange drücken bis „Rückstellung?" → bestätigen. (E60/E90:DBC-Taster am Blinkhebel + BC-Taste.)

## VW / Audi / Seat / Skoda
- **OBD:** Instrument (STG 17) → Anpassung → Kanal 02 „Service-Reset" / „SIA zurücksetzen" → Wert 0 speichern
  oder Adaptionskanäle „Ölwechsel-Intervall" neu belegen (Werkstattgerät/openvci).
- **Instrument (ohne OBD):** Zündung aus, Tageskilometerzähler-Reset gedrückt halten + Zündung an →
  „ÖL" / „INSP" blinkt → Reset halten bis „---" erscheint. Golf/Passat B6+ über BC-Menü „Service zurücksetzen".

## Mercedes-Benz (W169/W204/W212)
- **Instrument:** Zündung St. 2, am Kombi: „Service" Menü wählen (Pfeiltasten am Lenkrad) →
  „Bestätigung Serviceübersicht" → Assyst-Zähler zurücksetzen. Werkstatt: XENTRY/„Quick test" → Service menu.
- **OBD:** STG Kombi → Adaptionskanäle „Assyst" (Serviceintervall-Anzeige) zurückstellen.

## Opel
- **Instrument (klassisch, Astra J):** Zündung aus, Pedal BREMSE voll treten + Zündung an (ohne Start),
  Schalter am Blinkerhebel halten, „ÖL" → Reset. Astra J+ über Menü des Kombi-Instruments.
- **OBD:** STG „Body Computer"/Kombi → „Oil Life"-Reset.

## Ford
- **Instrument:** Zündung an, Bremse treten, über Lenkradtasten ins Menü → „Oil Life" → Reset halten (100 %).
- **OBD (openvci):** IPC-Modul Adaptive Reset „Oil Life Monitor".

## Toyota / Lexus
- **Instrument (Maintenance Required Reset):** Zündung aus, km/Trip A zeigen, Zündung an halten des
  Trip-Reset-Knopfes bis „MAINT REQD" erlischt/Odometer 0000.
- **OBD:** Kombi-Reset pro Interval-Typ über Techstream; openvci: STG Kombini.

## Hinweise
1. Bei Fahrzeugen mit **CBS/flexiblen Intervallen** (BMW/Mercedes): nach Ölwechsel zusätzlich
   „Ölqualität"/„Arbeitswert" im Motorsteuergerät prüfen (adaptive Sensoren).
2. Nach Rückstellung: Anzeige prüfen (Anzeige auf max Intervall), Fehlerspeicher neu auslesen.
3. Wenn OBD-Weg fehlschlägt: Anleitung oben — KFZ-UI zeigt diese Seite im Diagnose-Bereich.
