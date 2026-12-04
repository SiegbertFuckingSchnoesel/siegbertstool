# API-Integrationen — KFZ-Zentrale (Recherche 30.11.2026)

Pro Projektziel: verfuegbare APIs, Status, Freischaltung. Standards: Keys nur als 0600-Datei
bzw. Worker-Secret (nie im Repo/Log/Chat). Jede Integration ist im Worker/Zentrale als Provider
hinterlegt und aktiviert sich, wenn der Key in `~/.config/kfz/kfz.env` steht.

## 1) Fahrzeugsuche (HSN/TSN, VIN, Motorcode)

| API | Status | Key | Nutzung |
|---|---|---|---|
| **NHTSA vPIC** | ✅ integriert | keiner | VIN-Decoding (WMI, Modell, Motor, Antrieb) + Recall-Abfrage je VIN. `server/api/knowledge.js` -> `POST /api/vin/decode`, `GET /api/vin/recalls`. Antworten werden in DB gecacht (Tabelle `settings`, Key `vpic_cache`). |
| **KBA FZ6-XLSX** | ✅ integriert | keiner | Offizielles HSN/TSN-Register (fz6_2024.xlsx, kba.de) — Import via `scripts/fetch-data.sh` |
| **vehiclesdb** | ✅ integriert | keiner | CC-BY-4.0-Modellstamm (19.282 Modelle, 933 Marken) — Import via `scripts/fetch-data.sh` |
| **DIMO** | 📋 vorbereitet | optional (kostenlos) | Verbundene-Fahrzeug-Daten (km, Standort, Kraftstoff). Free-Tier; Client-Credentials in kfz.env -> Worker-Workflow `dimo-sync`. Setup: dimo.com -> Developer -> API-Key |
| Smartcar | 📋 dokumentiert | $39/Monat | Kommerzielle Fahrzeug-Telematik (OEM-gekoppelt) — nur falls DIMO nicht reicht |

## 2) Servicedaten, Fuellmengen, Oele, Freigaben (neu: 30.11.)

| API | Status | Nutzung |
|---|---|---|
| **Liqui-Moly-OelFinder-Struktur** | ✅ nachgebaut | Eigener OelFinder: Fahrzeug -> OEM-Freigabe (dexos2, MB 229.x, VW 50x, BMW LL, ACEA) -> passende Produkte+Artikelnummern aus `knowledge/oel/` (Seed: E91/N52, erweiterbar). UI wie beim LM-OElfinder: Marke/Modell/Motor -> Ergebnisliste mit Viskositaet/Fuellmenge. |
| **findservicehistory.de** | ✅ Worker-Workflow | Wartungsplan-Rechner je Marke/Modell/Baujahr — Worker-Workflow `service-research` (Scraping, private Nutzung) belegt/aktualisiert `knowledge/service/plans/` |
| **proxyparts.de / motorcodes.de** | ✅ Worker-Workflow | Motorcode-Suche je Modell (Baujahre, Zylinder) — Workflow `enginecode-research` |
| TecDoc/TecAlliance | 📋 dokumentiert | Der Branchenstandard fuer Teile+Reparaturdaten; Jahreslizenz, Preis auf Anfrage (shop.tecalliance.net). Upgrade-Pfad, sobald gewuenscht; guenstigere Alternative: mecaparts.app |
| Haynes/ALLDATA/Autodata | 📋 dokumentiert | Kommerzielle Reparaturdaten-Plattformen (Web-Session, keine oeffentlichen APIs) — manuelle PDF/HTML-Ablage im Wissen (Import: knowledge_docs) bleibt der Weg |

## 3) Teile + Preisvergleich (Autodoc & Co)

| API | Status | Key | Nutzung |
|---|---|---|---|
| **eBay Browse API** | ✅ integriert | Developer-Keyset (kostenlos, 5.000 Calls/Tag) | Echter Preisvergleich: `/item_summary/search?q=<OE-Nummer>` -> Preise, Zustaende, Versand. Worker-Workflow `price-check`. Setup: developer.ebay.com -> App -> Keyset in kfz.env (EBAY_CLIENT_ID/EBAY_CLIENT_SECRET) |
| **Autodoc/ATU/kfzteile24** | ✅ Worker-Workflow | keiner | Preis-Krawl je Artikelnummer (private Nutzung, robots-tolerant, 1 Req/2s, UA-Header) — Provider-Plugin im Worker, Ergebnisse in `part_prices` |
| **Google Shopping (SerpAPI)** | 📋 optional | 100 Suchen/Monat gratis | Fallback-Preisquelle; SERPAPI_KEY in kfz.env |
| Kleinanzeigen/eBay-Kleinanzeigen | ✅ Worker-Workflow | keiner | Gebraucht-Preis-Richtwerte je Teil (Scraping) |
| **TecDoc-Daten via mecaparts** | 📋 dokumentiert | Demo/Preis auf Anfrage | Teilestamm mit OE-Nummern-Zuordnung |

## 4) Foren + Herstellerdokumente (KI-Diagnose-Futter)

| API | Status | Key | Nutzung |
|---|---|---|---|
| **DuckDuckGo HTML** | ✅ Default | keiner | Worker-Websuche (html.duckduckgo.com/html/?q=) — immer verfuegbar, 1-2 s Delay, Cache in DB (`knowledge_docs` bzw. Job-Result) |
| **Tavily** | ✅ integriert | TAVILY_API_KEY (1.000 Credits/Monat gratis) | LLM-optimierte Suchergebnisse; wenn Key in kfz.env -> Worker nutzt Tavily statt DDG. Setup: tavily.com |
| **Brave Search** | 📋 integriert | BRAVE_SEARCH_API_KEY (ab $5) | Alternative Suche; $5/1.000 — nur wenn gewuenscht |
| **Google Custom Search JSON** | 📋 integriert | GOOGLE_CSE_KEY + GOOGLE_CSE_CX (100/Tag gratis) | Hochwertige Suche; Setup: console.cloud.google.com -> Custom Search API + Programmierbare Suchmaschine (Web) |
| **Reddit API** | ✅ integriert | keiner (read-only OAuth oder Public-Endpoints) | Kfz-Subreddits (r/BMW, r/MechanicAdvice…) — Diagnose-Referenzfaelle |
| FabuCar.AI | ⏳ angefragt | API auf Anfrage | Anfrage am 30.11. per Gmail an user@example.com versendet (s. FABUCAR-API-ANFRAGE.md); Integration als Diagnose-Provider vorbereitet |

## 5) KI-Diagnose

| API | Status | Nutzung |
|---|---|---|
| **Cloudflare Workers AI (GLM-5.3 via gateway1)** | ✅ integriert | Kern-KI: Diagnose mit Wahrscheinlichkeiten + Begruendung, Kennfeld-Optimierung. Token: ~/.config/opencode/cf_token auf rpi8g (nur Workers-AI-Scope) |
| **model-orchestra Worker** | ✅ integriert | Mehrmodellige Verifikation einer Diagnose (Council) — interne API mit x-jarvis-key |
| FabuCar.AI | ⏳ angefragt | s.o. |
| OpenRouter/Gemini/Groq | 📋 vorbereitet | Keys in kfz.env -> modelfabrik-Pattern (Provider-Routing) |

## 6) OBD / Diagnose / Kennfeld / Codierung

| Weg | Status | Nutzung |
|---|---|---|
| **AUTOGEN WiFi-OBD2 (ELM327 v1.5, 192.168.0.10:35000)** | ✅ integriert | Primaer-Dongle: offene openvci-Engine (third_party/fff/openvci) + eigene ELM327-Schicht (apps/zentrale/server/obd) |
| **openvci (J2534/DoIP/UDS/ELM-Proxy)** | ✅ integriert | Stellglieder, Codierung, Kennfeld, ECU-Scan, Simulator — third_party/fff/openvci |
| NHTSA Recalls | ✅ integriert | Rueckrufe je VIN (Free API) |

## Konfiguration (kfz.env auf rpi8g, 0600)

```
# --- vorhanden & aktiv ---
KFZ_DB_HOST=127.0.0.1  KFZ_DB_PORT=33007  KFZ_DB_USER=kfz_app  KFZ_DB_PASS=...  KFZ_DB_NAME=kfz
KFZ_UI_KEY=<random>        # Schutz API+UI (Header X-KFZ-Key)
KFZ_WORKER_KEY=<random>    # Worker <-> Zentrale
CF_AI_TOKEN=<aus ~/.config/opencode/cf_token>
CF_AI_GATEWAY=gateway1  CF_AI_MODEL=@cf/zai-org/glm-5.3
JARVIS_UI_KEY=<aus ~/jarvis-voice/jarvis_ui_key.txt>   # jarvis_chat-Proxy + kfz_lookup fuer Jarvis

# --- optional (aktivieren durch Eintragen) ---
TAVILY_API_KEY=            # 1.000/Monat gratis
EBAY_CLIENT_ID=  EBAY_CLIENT_SECRET=     # 5.000/Tag gratis (Browse API)
SERPAPI_KEY=               # 100/Monat gratis
GOOGLE_CSE_KEY=  GOOGLE_CSE_CX=          # 100/Tag gratis
BRAVE_SEARCH_API_KEY=      # ab $5
DIMO_API_KEY=
```

## Quellen-Datenschutz

Alles nur fuer private Nutzung; keine gewerbliche Weitergabe der Daten; Credits/Lizenzen der
Einzelquellen in `docs/DATENQUELLEN.md`. Caches und Krawler bleiben lokal auf NAS/rpi8g.
