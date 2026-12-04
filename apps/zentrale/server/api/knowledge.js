// KFZ-Zentrale — API: Wissensdatenbank
// HSN/TSN (KBA), VIN (lokal + NHTSA vPIC + Recalls), Motorcodes, DTC-Suche,
// OelFinder (Fahrzeug -> Freigabe -> Oel/Produkt + Fuellmengen), Volltextsuche
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const { esc, escLike } = require('../lib/mysql');
const { sendJson, readJson } = require('../lib/http');
const cfg = require('../config');

// ---------- Wissensdaten (JSON im Repo knowledge/) ----------
function loadJson(rel) {
  try { return JSON.parse(fs.readFileSync(path.join(cfg.knowledgeDir, rel), 'utf8')); }
  catch { return null; }
}
let _kba = null, _wmi = null, _engines = null, _dtcGeneric = null, _dtcOem = null, _oel = null, _crossref = null;
function kba() { return _kba || (_kba = loadJson('kba/hsn_tsn.json') || { entries: [] }); }
function wmi() { return _wmi || (_wmi = loadJson('vin/wmi.json') || { map: {} }); }
function engines() { return _engines || (_engines = loadJson('engines/engines.json') || { engines: [] }); }
function dtcGeneric() { return _dtcGeneric || (_dtcGeneric = loadJson('dtc/dtc_generic.json') || { codes: {} }); }
function dtcOem() { return _dtcOem || (_dtcOem = loadJson('dtc/dtc_oem.json') || { brands: {} }); }
function oel() { return _oel || (_oel = loadJson('oel/oelfinder.json') || { freigaben: {}, produkte: [] }); }
function crossref() { return _crossref || (_crossref = loadJson('parts/crossref.json') || { parts: [] }); }

// ---------- VIN: lokale Dekodierung ----------
const YEAR_CODES = 'ABCDEFGHJKLMNPRSTVWXY123456789';
function decodeVinLocal(vinRaw) {
  const vin = String(vinRaw || '').toUpperCase().replace(/[^A-Z0-9]/g, '');
  if (vin.length !== 17) return { error: 'VIN muss 17 alphanumerische Stellen haben', vin };
  const wmi3 = vin.slice(0, 3);
  const brand = (wmi().map[wmi3] || wmi().map[vin.slice(0, 2)] || null);
  const yearChar = vin[9];
  const yearBase = YEAR_CODES.indexOf(yearChar);
  const year = yearBase >= 0 ? 2010 + (yearBase % 30) : null;
  // Pruefziffer (nur Nordamerika-Produktion: Position 9 numerisch dort; wir berechnen trotzdem)
  let out = {
    vin, wmi: wmi3, brand: brand ? brand.brand : null, country: brand ? brand.country : null,
    plant: vin[10], year_guess: year, serial: vin.slice(11),
    check_digit: vin[8],
  };
  // Baujahr-Korrektur (I,O,Q nicht im Code)
  return out;
}

// ---------- NHTSA vPIC (frei, ohne Key) ----------
async function vpicDecode(vin) {
  const url = `https://vpic.nhtsa.dot.gov/api/vehicles/DecodeVinValues/${encodeURIComponent(vin)}?format=json`;
  const res = await fetch(url, { signal: AbortSignal.timeout(20_000) });
  if (!res.ok) throw new Error('vPIC HTTP ' + res.status);
  const data = (await res.json()).Results?.[0] || {};
  const pick = (k) => (data[k] && data[k] !== 'N/A' && data[k] !== '') ? data[k] : null;
  return {
    brand: pick('Make'), model: pick('Model'), variant: pick('Trim') || pick('Series'),
    year: pick('ModelYear'), fuel: pick('FuelTypePrimary') === 'Diesel' ? 'Diesel' : (pick('FuelTypePrimary') ? 'Benzin' : null),
    engine_code: pick('EngineCode') || pick('EngineModel'), displacement_l: pick('DisplacementL'),
    power_kw: pick('EngineKW') ? Math.round(pick('EngineKW')) : (pick('EngineHP') ? Math.round(pick('EngineHP') * 0.7457) : null),
    cylinders: pick('EngineCylinders'), body: pick('BodyClass'), gearbox: pick('TransmissionStyle'),
    plant_country: pick('PlantCountry'), gvwr: pick('GVWR'), source: 'NHTSA vPIC',
  };
}

async function vpicRecalls(vin) {
  const url = `https://vpic.nhtsa.dot.gov/api/vehicles/RecallsByVehicle?make=&model=&vin=${encodeURIComponent(vin)}&format=json`;// legacy path
  const url2 = `https://api.nhtsa.gov/recalls/recallsByVehicle?vin=${encodeURIComponent(vin)}`;
  for (const u of [url2, url]) {
    try {
      const res = await fetch(u, { signal: AbortSignal.timeout(20_000) });
      if (!res.ok) continue;
      const d = await res.json();
      const arr = d.results || d.Results || d.recalls || [];
      return arr.map((r) => ({
        nhtsa_id: r.NHTSACampaignNumber || r.nhtsaCampaignNumber || r.campaignNumber || null,
        component: r.Component || r.component || null,
        summary: (r.Summary || r.summary || '').slice(0, 500),
        date: r.ReportReceivedDate || r.reportReceivedDate || null,
      }));
    } catch { /* naechste Quelle */ }
  }
  return [];
}

// ---------- KBA / Motorcode ----------
function kbaLookup(hsn, tsn) {
  const h = String(hsn || '').replace(/^0+/, '').toUpperCase();
  const t = String(tsn || '').toUpperCase();
  for (const e of kba().entries) {
    const eh = String(e.hsn).replace(/^0+/, '');
    if (eh === h && (t === '' || String(e.tsn).toUpperCase().startsWith(t))) {
      return {
        hsn: e.hsn, tsn: e.tsn, brand: e.brand, model: e.model, variant: e.variant,
        engine_code: e.engine_code || null, fuel: e.fuel || null, power_kw: e.power_kw || null,
        displacement_cm3: e.displacement_cm3 || null, gearbox: e.gearbox || null, body: e.body || null,
        years: e.years || null, source: 'KBA (kuratiert)',
        fuellmengen: e.fuellmengen || null, oel_freigaben: e.oel_freigaben || null,
        abgas_soll: e.abgas_soll || null,
      };
    }
  }
  return null;
}

function engineLookup(code) {
  const c = String(code || '').toUpperCase();
  return engines().engines.find((e) => String(e.code).toUpperCase() === c) || null;
}

// ---------- DTC-Suche ----------
function dtcLookup(code, brand) {
  const c = String(code || '').toUpperCase().replace(/[^A-Z0-9]/g, '');
  const g = dtcGeneric().codes[c] || null;
  let oem = null;
  if (brand) {
    const bkey = String(brand).toLowerCase();
    for (const [b, codes] of Object.entries(dtcOem().brands || {})) {
      if (bkey.includes(b)) { oem = codes[c] || null; break; }
    }
  }
  if (!oem) {
    for (const codes of Object.values(dtcOem().brands || {})) {
      if (codes[c]) { oem = { ...codes[c], hinweis: 'Herstellerzuordnung pruefen: ' + (codes[c].brand || '') }; break; }
    }
  }
  return { code: c, generic: g, oem };
}

// ---------- OelFinder (Fahrzeug -> Freigaben -> Produkte) ----------
function oelFinder(brand, model, engineCode, kbaEntry) {
  const target = kbaEntry || {};
  const freigaben = target.oel_freigaben || [];
  const visko = target.viskositaeten || [];
  const fuellmengen = target.fuellmengen || null;
  const produkte = oel().produkte.filter((p) =>
    freigaben.some((f) => p.freigaben?.includes(f))
  ).map((p) => ({ ...p, passt: true }));
  return {
    freigaben, viskositaeten: visko, fuellmengen,
    produkte,
    hinweis: produkte.length ? null : 'Kein kuratiertes Produkt hinterlegt — Freigaben pruefen und Worker (Teile-Suche) bemuehen.',
  };
}

// ---------- Lookup-Helfer fuer Jarvis-Integration ----------
function findKbaEntry(brand, model, engine) {
  return kba().entries.find((x) =>
    (!brand || String(x.brand).toLowerCase().includes(String(brand).toLowerCase())) &&
    (!model || String(x.model).toLowerCase().includes(String(model).toLowerCase())) &&
    (!engine || String(x.engine_code || '').toUpperCase() === String(engine).toUpperCase())) || null;
}

function crossrefSearch(needle, brand) {
  return crossref().parts.filter((p) =>
    (!needle || String(p.name).toLowerCase().includes(String(needle).toLowerCase())) &&
    (!brand || String(p.name).toLowerCase().includes(String(brand).toLowerCase()))).slice(0, 4);
}

function register(router, ctx) {
  const { db } = ctx;

  router.get('/api/kba', async (req, res, { query }) => {
    const hsn = query.get('hsn'), tsn = query.get('tsn');
    if (hsn) { sendJson(res, 200, { entry: kbaLookup(hsn, tsn) }); return; }
    const q = (query.get('q') || '').trim();
    if (!q) { sendJson(res, 200, { entries: kba().entries.slice(0, 50) }); return; }
    const ql = q.toLowerCase();
    const hits = kba().entries.filter((e) =>
      [e.brand, e.model, e.variant, e.hsn, e.tsn].some((x) => String(x || '').toLowerCase().includes(ql))
    ).slice(0, 100);
    sendJson(res, 200, { entries: hits });
  });

  router.post('/api/vin/decode', async (req, res) => {
    const b = await readJson(req);
    const local = decodeVinLocal(b.vin);
    if (local.error) throw new Error(local.error);
    let vpic = null;
    try { vpic = await vpicDecode(local.vin); } catch (e) { vpic = { error: String(e && e.message || e) }; }
    sendJson(res, 200, { local, vpic });
  });

  router.get('/api/vin/recalls', async (req, res, { query }) => {
    const vin = (query.get('vin') || '').toUpperCase();
    if (vin.length !== 17) throw new Error('vin (17 Stellen) erforderlich');
    sendJson(res, 200, { recalls: await vpicRecalls(vin) });
  });

  router.get('/api/engines', async (req, res, { query }) => {
    const q = (query.get('q') || '').trim().toUpperCase();
    const list = q
      ? engines().engines.filter((e) => String(e.code).toUpperCase().includes(q) || (e.model || '').toUpperCase().includes(q))
      : engines().engines;
    sendJson(res, 200, { engines: list.slice(0, 100) });
  });

  router.get('/api/dtc/:code', async (req, res, { params, query }) => {
    sendJson(res, 200, dtcLookup(params.code, query.get('brand')));
  });

  router.get('/api/oelfinder', async (req, res, { query }) => {
    const brand = query.get('brand') || '';
    const model = query.get('model') || '';
    const engine = query.get('engine') || '';
    const hsn = query.get('hsn') || '';
    const tsn = query.get('tsn') || '';
    let kbaEntry = null;
    if (hsn) kbaEntry = kbaLookup(hsn, tsn);
    if (!kbaEntry) {
      // ueber Marke/Modell/Motorcode in der kuratierten KBA-Liste suchen
      const e = kba().entries.find((x) =>
        (!brand || String(x.brand).toLowerCase().includes(brand.toLowerCase())) &&
        (!model || String(x.model).toLowerCase().includes(model.toLowerCase())) &&
        (!engine || String(x.engine_code || '').toUpperCase() === engine.toUpperCase()));
      kbaEntry = e || null;
    }
    sendJson(res, 200, { fahrzeug: kbaEntry, oel: oelFinder(brand, model, engine, kbaEntry) });
  });

  // ---------- Abgas-Solldaten (AU-Grenzwerte) ----------
  router.get('/api/abgas', async (req, res, { query }) => {
    const fuel = (query.get('fuel') || '').toLowerCase();
    const firstReg = query.get('first_reg') || '';
    const euro = (query.get('euro') || '').toLowerCase();
    const abgas = loadJson('abgas/abgas_solldaten.json');
    if (!abgas) throw new Error('abgas_solldaten.json fehlt');
    if (fuel !== 'benzin' && fuel !== 'diesel') {
      sendJson(res, 200, { hinweis: 'fuel=benzin|diesel (+first_reg=JJJJ-MM-TT, optional euro=1..6)', euro_stufen: abgas.euro_stufen_ez, benzin: abgas.benzin, diesel: abgas.diesel, beispiele: abgas.beispiele_gekuratet });
      return;
    }
    const year = firstReg ? +String(firstReg).slice(0, 4) : null;
    let regeln;
    if (fuel === 'benzin') {
      regeln = abgas.benzin.regeln;
      let anwendbar;
      if (euro.startsWith('euro6')) anwendbar = regeln.find((r) => /Euro 6/.test(r.bedingung));
      else if (year && year >= 2002) anwendbar = regeln.find((r) => /uebrigen/.test(r.bedingung));
      else if (year && year < 2002) anwendbar = regeln.find((r) => /vor 01.07.2002/.test(r.bedingung));
      if (year && year < 1986) anwendbar = regeln.find((r) => /vor 1.10.1986/.test(r.bedingung));
      sendJson(res, 200, { fuel, first_reg: firstReg, euro, anwendbar, alle_regeln: regeln, pruefumfang: abgas.benzin.pruefumfang, drehzahl: abgas.benzin.drehzahl });
      return;
    }
    regeln = abgas.diesel.regeln;
    let anwendbar;
    if (euro.startsWith('euro6')) anwendbar = regeln.find((r) => /31.12.2022/.test(r.bedingung)) || regeln.find((r) => /ab 01.01.2023/.test(r.bedingung));
    else if (year && year >= 2006) anwendbar = regeln.find((r) => /ab 01.10.2006/.test(r.bedingung));
    else if (year) anwendbar = regeln.find((r) => /vor 01.10.2006/.test(r.bedingung));
    sendJson(res, 200, { fuel, first_reg: firstReg, euro, anwendbar, alle_regeln: regeln, pruefumfang: abgas.diesel.pruefumfang, reihenfolge: abgas.diesel.reihenfolge });
  });

  router.get('/api/parts/crossref', async (req, res, { query }) => {
    const q = (query.get('q') || '').toLowerCase();
    const hits = crossref().parts.filter((p) =>
      [p.name, p.oe, p.oem_nr, ...(p.aftermarket || []).map((a) => a.nr)]
        .some((x) => String(x || '').toLowerCase().includes(q))
    );
    sendJson(res, 200, { parts: hits });
  });

  router.get('/api/knowledge/search', async (req, res, { query }) => {
    const q = (query.get('q') || '').trim();
    if (q.length < 2) throw new Error('q (min 2 Zeichen) erforderlich');
    const r = await db.query(
      `SELECT id, category, title, LEFT(content, 400) AS excerpt, source, ts FROM knowledge_docs
       WHERE MATCH(title) AGAINST(${esc(q)} IN NATURAL LANGUAGE MODE)
          OR MATCH(content) AGAINST(${esc(q)} IN NATURAL LANGUAGE MODE)
       ORDER BY ts DESC LIMIT 30`);
    sendJson(res, 200, { results: r.rows || [] });
  });

  router.get('/api/knowledge/docs/:id', async (req, res, { params }) => {
    const r = await db.query(`SELECT * FROM knowledge_docs WHERE id=${+params.id}`);
    const row = r.rows?.[0];
    if (!row) throw new Error('Dokument nicht gefunden');
    sendJson(res, 200, row);
  });
}

module.exports = { register, decodeVinLocal, kbaLookup, engineLookup, dtcLookup, oelFinder, vpicDecode, vpicRecalls, findKbaEntry, crossrefSearch };
