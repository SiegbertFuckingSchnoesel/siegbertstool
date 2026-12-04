# openvci J2534-DLL (Windows-Seite)

Diese DLL macht den openvci-Daemon für Windows-Diagnosesoftware nutzbar,
die J2534-PassThru-Geräte unterstützt (z. B. **ODIS Service im PassThru-Modus**,
**XENTRY Pass Thru**, viele aftermarket Programme).

```
┌────────────────────────────┐        ┌──────────────────────────────┐
│ Windows-Diagnose-Software   │        │ Linux-Laptop / gleiche Maschine│
│  lädt OpenVCI_J2534.dll     │  TCP   │  openvci serve                │
│  (J2534-API) ──────────────┼───────►│  (Standardport 55555)         │
└────────────────────────────┘ 55555  │  → ELM327-WiFi-Adapter         │
                                     └──────────────────────────────┘
```

## Status

Funktionierendes **Gerüst**: die komplette J2534-1-API-Oberfläche ist
implementiert und leitet an den Daemon weiter. Es wurde noch **nicht** unter
echter Windows-/ODIS-/XENTRY-Installation validiert. Host/Port sind per
Umgebungsvariable konfigurierbar (`OPENVCI_HOST`, `OPENVCI_PORT`, Standard
`127.0.0.1:55555`).

## Bauen

Visual Studio Developer Prompt:

```
cl /LD /O2 OpenVCI_J2534.c ws2_32.lib /Fe:OpenVCI_J2534.dll
```

oder MinGW-w64 (cross-build unter Linux möglich):

```
x86_64-w64-mingw32-gcc -shared -O2 -o OpenVCI_J2534.dll OpenVCI_J2534.c -lws2_32
```

## Registrieren (J2534-Software findet Geräte über die Registry)

`.reg`-Datei (32-Bit-DLL → Wow6432Node verwenden, 64-Bit-DLL → normal):

```
Windows Registry Editor Version 5.00

[HKEY_LOCAL_MACHINE\SOFTWARE\WOW6432Node\PassThruSupport.04.04\FuckingFastFranco]
"Name"="FuckingFastFranco"
"DLLPath"="C:\\openvci\\OpenVCI_J2534.dll"
"ConfigApplication"="FuckingFastFranco"
"FunctionCartridge"="FuckingFastFranco"
```

Danach erscheint das Gerät in der Auswahlliste der J2534-Software als
**„FuckingFastFranco"**.

## Benutzung mit ODIS Service (PassThru-Modus)

1. Auf demselben Rechner (oder im Netzwerk): `openvci serve` starten und den
   ELM327-Adapter verbinden lassen.
2. ODIS starten → VCI-Auswahl → **„FuckingFastFranco"**.
3. ODIS meldet beim Verbindungsaufbau VCI-Fähigkeiten über J2534 (Protokoll-
   Abfragen, Batteriespannung via IOCTL READ_VBATT …).

**Wichtig:** ODIS unterstützt PassThru offiziell primär für die Diagnose
emissionsrelevanter Steuergeräte; für Codieren/Flashen empfiehlt VW validierte
J2534-Geräte. Ein ELM327 über WiFi ist langsam (halb-duplex, ~10–30 Hz) – für
Fehlerspeicher/Live-Daten ausreichend, für Flash-Programmierung ungeeignet.

## Benutzung mit XENTRY Pass Thru (Mercedes)

XPT erkennt J2534-Geräte ebenfalls über `PassThruSupport.04.04`. Gleiche
Registrierung, danach in XENTRY „Pass Thru Device" = **FuckingFastFranco**
wählen. XPT deckt CAN-Fahrzeuge ab (EU: Euro-5/6-zertifizierte Modelle).
