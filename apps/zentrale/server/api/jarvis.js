// KFZ-Zentrale — API: Jarvis-Bridge
// 1) Chat-Proxy: das KFZ-UI spricht mit dem jarvis-Worker (x-jarvis-key bleibt serverseitig)
// 2) kfz_lookup-Endpoint: Jarvis (als Werkzeug im bgbrthr-Worker) fragt hier ab —
//    "Artikelnummer Oelfilter?", "Stell mir den anfallenden Service zusammen", Oel-Freigaben, DTC-Bedeutungen.
'use strict';
const { sendJson, readJson } = require('../lib/http');
const cfg = require('../config');
const { servicePackage } = require('./service');
const { kbaLookup, engineLookup, dtcLookup, oelFinder, decodeVinLocal, findKbaEntry, crossrefSearch } = require('./knowledge');

async function jarvisChat(text, ctx) {
  if (!cfg.jarvis.key) throw new Error('JARVIS_UI_KEY fehlt (kfz.env)');
  const res = await fetch(cfg.jarvis.url + '/chat', {
    method: 'POST',
    headers: { 'content-type': 'application/json', 'x-jarvis-key': cfg.jarvis.key },
    body: JSON.stringify({ text: String(text || '').slice(0, 800) }),
    signal: AbortSignal.timeout(60_000),
  });
  if (!res.ok) throw new Error('jarvis ' + res.status);
  return await res.json();
}

// Intents fuer Jarvis' kfz_lookup-Tool: naturelliche Fragen -> strukturierte Antwort
function resolveLookup(query, db) {
  const q = String(query || '');
  const ql = q.toLowerCase();

  // VIN?
  const vinM = q.match(/\b[A-HJ-NPR-Z0-9]{17}\b/);
  if (vinM && /vin/.test(ql)) return { typ: 'vin', daten: decodeVinLocal(vinM[0]) };

  // DTC-Code?
  const dtcM = q.match(/\b([PCBU][0-3][0-9A-F]{3})\b/i);
  if (dtcM && /(fehler|dtc|code|bedeutet|meaning)/.test(ql)) {
    return { typ: 'dtc', daten: dtcLookup(dtcM[1].toUpperCase(), null) };
  }

  // Marken-/Modell-Erkennung fuer Oel-/Fuellmengen-/Teile-Fragen
  const BRANDS = { bmw: 'BMW', volkswagen: 'VW', vw: 'VW', audi: 'Audi', mercedes: 'Mercedes-Benz', 'mercedes-benz': 'Mercedes-Benz', opel: 'Opel', ford: 'Ford', skoda: 'SKODA', seat: 'SEAT', porsche: 'Porsche', volvo: 'Volvo', toyota: 'Toyota', hyundai: 'Hyundai', kia: 'Kia', renault: 'Renault', peugeot: 'Peugeot', fiat: 'Fiat', dacia: 'Dacia' };
  let brand = null;
  for (const [k, v] of Object.entries(BRANDS)) { if (new RegExp('\\b' + k + '\\b', 'i').test(ql)) { brand = v; break; } }
  // Motorcode? (z. B. N52B30, M54B30, CZDA, A14NET, OM651)
  const engM = q.match(/\b([A-Z]{1,3}\d{2}[A-Z0-9]\w{0,6})\b/);
  const eng = engM ? engineLookup(engM[1]) : null;

  // 1) Teile-/Artikelnummern-Frage (VOR der Oel-Branche: "Oelfilter" enthaelt "oel"!)
  if (/(artikelnummer|teilenummer|oe-nummer|filter|kerze|belag|nummer)/.test(ql)) {
    const needle = /luftfilter/i.test(ql) ? 'luftfilter' : (/innenraum|mikro/i.test(ql) ? 'innenraum' : 'oelfilter');
    const hits = crossrefSearch(needle, brand);
    if (hits.length) return { typ: 'teile', daten: hits };
    return { typ: 'teile-hinweis', hinweis: 'Teil als Job (part-research) recherchieren oder /api/parts/crossref nutzen', daten: null };
  }

  // 2) Oel-/Fuellmengen-/Freigaben-Frage?
  if (/(oelwechsel|oelmenge|ölmenge|ölwechsel|viskos|freigabe|dexos|longlife|229\.|50[0-9] ?0[0-9]|fuellmenge|füllmenge|mengen?\b|liter\b)/.test(ql) || eng) {
    if (eng) return { typ: 'oel', daten: eng };
    if (brand) {
      const after = ql.split(brand.toLowerCase())[1] || '';
      const words = after.trim().split(/\s+/).filter((w) => w.length > 2 && !/^(fuer|für|den|der|die|das|mit|hat|braucht|ist|beim|im|vom|zum|und|auch|noch|mal)$/i.test(w));
      const modelWord = words[0] || '';
      const e = findKbaEntry(brand, modelWord, '');
      if (e) return { typ: 'oel-fahrzeug', daten: oelFinder(brand, '', '', e), fahrzeug: { brand: e.brand, model: e.model, engine_code: e.engine_code } };
      return { typ: 'oel-hinweis', hinweis: 'Motorcode angeben (z. B. N52B30), dann exakte Mengen.', daten: null };
    }
  }

  return null;
}

function register(router, ctx) {
  const { db } = ctx;

  // Chat-Proxy fuer das KFZ-UI (wie Jarvis in der bgbrthr-Zentrale)
  router.post('/api/jarvis/chat', async (req, res) => {
    const b = await readJson(req);
    if (!b.text) throw new Error('text erforderlich');
    const out = await jarvisChat(b.text, ctx);
    sendJson(res, 200, out);
  });

  // Structured Lookup fuer Jarvis-Worker (kfz_lookup-Tool, via KFZ_WORKER_KEY oder UI-Key)
  router.post('/api/jarvis/lookup', async (req, res) => {
    const b = await readJson(req);
    const q = String(b.query || '');
    // 1) Strukturiert auflösen
    const direct = resolveLookup(q, db);
    // 2) Service-Paket, wenn Fahrzeugkontext + Service-Frage
    if (/(service|wartung|inspektion|fällig|faellig|zusammenstellen|oelwechsel|ölwechsel)/.test(q.toLowerCase())) {
      const vid = b.vehicleId || (b.vehicle && b.vehicle.id);
      if (vid) {
        const pkg = await servicePackage(db, vid);
        return sendJson(res, 200, { typ: 'service-paket', daten: pkg });
      }
    }
    if (direct) return sendJson(res, 200, direct);
    // 3) Fallback: Wissenssuche
    const words = q.split(/\s+/).filter((w) => w.length > 3).slice(0, 4).join(' ');
    if (words) {
      const r = await db.query(
        `SELECT id, category, title, LEFT(content, 600) AS excerpt FROM knowledge_docs
         WHERE MATCH(title, content) AGAINST(${JSON.stringify(words) ? require('../lib/mysql').esc(words) : '""'} IN NATURAL LANGUAGE MODE) LIMIT 5`);
      return sendJson(res, 200, { typ: 'wissenssuche', daten: r.rows || [] });
    }
    sendJson(res, 200, { typ: 'unbekannt', hinweis: 'Präzisere Frage: Fahrzeug/Motorcode/DTC-Code/Service angeben' });
  });
}

module.exports = { register, jarvisChat, resolveLookup };
