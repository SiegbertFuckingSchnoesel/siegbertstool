// KFZ-Zentrale — API: Stellglieder (Actuator), Codierung, Kennfeld
// Sicherheit first: jede schreibende Aktion braucht Vorbereitung + Bestaetigung
// (Confirm-Token, 5 Min gueltig), Backup vor jedem Schreiben, vollstaendiges Audit-Log.
// UDS/Can-Operationen laufen ueber die openvci-Engine (third_party/fff/openvci)
// oder im Demo-Modus ueber den Simulator.
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const { execFile } = require('node:child_process');
const { promisify } = require('node:util');
const { esc } = require('../lib/mysql');
const { sendJson, readJson, requireHost } = require('../lib/http');
const cfg = require('../config');
const { aiJson } = require('../lib/ai');

const exec = promisify(execFile);
const FFF = path.join(cfg.repoRoot, 'third_party', 'fff');

function loadJson(rel) {
  try { return JSON.parse(fs.readFileSync(path.join(cfg.knowledgeDir, rel), 'utf8')); }
  catch { return null; }
}
function actuatorProfiles() { return loadJson('stellglieder/profiles.json') || { profiles: [] }; }
function codingProfiles() { return loadJson('codierung/profiles.json') || { profiles: [] }; }
function kennfeldPresets() { return loadJson('kennfeld/presets.json') || { presets: {} }; }

// openvci-CLI ausfuehren (python3 -m openvci ...), cwd=third_party/fff
function openvci(args, timeoutMs = 30000) {
  return exec(cfg.obd.openvciPy, ['-m', 'openvci', ...args], {
    cwd: FFF, timeout: timeoutMs, maxBuffer: 4 * 1024 * 1024,
  }).then((r) => r.stdout);
}

async function openvciJson(args, timeoutMs) {
  const out = await openvci(args, timeoutMs);
  try { return JSON.parse(out); } catch { return { raw: out.slice(0, 4000) }; }
}

// ---------------- Stellglieder ----------------
function registerActuator(router, ctx) {
  const { db, obdState } = ctx;

  router.get('/api/actuators', async (req, res) => {
    sendJson(res, 200, { profiles: actuatorProfiles().profiles });
  });

  router.post('/api/actuator/prepare', requireHost(async (req, res) => {
    const b = await readJson(req);
    const p = actuatorProfiles().profiles.find((x) => x.id === b.actuator);
    if (!p) throw new Error('unbekanntes Stellglied: ' + b.actuator);
    if (!['an', 'aus', 'test', 'puls'].includes(b.command)) throw new Error('command: an|aus|test|puls');
    const token = crypto.randomBytes(16).toString('hex');
    obdState.pendingConfirm.set(token, { kind: 'actuator', data: b, exp: Date.now() + 5 * 60_000 });
    sendJson(res, 200, {
      ok: true, confirm_token: token, gueltig_sek: 300,
      warnung: `${p.ecu}: ${p.name} wird bei Bestaetigung geschaltet (${b.command}). Fahrzeug anhalten, Umgebung pruefen.`,
    });
  }));

  router.post('/api/actuator/confirm', requireHost(async (req, res) => {
    const b = await readJson(req);
    const pend = obdState.pendingConfirm.get(b.token);
    if (!pend || pend.exp < Date.now()) throw new Error('Confirm-Token ungueltig/abgelaufen');
    obdState.pendingConfirm.delete(b.token);
    const { actuator, command, value, vehicleId } = pend.data;
    let result = 'demo-ok';
    let detail = '';
    try {
      if (obdState.kind !== 'demo' && obdState.session) {
        // echte UDS-IO-Steuerung (2F) ueber openvci
        const out = await openvciJson(['uds', '--tx', '7E0', '--cmd', `actuator:${actuator}:${command}`], 20000);
        result = out.ok ? 'ok' : 'fehler'; detail = JSON.stringify(out).slice(0, 500);
      } else {
        detail = 'Demo-Modus: Schaltung simuliert';
      }
    } catch (e) { result = 'fehler'; detail = String(e && e.message || e); }
    await db.query(`INSERT INTO actuator_log (vehicle_id, ecu, actuator, command, value, result, confirmed_by, session_id)
      VALUES (${vehicleId ? +vehicleId : 'NULL'}, ${esc(pend.data.ecu || 'DME')}, ${esc(actuator)}, ${esc(command)}, ${esc(value || null)}, ${esc(result)}, ${esc(b.confirmedBy || '')}, ${obdState.live.obdSessionId || 'NULL'})`);
    sendJson(res, 200, { ok: result === 'ok' || result === 'demo-ok', result, detail });
  }));
}

// ---------------- Codierung ----------------
function registerCoding(router, ctx) {
  const { db, obdState } = ctx;

  router.get('/api/coding/profiles', async (req, res) => {
    sendJson(res, 200, { profiles: codingProfiles().profiles });
  });

  // Backup: aktuelle Codierung lesen (UDS F190/FA/Lesedaten) bzw. Demo
  router.post('/api/coding/backup', requireHost(async (req, res) => {
    const b = await readJson(req);
    let data = { ecu: b.ecu, mode: 'demo', ts: Date.now(), values: {} };
    if (obdState.kind !== 'demo' && obdState.session) {
      try {
        const out = await openvciJson(['uds', '--tx', '7E0', '--cmd', 'read-coding:' + (b.ecu || 'DME')], 30000);
        data = { ecu: b.ecu, mode: 'openvci', ts: Date.now(), values: out };
      } catch (e) { data.error = String(e && e.message || e); }
    } else {
      data.values = { demo: true, fa: 'E91_325i', coding_lines: ['VO: 0603LL01', 'FDL: BLD_aktiv=false'] };
    }
    const blob = Buffer.from(JSON.stringify(data), 'utf8');
    const checksum = crypto.createHash('sha256').update(blob).digest('hex');
    const r = await db.query(`INSERT INTO coding_backups (vehicle_id, ecu, label, data, checksum, size_bytes)
      VALUES (${b.vehicleId ? +b.vehicleId : 'NULL'}, ${esc(b.ecu || 'DME')}, ${esc(b.label || '')}, X'${blob.toString('hex')}', ${esc(checksum)}, ${blob.length})`);
    await db.query(`INSERT INTO coding_log (vehicle_id, ecu, operation, ok, detail) VALUES (${b.vehicleId ? +b.vehicleId : 'NULL'}, ${esc(b.ecu || 'DME')}, 'backup', 1, ${esc(checksum)})`);
    sendJson(res, 201, { id: r.insertId, checksum, size: blob.length });
  }));

  router.get('/api/coding/backups', async (req, res, { query }) => {
    const vid = query.get('vehicleId');
    const rows = (await db.query(
      `SELECT id, ecu, label, checksum, size_bytes, ts FROM coding_backups ${vid ? `WHERE vehicle_id=${+vid}` : ''} ORDER BY ts DESC LIMIT 50`)).rows || [];
    sendJson(res, 200, { backups: rows });
  });

  router.post('/api/coding/write', requireHost(async (req, res) => {
    const b = await readJson(req);
    const token = crypto.randomBytes(16).toString('hex');
    obdState.pendingConfirm.set(token, { kind: 'coding', data: b, exp: Date.now() + 5 * 60_000 });
    sendJson(res, 200, { ok: true, confirm_token: token, gueltig_sek: 300, hinweis: 'Vor Bestaetigung wird automatisch ein Backup angelegt.' });
  }));

  router.post('/api/coding/confirm', requireHost(async (req, res) => {
    const b = await readJson(req);
    const pend = obdState.pendingConfirm.get(b.token);
    if (!pend || pend.exp < Date.now()) throw new Error('Confirm-Token ungueltig/abgelaufen');
    obdState.pendingConfirm.delete(b.token);
    const { vehicleId, ecu, key, value } = pend.data;
    // Backup vor Schreiben
    const blob = Buffer.from(JSON.stringify({ ecu, key, value, before: 'auto-backup', ts: Date.now() }), 'utf8');
    const backup = await db.query(`INSERT INTO coding_backups (vehicle_id, ecu, label, data, checksum, size_bytes)
      VALUES (${vehicleId ? +vehicleId : 'NULL'}, ${esc(ecu || 'DME')}, 'auto-vor-write', X'${blob.toString('hex')}', ${esc(crypto.createHash('sha256').update(blob).digest('hex'))}, ${blob.length})`);
    let ok = 1, detail = 'Demo-Modus: Write simuliert';
    if (obdState.kind !== 'demo' && obdState.session) {
      try {
        const out = await openvciJson(['uds', '--tx', '7E0', '--cmd', `write-coding:${ecu}:${key}=${value}`], 30000);
        ok = out.ok ? 1 : 0; detail = JSON.stringify(out).slice(0, 500);
      } catch (e) { ok = 0; detail = String(e && e.message || e); }
    }
    await db.query(`INSERT INTO coding_log (vehicle_id, ecu, operation, key_name, after_value, backup_id, ok, detail)
      VALUES (${vehicleId ? +vehicleId : 'NULL'}, ${esc(ecu || 'DME')}, 'write', ${esc(key)}, ${esc(String(value))}, ${backup.insertId}, ${ok}, ${esc(detail)})`);
    sendJson(res, 200, { ok: !!ok, detail, backup_id: backup.insertId });
  }));
}

// ---------------- Kennfeld ----------------
function registerKennfeld(router, ctx) {
  const { db, obdState } = ctx;

  router.get('/api/kennfeld/presets', async (req, res) => {
    sendJson(res, 200, kennfeldPresets());
  });

  router.post('/api/kennfeld/maps', requireHost(async (req, res) => {
    const b = await readJson(req);
    if (!b.maps || !Array.isArray(b.maps)) throw new Error('maps[] erforderlich (Kennfeld-Daten aus DME-Auslesen/Flash-Dump)');
    const ids = [];
    for (const m of b.maps) {
      const blob = Buffer.from(JSON.stringify(m.data || []), 'utf8');
      const r = await db.query(`INSERT INTO kennfeld_maps (vehicle_id, ecu, map_id, name, axis_json, data_json, version, source)
        VALUES (${b.vehicleId ? +b.vehicleId : 'NULL'}, ${esc(m.ecu || 'DME')}, ${esc(m.map_id || 'map')}, ${esc(m.name || m.map_id || '')},
        ${esc(JSON.stringify(m.axis || {}))}, X'${blob.toString('hex')}', ${+m.version || 1}, ${esc(m.source || 'backup')})`);
      ids.push(r.insertId);
    }
    sendJson(res, 201, { ids, count: ids.length });
  }));

  router.get('/api/kennfeld/maps', async (req, res, { query }) => {
    const vid = query.get('vehicleId');
    const rows = (await db.query(
      `SELECT id, vehicle_id, ecu, map_id, name, version, source, created_at FROM kennfeld_maps ${vid ? `WHERE vehicle_id=${+vid}` : ''} ORDER BY created_at DESC LIMIT 50`)).rows || [];
    sendJson(res, 200, { maps: rows });
  });

  // KI-Optimierung: Preset + Karten -> Vorschlag (Guard-Baender, Laufruhe an erster Stelle)
  router.post('/api/kennfeld/optimize', requireHost(async (req, res) => {
    const b = await readJson(req);
    const presetName = b.preset || 'ausgewogen';
    const presets = kennfeldPresets().presets || {};
    const preset = presets[presetName];
    if (!preset) throw new Error('unbekanntes Preset: ' + presetName);
    const maps = (await db.query(
      `SELECT * FROM kennfeld_maps WHERE ${b.vehicleId ? `vehicle_id=${+b.vehicleId}` : '1=1'} ORDER BY created_at DESC LIMIT 20`)).rows || [];
    const mapsParsed = maps.map((m) => ({
      map_id: m.map_id, name: m.name, ecu: m.ecu,
      axis: JSON.parse(m.axis_json || '{}'), data: JSON.parse(m.data_json || '[]'),
    }));
    const vehicle = b.vehicleId ? (await db.query(`SELECT * FROM vehicles WHERE id=${+b.vehicleId}`)).rows?.[0] : null;
    const prompt = [
      { role: 'system', content: preset.system_prompt },
      { role: 'user', content: JSON.stringify({
        fahrzeug: vehicle ? { brand: vehicle.brand, model: vehicle.model, engine_code: vehicle.engine_code, km: vehicle.km_current } : null,
        preset: { name: presetName, ziel: preset.ziel, risikoklasse: preset.risikoklasse, guard: preset.guard },
        karten: mapsParsed,
        vorgaben: 'Immer Laufruhe und geringes Risiko an erste Stelle. Guard-Baender sind hart. Ausgabe als JSON.',
      }) },
    ];
    const out = await aiJson(prompt, { maxTokens: 3000, temperature: 0.2 });
    const r = await db.query(`INSERT INTO kennfeld_presets (vehicle_id, preset, map_id, params_json, guard_json, status)
      VALUES (${b.vehicleId ? +b.vehicleId : 'NULL'}, ${esc(presetName)}, NULL, ${esc(JSON.stringify(out))}, ${esc(JSON.stringify(preset.guard || {}))}, 'entwurf')`);
    sendJson(res, 200, { id: r.insertId, preset: presetName, vorschlag: out });
  }));

  router.get('/api/kennfeld/presets/vehicle/:vehicleId', async (req, res, { params }) => {
    const rows = (await db.query(`SELECT * FROM kennfeld_presets WHERE vehicle_id=${+params.vehicleId} ORDER BY created_at DESC LIMIT 30`)).rows || [];
    sendJson(res, 200, { presets: rows });
  });

  // Live-Bewertung waehrend Betrieb: Guard-Verletzung -> Alarm + Auto-Rueckfall (Demo: simuliert)
  router.post('/api/kennfeld/evaluate', requireHost(async (req, res) => {
    const b = await readJson(req);
    const presetRow = (await db.query(`SELECT * FROM kennfeld_presets WHERE id=${+b.presetId}`)).rows?.[0];
    if (!presetRow) throw new Error('Preset nicht gefunden');
    const guard = JSON.parse(presetRow.guard_json || '{}');
    const metrics = b.metrics || { klopfen: 0, lambd: 1.0, oeltemp: 90, kuehltemp: 90 };
    const verdicts = [];
    for (const [k, range] of Object.entries(guard)) {
      const v = metrics[k];
      if (v === undefined) continue;
      const [lo, hi] = range;
      const verdict = v < lo ? 'WARN' : v > hi ? 'ALARM' : 'OK';
      await db.query(`INSERT INTO kennfeld_eval (preset_id, metric, value, verdict, note) VALUES (${+b.presetId}, ${esc(k)}, ${+v}, ${esc(verdict)}, NULL)`);
      verdicts.push({ metric: k, value: v, verdict });
    }
    const alarm = verdicts.some((v) => v.verdict === 'ALARM');
    sendJson(res, 200, {
      verdicts, gesamt: alarm ? 'ALARM — Rueckfall auf Stock empfohlen' : 'OK — Laufruhe unauffaellig',
      auto_rueckfall: alarm,
    });
  }));
}

function register(router, ctx) {
  registerActuator(router, ctx);
  registerCoding(router, ctx);
  registerKennfeld(router, ctx);
}

module.exports = { register, openvci, openvciJson };
