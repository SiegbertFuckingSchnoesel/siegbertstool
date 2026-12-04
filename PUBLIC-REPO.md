# Öffentlicher Quellcode-Stand

Dieses Repository ist die öffentliche Ausgabe der privaten Werkstatt- und
Fahrzeug-Wissensdatenbank „S!ΞGßΞЯTST00L". Enthalten ist der Anwendungscode
(Server, PWA-Client, Android-WebView, Worker, Skripte, Infra-Vorlagen).

Bewusst **nicht** enthalten:
- `knowledge/vendor/` — lizenzierte/umfangreiche Diagnose-Datenpakete
- persönliche Zugangsdaten, E-Mail-Adressen und interne Kontaktanfragen
- Build-Artefakte (`dist/`, APK)

Konfiguration erfolgt über Umgebungsvariablen, siehe `infra/kfz.env.example`.
Kein Login: Die API ist offen und muss durch Cloudflare Access oder das LAN
geschützt werden.
