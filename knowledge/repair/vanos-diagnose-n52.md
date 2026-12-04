# VANOS-Diagnose BMW N52 (E90/E91) — Fehlercode 2A82/2A87

**Kontext:** VANOS = variable Nockenwellen-Spreizung (Einlass/Auslass separat über Öldruck-Stellglieder).
Fehler 2A82 „VANOS Einlass: Stellposition nicht erreichbar" tritt auf bei Ölmangel, verharzten
Stellgliedern oder defektem Stellmotoren-Relais. 2A87 = Auslass analog.

## Schnelldiagnose (10 min)
1. **Ölstand/Ölzustand:** Motoröllevel korrekt? Öl nach Intervall frisch (LL-01)?
   VANOS ist hochempfindlich für altes/zu wenig Öl — häufigste Ursache!
2. **Kaltstarttest:** Motor kalt starten, bei 1200 rpm kurz Gasstöße — rasselt/klackt es am
   Zylinderkopf vorne (Öldruckstöße)? → Rassel = Stellglied-Zähne/Hydraulik verschmutzt.
3. **Live-Daten (Diagnose → Live):** Drehzahl 2000 konstant, VANOS-Soll vs. Ist-Position prüfen
   (Modul DME, Kenngrößen „VANOS Einluss Spreizung Soll/Ist"): Differenz > 5 ° kW → Stellglied hakt.
4. **Öldruck:** Minimaldruck am Warmmotor > 1,5 bar bei Leorlauf (Manometer an Öldruckschalter).

## Reparaturschritte (Werkstattpfad)
1. Ölservice DURCHFÜHREN (siehe Anleitung Oelservice) — 30 % der Fälle erledigt.
2. VANOS-Stellglieder-Reinigung: Einlass-Stellglied (unten an Nockenwellenverlängerung) mit
   „VANOS-Stellmuttern-Repair-Kit" (beachtete Verschraubung, Ratsche, VE-Anleitung)
   — Öldruckkanäle durchspülen, Zähne fetten (sauber, ohne an Zahnflächen zu überschmieren).
3. Relais/Ventil der VANOS-Steuerung prüfen: Stecker-Kontakte, Spannungsversorgung (Diagnose).
4. Fehlerspeicher löschen (KFZ-UI → Diagnose), Testfahrt ≥ 15 min mit Lastwechseln.
5. Fehler wieder da → Stellglied oder Nockenwellensensor austauschen (Nockenwellensensor
   Einlass = Fehler 2A94 — nicht mit 2A82 verwechseln).

## Kostenschätzung (privat)
- Ölwechsel + Reinigung: 60-120 € Material
- Repair-Kit Stellmuttern: ≈ 25-45 € (2 Stück)
- Stellglied neu: 180-350 € je Seite (EU-Teil vs. OE)
