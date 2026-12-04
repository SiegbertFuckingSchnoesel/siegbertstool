// KFZ-Zentrale — API: SIS (geführte Fehlersuche) nach ESI[tronic]/mega macs-Vorbild
// + System-Baum (Steuergeräte-Gruppen) aus openvci ecu_db
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const { esc } = require('../lib/mysql');
const { sendJson, readJson } = require('../lib/http');
const cfg = require('../config');
const { aiJson } = require('../lib/ai');
const { dtcLookup } = require('./knowledge');

function ecuDb() {
  try { return JSON.parse(fs.readFileSync(path.join(cfg.repoRoot, 'third_party', 'fff', 'openvci', 'diag', 'ecu_db.json'), 'utf8')); }
  catch { return { gruppen: [] }; }
}

// System-Baum: Gruppe -> Systeme/ECUs (openvci-Datenbasis)
function systemTree() {
  const db = ecuDb();
  // ecu_db.json ist eine Liste von ECU-Familien; wir gruppieren nach System-Kategorie
  const groups = {};
  const raw = Array.isArray(db) ? db : (db.ecus || db.familien || db.entries || []);
  for (const e of raw) {
    const sys = (e.system || e.gruppe || e.kategorie || 'Sonstige').toString();
    const name = e.name || e.ecu || e.familie || 'Steuergerät';
    (groups[sys] = groups[sys] || []).push({
      name, protokoll: e.protokoll || e.protocol || null,
      adresse: e.adresse || e.tx || null,
      hersteller: e.hersteller || e.brand || null,
      models: e.models || e.fahrzeuge || null,
    });
  }
  if (!Object.keys(groups).length) {
    // Fallback-Baum (klassische 5-Gruppen-Systematik wie ESI/mega macs)
    return {
      'Motor': ['DME/DDE (Motorsteuergerät)', 'VANOS/Valvetronic', 'Kraftstoffversorgung', 'Ladeluft/Aufladung'],
      'Getriebe': ['EGS (Getriebesteuergerät)', 'DSG-Mechatronik', 'Kupplungsmanagement'],
      'Fahrwerk/ABS': ['ABS/DSC', 'Airbag (SRS)', 'Fahrwerk-Regelsysteme', 'Reifendruck (RDC)'],
      'Karosserie/Komfort': ['CAS/Fahrzeugschluss', 'IHKA (Klima)', 'Zentral/Dom-Bus', 'Licht-Module', 'Sitz/Memory'],
      'Infotainment': ['Headunit/Radio', 'Instrument (KOMBI)', 'Navigation', 'Telefon/BT'],
    };
  }
  return groups;
}

const SIS_SYSTEM_PROMPT = [
  'Du baust gefuehrte Diagnose-Pfade im Stil professioneller Werkstattsysteme',
  '(Bosch ESI[tronic] SIS / GUTMANN mega macs SI-Check): nummerierte Pruefschritte,',
  'jeder Schritt mit klaren Anweisungen, Messpunkt, Sollwert und Pruefmittel.',
  'Antwort NUR als JSON:',
  '{"schritte":[{"nr":1,"text":"...","messpunkt":"...","sollwert":"...","pruefmittel":"Multimeter|CLAMP|Manometer|Diagnosegeraet|Sichtpruefung|Geraetuschtest","entscheidung":[{"wenn":"sollwert_erfuellt","weiter":2},{"sonst":"weiter", "hinweis":"..."}]}],',
  ' "abschluss":{"ursache":"...","massnahmen":"...","teile":["..."]}}',
  'Regeln: max 8 Schritte. Jeder Schritt einzeln pruefbar (Sollwert messbar oder klar Sicht-/Hoerbar).',
  'Naechste Schrittnummer = nr+1; bei Abweichung fuege einen Verzweigungs-Hinweis ein.',
  'Nutzt die gegebenen Wissen-/Recherche-Fakten. Keine Halluzination von Sollwerten:',
  'Wenn ein Sollwert unbekannt ist, schreibe "Herstellerangabe pruefen".',
].join(' ');

async function generateProcedure(db, body) {
  const v = body.vehicleId ? (await db.query(`SELECT * FROM vehicles WHERE id=${+body.vehicleId}`)).rows?.[0] : null;
  const vehicleDesc = v ? `${v.brand} ${v.model} ${v.variant || ''} (${v.engine_code || '?'}, ${v.km_current || '?'} km)` : (body.vehicleDesc || 'unbekanntes Fahrzeug');
  const wissen = [];
  const codes = String(body.einstieg_text || '').split(/[,\s]+/).filter((c) => /^[PCBU][0-3]?[0-9A-F]{2,4}$/i.test(c) || /^[0-9A-F]{4,6}$/i.test(c));
  for (const c of codes) {
    try { wissen.push(dtcLookup(c, v ? v.brand : null)); } catch {}
  }
  const prompt = JSON.stringify({
    fahrzeug: vehicleDesc,
    system: body.system || null, ecu: body.ecu || null,
    einstieg: body.einstieg, beschreibung: body.einstieg_text,
    wissen, quelle: 'geführte Diagnose',
  });
  const out = await aiJson([{ role: 'system', content: SIS_SYSTEM_PROMPT }, { role: 'user', content: prompt }],
    { maxTokens: 3000, temperature: 0.2 });
  return out;
}

function register(router, ctx) {
  const { db } = ctx;

  // ---------- System-Baum ----------
  router.get('/api/systems', async (req, res) => {
    sendJson(res, 200, { gruppen: systemTree() });
  });

  // ---------- SIS ----------
  router.post('/api/sis/start', async (req, res) => {
    const b = await readJson(req);
    if (!b.einstieg_text) throw new Error('einstieg_text (DTC/Symptom/Aufgabe) erforderlich');
    const plan = await generateProcedure(db, b);
    const v = b.vehicleId ? (await db.query(`SELECT CONCAT(brand,' ',model,' ',IFNULL(variant,'')) AS d FROM vehicles WHERE id=${+b.vehicleId}`)).rows?.[0]?.d : null;
    const r = await db.query(`INSERT INTO sis_procedures (vehicle_id, vehicle_desc, system, ecu, einstieg, einstieg_text, quelle)
      VALUES (${b.vehicleId ? +b.vehicleId : 'NULL'}, ${esc(v || b.vehicleDesc || '')}, ${esc(b.system || null)}, ${esc(b.ecu || null)},
      ${esc(b.einstieg || 'symptom')}, ${esc(b.einstieg_text)}, ${esc(b.quelle || 'ki')})`);
    const pid = r.insertId;
    const steps = (plan.schritte || []);
    for (const s of steps) {
      await db.query(`INSERT INTO sis_steps (procedure_id, nr, text, messpunkt, sollwert, pruefmittel, entscheidung_json)
        VALUES (${pid}, ${+s.nr || 0}, ${esc(s.text || '')}, ${esc(s.messpunkt || null)}, ${esc(s.sollwert || null)},
        ${esc(s.pruefmittel || null)}, ${esc(JSON.stringify({ entscheidung: s.entscheidung || [], abschluss: plan.abschluss || null }))})`);
    }
    sendJson(res, 201, { id: pid, schritte: steps.length, abschluss: plan.abschluss || null });
  });

  router.get('/api/sis/procedures', async (req, res, { query }) => {
    const vid = query.get('vehicleId');
    const rows = (await db.query(`SELECT * FROM sis_procedures ${vid ? `WHERE vehicle_id=${+vid}` : ''} ORDER BY created_at DESC LIMIT 50`)).rows || [];
    sendJson(res, 200, { procedures: rows });
  });

  router.get('/api/sis/procedures/:id', async (req, res, { params }) => {
    const p = (await db.query(`SELECT * FROM sis_procedures WHERE id=${+params.id}`)).rows?.[0];
    if (!p) throw new Error('Prozedur nicht gefunden');
    const steps = (await db.query(`SELECT * FROM sis_steps WHERE procedure_id=${+params.id} ORDER BY nr`)).rows || [];
    sendJson(res, 200, { prozedur: p, schritte: steps });
  });

  router.post('/api/sis/step/:id/result', async (req, res, { params }) => {
    const b = await readJson(req);
    const step = (await db.query(`SELECT * FROM sis_steps WHERE id=${+params.id}`)).rows?.[0];
    if (!step) throw new Error('Schritt nicht gefunden');
    await db.query(`UPDATE sis_steps SET istwert=${esc(b.istwert ?? null)}, entscheidung=${esc(b.entscheidung || 'offen')}, ts_done=NOW() WHERE id=${+params.id}`);
    // Verzweigung folgen
    let next = null, hinweis = null;
    try {
      const meta = JSON.parse(step.entscheidung_json || '{}');
      const ents = meta.entscheidung || [];
      const zweig = ents.find((e) => (b.entscheidung === 'ok' ? e.wenn === 'sollwert_erfuellt' : e.sonst !== undefined));
      if (zweig && zweig.weiter) {
        next = (await db.query(`SELECT * FROM sis_steps WHERE procedure_id=${step.procedure_id} AND nr=${+zweig.weiter}`)).rows?.[0] || null;
        hinweis = zweig.hinweis || null;
      } else if (!b.entscheidung || b.entscheidung !== 'ok') {
        next = (await db.query(`SELECT * FROM sis_steps WHERE procedure_id=${step.procedure_id} AND nr=${step.nr + 1}`)).rows?.[0] || null;
        hinweis = ents.find((e) => e.sonst !== undefined)?.hinweis || null;
      } else {
        next = (await db.query(`SELECT * FROM sis_steps WHERE procedure_id=${step.procedure_id} AND nr=${step.nr + 1}`)).rows?.[0] || null;
      }
      if (!next && meta.abschluss) {
        await db.query(`UPDATE sis_procedures SET status='abgeschlossen', ergebnis=${esc(JSON.stringify(meta.abschluss))}, finished_at=NOW() WHERE id=${step.procedure_id}`);
        return sendJson(res, 200, { fertig: true, abschluss: meta.abschluss });
      }
    } catch { /* ohne Metadaten linear weiter */ }
    if (!next) {
      next = (await db.query(`SELECT * FROM sis_steps WHERE procedure_id=${step.procedure_id} AND nr=${step.nr + 1}`)).rows?.[0] || null;
    }
    sendJson(res, 200, { next, hinweis });
  });

  router.post('/api/sis/procedures/:id/finish', async (req, res, { params }) => {
    const b = await readJson(req);
    const p = (await db.query(`SELECT * FROM sis_procedures WHERE id=${+params.id}`)).rows?.[0];
    if (!p) throw new Error('Prozedur nicht gefunden');
    await db.query(`UPDATE sis_procedures SET status='abgeschlossen', ergebnis=${esc(b.ergebnis || '')}, finished_at=NOW() WHERE id=${+params.id}`);
    if (p.vehicle_id && b.ergebnis) {
      await db.query(`INSERT INTO work_log (vehicle_id, km, type, title, description)
        VALUES (${p.vehicle_id}, NULL, 'diagnose', ${esc('Geführte Diagnose: ' + (p.einstieg_text || '').slice(0, 80))}, ${esc(b.ergebnis)})`);
    }
    sendJson(res, 200, { ok: true });
  });
}

module.exports = { register, systemTree };
