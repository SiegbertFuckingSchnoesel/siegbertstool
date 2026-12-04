// KFZ-Zentrale — API: Wartungsregeln + Service-Zusammenstellung
// Kern-Feature: "Stell mir den anfallenden Service zusammen" ->
// faellige Aufgaben + Teile mit Artikelnummern + Oelmenge/Freigaben + Arbeiten + Drehmomente
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const { esc } = require('../lib/mysql');
const { sendJson, readJson } = require('../lib/http');
const cfg = require('../config');
const { kbaLookup, engineLookup } = require('./knowledge');

function loadJson(rel) {
  try { return JSON.parse(fs.readFileSync(path.join(cfg.knowledgeDir, rel), 'utf8')); }
  catch { return null; }
}
function servicePlans() { return loadJson('service/plans.json') || { plans: {} }; }
function crossrefParts() { return loadJson('parts/crossref.json') || { parts: [] }; }

// Faelligkeit einer Regel berechnen
function ruleDue(rule, kmNow) {
  const baseKm = +rule.last_km || 0;
  const intervalKm = +rule.interval_km || null;
  const intervalMonths = +rule.interval_months || null;
  const dueKm = intervalKm ? baseKm + intervalKm : null;
  const dueDate = (rule.last_date && intervalMonths)
    ? new Date(new Date(rule.last_date).setMonth(new Date(rule.last_date).getMonth() + intervalMonths))
    : null;
  const kmUebrig = dueKm ? dueKm - kmNow : null;
  const daysUebrig = dueDate ? Math.ceil((dueDate - Date.now()) / 86400000) : null;
  const faellig = (dueKm !== null && kmNow >= dueKm - Math.min(1500, intervalKm ? intervalKm * 0.1 : 1500)) ||
                  (daysUebrig !== null && daysUebrig <= 14);
  return {
    ...rule, due_km: dueKm, due_date: dueDate ? dueDate.toISOString().slice(0, 10) : null,
    km_uebrig: kmUebrig, tage_uebrig: daysUebrig, faellig,
    status: faellig ? 'faellig' : (kmUebrig !== null && kmUebrig < 2000 ? 'bald' : 'ok'),
  };
}

// Standard-Wartungsplan aus knowledge/service/plans.json fuer ein Fahrzeug ableiten
function planForVehicle(v) {
  const plans = servicePlans().plans || {};
  const key = `${(v.brand || '').toLowerCase()}-${(v.model || '').toLowerCase()}`.replace(/\s+/g, '-');
  if (plans[key]) return plans[key];
  const engKey = v.engine_code ? String(v.engine_code).toLowerCase() : '';
  for (const [k, p] of Object.entries(plans)) {
    if (engKey && (k.includes(engKey) || (p.motors || []).some((m) => String(m).toLowerCase() === engKey))) return p;
  }
  return plans['generic'] || null;
}

// >>> Service-Paket: faelligen Service komplett zusammenstellen <<<
async function servicePackage(db, vehicleId, opts = {}) {
  const v = (await db.query(`SELECT * FROM vehicles WHERE id=${+vehicleId}`)).rows?.[0];
  if (!v) throw new Error('Fahrzeug nicht gefunden');
  const kmNow = opts.km || +v.km_current || 0;
  const rules = (await db.query(`SELECT * FROM service_rules WHERE vehicle_id=${+vehicleId}`)).rows || [];
  const withDue = rules.map((r) => ruleDue(r, kmNow));
  const faellige = withDue.filter((r) => r.faellig);

  // Wenn keine Regeln: aus Wissensplan vorschlagen (Anlage-Angebot)
  let vorschlag = null;
  if (!rules.length) {
    const plan = planForVehicle(v);
    if (plan) vorschlag = plan;
  }

  // Fahrzeugkontext (Fuellmengen/Freigaben) aus kuratierten Daten anreichern
  let kbaEntry = (v.hsn && v.tsn) ? kbaLookup(v.hsn, v.tsn) : null;
  const eng = v.engine_code ? engineLookup(v.engine_code) : null;
  const fuellmengen = kbaEntry?.fuellmengen || eng?.fuellmengen || null;
  const freigaben = kbaEntry?.oel_freigaben || eng?.oel_freigaben || null;

  // Teile-Suche je faelliger Aufgabe + Standardteile des Oelservices
  const parts = crossrefParts().parts;
  const pickPart = (needle) => parts.filter((p) =>
    String(p.name || '').toLowerCase().includes(needle.toLowerCase()) &&
    (!p.motors || p.motors.some((m) => !v.engine_code || String(m).toLowerCase() === String(v.engine_code).toLowerCase()))
  ).slice(0, 4);

  const oelService = {
    aufgabe: 'Oelservice',
    oel_menge_l: fuellmengen?.motoroel?.mit_filter ?? fuellmengen?.motoroel?.gesamt ?? null,
    filter_mit_wechsel: true,
    viskositaet: fuellmengen?.motoroel?.viskositaet || null,
    freigaben: freigaben || [],
    teile: pickPart('oelfilter'),
    drehmomente: fuellmengen?.motoroel?.drehmomente || null,
  };

  const packageTasks = faellige.length ? faellige : [];
  const zusammenstellung = {
    fahrzeug: { id: +v.id, brand: v.brand, model: v.model, variant: v.variant, engine_code: v.engine_code, km: kmNow, hsn: v.hsn, tsn: v.tsn },
    km_stand: kmNow,
    faellig: packageTasks,
    oelservice: oelService,
    weitere_arbeiten: packageTasks.filter((t) => !/oel/i.test(t.task || '')),
    vorschlag_regeln: vorschlag ? (vorschlag.rules || []).map((r) => ({ task: r.task, interval_km: r.interval_km, interval_months: r.interval_months })) : null,
    teile_gesamt: packageTasks.flatMap((t) => (t.teile ? t.teile : [])),
    hinweis: packageTasks.length ? null : 'Keine Wartungsregeln angelegt. Vorschlag basiert auf kuratiertem Wartungsplan — Regeln anlegen, dann faelligkeitsgesteuert.',
  };
  return zusammenstellung;
}

// >>> Service-Checkliste: professionelle, einheitliche Checkliste nach Herstellervorgaben <<<
function buildChecklist(v, due, oelService, plan, kmNow) {
  const abschnitte = [];
  const std = (text, extra = {}) => ({ text, erledigt: false, ...extra });

  // 1) Ölservice (immer zuerst — Herstellervorgabe: Öl+Filter)
  abschnitte.push({
    titel: 'Ölservice',
    werkstatt_hinweis: `Menge: ${oelService.oel_menge_l ?? '?'} L (mit Filterwechsel) · Viskosität: ${oelService.viskositaet || '?'} · Freigaben: ${(oelService.freigaben || []).join(', ') || 'Handbuch prüfen'}`,
    positionen: [
      std('Motor warmfahren (Öltemperatur ≥ 80 °C), Fahrzeug eben abstellen', { pruefmittel: 'Diagnosegerät/Temperatur' }),
      std('Ölablassschraube öffnen, Altöl vollständig ablassen', { sollwert: 'vollständig abgelaufen', teile: oelService.drehmomente?.oelablassschraube ? `Anzug: ${oelService.drehmomente.oelablassschraube}` : null }),
      std('Ölfilter tauschen (Dichtungsringe ersetzen)', { teile: (oelService.teile || []).map((t) => `${t.name} (OE ${t.oe})`).join('; ') || 'Filter nach Handbuch' }),
      std('Ölablassschraube mit neuem Dichtring anziehen', { sollwert: oelService.drehmomente?.oelablassschraube || 'Herstellervorgabe' }),
      std('Neues Öl einfüllen (Menge gemäß oben stehender Vorgabe)', { sollwert: `${oelService.oel_menge_l ?? '?'} L`, pruefmittel: 'Messstab/Ölstandskontrolle' }),
      std('Motor starten, auf Öldruck/Ölampe achten, Dichtigkeit prüfen'),
      std('Ölstand nach Laufeinheit korrigieren, Serviceanzeige zurückstellen', { hinweis: 'Rückstellung: Diagnose-Ansicht → „Serviceanzeige zurückstellen" (OBD) oder Anleitung in Wissen' }),
    ],
  });

  // 2) Fällige Aufgaben aus den Wartungsregeln
  if (due.length) {
    abschnitte.push({
      titel: 'Fällige Wartungspositionen (aus Fahrzeugakte)',
      positionen: due.map((d) => std(`${d.task} — fällig seit ${kmNow - (d.due_km - (d.interval_km || 0))} km`, { sollwert: `${d.interval_km ? d.interval_km + ' km' : ''}${d.interval_months ? ' / ' + d.interval_months + ' Mon.' : ''}`.trim() || 'nach Herstellervorgabe', faellig_seit: d.due_km })),
    });
  }

  // 3) Standard-Inspektionspositionen (Herstellervorgaben-Schnittmenge, einheitlich)
  abschnitte.push({
    titel: 'Allgemeine Inspektion (Soll-Zustand: Herstellerhandbuch)',
    positionen: [
      std('Bremsbeläge/-scheiben Sichtprüfung (min. Belagstärke, Riefen)', { sollwert: '≥ 2 mm Belag / Scheibe über Min.-Dicke' }),
      std('Bremsflüssigkeit: Zustand/Wasseranteil prüfen', { sollwert: 'Wechsel ≤ 24 Monate (DOT 4)' }),
      std('Reifen: Profiltiefe/Alter/Druck inkl. Reserverad', { sollwert: '≥ 1,6 mm (Empf. ≥ 3 mm); Druck lt. Tankdeckel' }),
      std('Fahrwerk/Lenkung: Sicht-/Funktionsspüfung auf Dichtung/Ausreichung'),
      std('Kühlmittel: Stand/Konzentration/Frostschutz', { sollwert: 'Stand MAX/MIN, -25 °C (G40 prüfen)' }),
      std('Batterie: Ruhespannung/Säuredichte bzw. AGM-Test', { sollwert: '≥ 12,4 V Ruhespannung' }),
      std('Beleuchtung/Blinker/Warneinrichtung: Vollfunktion'),
      std('Wischanlage/Wischerblätter: Funktion/Sichtfeld'),
      std('Auspurfung/Unterboden: Dichtheit, Korrosion, Anbauteile'),
      std('Klimaanlage: Funktion/Geruch, Kältemitteldruck bei Bedarf', { sollwert: 'Temperaturdifferenz ≈ 8-14 °C am Auslass' }),
      std('Innenraumfilter/Luftfilter: Zustand (Wechsel nach Plan)'),
      std('Alle Steuergeräte: Fehlerspeicher auslesen (Diagnose-Ansicht)', { sollwert: 'keine Fehlercodes' }),
      std('Serviceanzeige zurückstellen (OBD oder Kombi-Instrument-Menü)', { hinweis: 'siehe Wissensdokument „Serviceanzeige-Rückstellung"' }),
    ],
  });

  // 4) Probefahrt
  abschnitte.push({
    titel: 'Abschluss / Probefahrt',
    positionen: [
      std('Probefahrt: Motorlauf, Getriebe, Bremsen, Fahrwerk beurteilen', { sollwert: 'unauffällig, keine Geräusche' }),
      std('Ergebnisse in Fahrzeughistorie dokumentieren (Arbeit + Teile + Kosten)'),
      std('Kunden-/Selbstgespräch: nächste fällige Positionen erläutern'),
    ],
  });

  return {
    fahrzeug: { id: v.id, brand: v.brand, model: v.model, variant: v.variant, engine_code: v.engine_code, vin: v.vin, km: kmNow },
    checkliste_version: '1.0 — Herstellervorgaben-Schnittmenge + Fahrzeugakte',
    erstellt: new Date().toISOString(),
    abschnitte,
  };
}

async function serviceChecklist(db, vehicleId, opts = {}) {
  const v = (await db.query(`SELECT * FROM vehicles WHERE id=${+vehicleId}`)).rows?.[0];
  if (!v) throw new Error('Fahrzeug nicht gefunden');
  const kmNow = opts.km || +v.km_current || 0;
  const rules = (await db.query(`SELECT * FROM service_rules WHERE vehicle_id=${+vehicleId}`)).rows || [];
  const withDue = rules.map((r) => ruleDue(r, kmNow));
  const faellig = withDue.filter((r) => r.faellig);
  const svc = await servicePackage(db, vehicleId, { km: kmNow });
  const plan = planForVehicle(v);
  return buildChecklist(v, faellig, svc.oelservice, plan, kmNow);
}

function register(router, ctx) {
  const { db } = ctx;

  router.get('/api/service/:vehicleId/checklist', async (req, res, { params, query }) => {
    sendJson(res, 200, await serviceChecklist(db, params.vehicleId, { km: query.get('km') ? +query.get('km') : null }));
  });

  router.get('/api/service/:vehicleId', async (req, res, { params, query }) => {
    sendJson(res, 200, await servicePackage(db, params.vehicleId, { km: query.get('km') ? +query.get('km') : null }));
  });

  // Checkliste abschließen: Arbeit + Haken dokumentieren
  router.post('/api/service/:vehicleId/checklist/done', async (req, res, { params }) => {
    const b = await readJson(req);
    const v = (await db.query(`SELECT * FROM vehicles WHERE id=${+params.vehicleId}`)).rows?.[0];
    if (!v) throw new Error('Fahrzeug nicht gefunden');
    const km = b.km || +(v.km_current || 0);
    const doneList = (b.positionen || []).filter((p) => p.erledigt);
    const desc = `Checkliste: ${doneList.length}/${(b.positionen || []).length} Positionen erledigt.\n` +
      doneList.map((p) => `✓ ${p.text}${p.sollwert ? ` [${p.sollwert}]` : ''}`).join('\n').slice(0, 4000);
    await db.query(`INSERT INTO work_log (vehicle_id, km, type, title, description, cost_eur, labor_min, performed_by)
      VALUES (${+params.vehicleId}, ${km}, 'wartung', ${esc(b.title || 'Service nach Checkliste')}, ${esc(desc)}, ${b.cost_eur ? +b.cost_eur : 'NULL'}, ${b.labor_min ? +b.labor_min : 'NULL'}, ${esc(b.performed_by || '')})`);
    // betroffene Wartungsregeln als erledigt markieren
    if (b.rule_ids && b.rule_ids.length) {
      for (const rid of b.rule_ids) {
        await db.query(`UPDATE service_rules SET last_km=${km}, last_date=CURDATE() WHERE id=${+rid} AND vehicle_id=${+params.vehicleId}`);
      }
    }
    sendJson(res, 200, { ok: true, dokumentiert: doneList.length });
  });

  router.get('/api/service/:vehicleId/rules', async (req, res, { params }) => {
    const rows = (await db.query(`SELECT * FROM service_rules WHERE vehicle_id=${+params.vehicleId} ORDER BY task`)).rows || [];
    const v = (await db.query(`SELECT km_current FROM vehicles WHERE id=${+params.vehicleId}`)).rows?.[0];
    sendJson(res, 200, { rules: rows.map((r) => ruleDue(r, +(v?.km_current || 0))) });
  });

  router.post('/api/service/:vehicleId/rules', async (req, res, { params }) => {
    const b = await readJson(req);
    if (!b.task) throw new Error('task erforderlich');
    const r = await db.query(`INSERT INTO service_rules (vehicle_id, task, interval_km, interval_months, last_km, last_date, notes)
      VALUES (${+params.vehicleId}, ${esc(b.task)}, ${b.interval_km ? +b.interval_km : 'NULL'}, ${b.interval_months ? +b.interval_months : 'NULL'},
      ${b.last_km ? +b.last_km : 'NULL'}, ${esc(b.last_date || null)}, ${esc(b.notes || '')})`);
    sendJson(res, 201, { id: r.insertId });
  });

  router.post('/api/service/:vehicleId/rules/:ruleId/done', async (req, res, { params }) => {
    // Wartung als erledigt: last_km/last_date auf jetzt, Arbeit ins Journal
    const b = await readJson(req);
    const v = (await db.query(`SELECT km_current FROM vehicles WHERE id=${+params.vehicleId}`)).rows?.[0];
    const km = b.km || +(v?.km_current || 0);
    await db.query(`UPDATE service_rules SET last_km=${km}, last_date=CURDATE() WHERE id=${+params.ruleId}`);
    const rule = (await db.query(`SELECT * FROM service_rules WHERE id=${+params.ruleId}`)).rows?.[0];
    await db.query(`INSERT INTO work_log (vehicle_id, km, type, title, performed_by) VALUES (${+params.vehicleId}, ${km}, 'wartung', ${esc('Wartung: ' + (rule?.task || ''))}, ${esc(b.performed_by || '')})`);
    sendJson(res, 200, { ok: true, rule: ruleDue(rule || {}, km) });
  });
}

module.exports = { register, servicePackage, ruleDue, planForVehicle };
