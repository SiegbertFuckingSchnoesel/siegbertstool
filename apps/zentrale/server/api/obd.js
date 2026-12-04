// KFZ-Zentrale — API: OBD (Verbindung, Fehlerspeicher, VIN/km, Live-Monitoring)
'use strict';
const { esc } = require('../lib/mysql');
const { sendJson, readJson, requireHost } = require('../lib/http');
const cfg = require('../config');
const { ElmSession } = require('../obd/elm327');
const transports = require('../obd/transports');
const { dtcLookup } = require('./knowledge');
const { PIDS, DEFAULT_WATCH } = require('../obd/pids');

// Aktive OBD-Verbindung (Singleton — ein Dongle, viele Clients via Broadcast)
function makeObdState() {
  return {
    session: null, transport: null, kind: null,
    connecting: false, lastError: null,
    live: { running: false, pids: [], rate: 2, timer: null, sessionId: null, vehicleId: null, observers: new Set() },
    pendingConfirm: new Map(),
  };
}

async function connectObd(state, db, body) {
  if (state.session) throw new Error('bereits verbunden — erst trennen (disconnect)');
  const kind = body.transport || cfg.obd.defaultTransport;
  state.connecting = true;
  try {
    const opts = kind === 'tcp' ? { host: body.host || cfg.obd.tcpHost, port: +body.port || cfg.obd.tcpPort }
      : kind === 'serial' ? { dev: body.dev || cfg.obd.serialDev, baud: +body.baud || cfg.obd.serialBaud }
      : {};
    const t = await transports.connect(kind, opts, (...a) => console.log('[obd]', ...a));
    const s = new ElmSession(t, (...a) => console.log('[elm]', ...a));
    const init = await s.init();
    state.transport = t; state.session = s; state.kind = kind;
    const r = await db.query(
      `INSERT INTO obd_sessions (vehicle_id, transport, protocol, ecus_json, notes) VALUES (${body.vehicleId ? +body.vehicleId : 'NULL'}, ${esc(kind)}, ${esc(init.protocol || '?')}, '[]', ${esc(body.notes || '')})`);
    state.live.obdSessionId = r.insertId;
    return { ok: true, transport: kind, protocol: init.protocol, sessionId: r.insertId, probe: init.probe };
  } catch (e) {
    state.lastError = String(e && e.message || e);
    throw e;
  } finally { state.connecting = false; }
}

async function disconnectObd(state, db) {
  if (state.live.running) stopLive(state, db);
  if (state.session) { state.session.close(); state.session = null; state.transport = null; }
  if (state.live.obdSessionId) {
    await db.query(`UPDATE obd_sessions SET ts_end=NOW() WHERE id=${state.live.obdSessionId}`).catch(() => {});
  }
  return { ok: true };
}

async function scanDtc(state, db, vehicleId) {
  const s = state.session;
  if (!s) throw new Error('keine OBD-Verbindung');
  const dtcs = await s.readDtc();
  const enriched = dtcs.map((d) => {
    const info = dtcLookup(d.code, null);
    return { ...d, description: info.generic?.de || info.generic?.en || info.oem?.text || null };
  });
  // km-Stand + Fahrzeug-ID mitloggen
  const v = vehicleId ? (await db.query(`SELECT km_current FROM vehicles WHERE id=${+vehicleId}`)).rows?.[0] : null;
  const km = v ? +v.km_current : null;
  for (const d of enriched) {
    await db.query(`INSERT INTO dtc_events (vehicle_id, session_id, km, ecu, code, status, description, freeze_json)
      VALUES (${vehicleId ? +vehicleId : 'NULL'}, ${state.live.obdSessionId || 'NULL'}, ${km || 'NULL'}, 'OBD-II', ${esc(d.code)}, ${esc(d.status)}, ${esc(d.description || '')}, NULL)`);
  }
  if (state.live.obdSessionId) {
    await db.query(`UPDATE obd_sessions SET dtc_count=${enriched.length} WHERE id=${state.live.obdSessionId}`);
  }
  return { dtcs: enriched, count: enriched.length, sessionId: state.live.obdSessionId };
}

async function clearDtc(state, db, vehicleId) {
  const s = state.session;
  if (!s) throw new Error('keine OBD-Verbindung');
  const r = await s.clearDtc();
  await db.query(`UPDATE dtc_events SET status='geloescht', cleared_at=NOW() WHERE vehicle_id=${+vehicleId} AND status IN ('aktiv','vorlaeufig')`);
  await db.query(`INSERT INTO work_log (vehicle_id, type, title, description) VALUES (${+vehicleId}, 'diagnose', 'Fehlerspeicher geloescht', 'per OBD (Mode 04)')`);
  return r;
}

async function readInfo(state, db, vehicleId) {
  const s = state.session;
  if (!s) throw new Error('keine OBD-Verbindung');
  const vin = await s.readVin();
  const ecus = await s.ecuScan().catch(() => []);
  // Kilometerstand via PID 21 (falls unterstuetzt)
  let km = null;
  try { const r = await s.readPid('21'); if (r.value) km = Math.round(r.value); } catch { /* nicht unterstuetzt */ }
  if (vehicleId && (km || vin)) {
    if (vin) await db.query(`UPDATE vehicles SET vin=${esc(vin)} WHERE id=${+vehicleId} AND (vin IS NULL OR vin='')`);
    if (km) {
      await db.query(`UPDATE vehicles SET km_current=${km} WHERE id=${+vehicleId} AND km_current<${km}`);
      await db.query(`INSERT INTO odometer_log (vehicle_id, km, source) VALUES (${+vehicleId}, ${km}, 'obd')`);
    }
  }
  if (state.live.obdSessionId) {
    await db.query(`UPDATE obd_sessions SET ecus_json=${esc(JSON.stringify(ecus))} WHERE id=${state.live.obdSessionId}`);
  }
  return { vin, km, ecus };
}

// ---------- Live-Monitoring ----------
function startLive(state, db, body, ws) {
  const pids = (body.pids && body.pids.length ? body.pids : DEFAULT_WATCH)
    .filter((p) => PIDS[p]);
  const rate = Math.min(10, Math.max(1, +body.rate || 2));
  if (state.live.running) {
    state.live.observers.add(ws);
    return { ok: true, already: true, pids: state.live.pids, rate: state.live.rate };
  }
  db.query(`INSERT INTO live_sessions (vehicle_id, obd_session_id, pids_json, sample_rate, label) VALUES (${body.vehicleId ? +body.vehicleId : 'NULL'}, ${state.live.obdSessionId || 'NULL'}, ${esc(JSON.stringify(pids))}, ${rate}, ${esc(body.label || '')})`)
    .then((r) => { state.live.sessionId = r.insertId; })
    .catch(() => {});
  state.live.running = true;
  state.live.pids = pids; state.live.rate = rate; state.live.vehicleId = body.vehicleId || null;
  state.live.observers.add(ws);
  let batch = [];
  const interval = setInterval(async () => {
    if (!state.session) { stopLive(state, db); return; }
    for (const pid of state.live.pids) {
      try {
        const r = await state.session.readPid(pid);
        if (r.value === null || r.value === undefined) continue;
        const msg = { type: 'live', pid, name: r.name, value: r.value, unit: r.unit, ts: Date.now() };
        for (const o of state.live.observers) { try { o.send(msg); } catch (_) {} }
        batch.push([pid, r.value]);
      } catch { /* PID weg — weiter */ }
    }
    if (batch.length && state.live.sessionId) {
      const vals = batch.map(([pid, v]) => `(${state.live.sessionId}, ${esc(pid)}, ${+v.toFixed(2)})`).join(',');
      db.query(`INSERT INTO live_samples (live_session_id, pid, val) VALUES ${vals}`).catch(() => {});
      batch = [];
    }
  }, 1000 / rate);
  state.live.timer = interval;
  return { ok: true, pids, rate };
}

function stopLive(state, db) {
  if (state.live.timer) clearInterval(state.live.timer);
  state.live.running = false;
  state.live.timer = null;
  state.live.observers.clear();
  const sid = state.live.sessionId;
  state.live.sessionId = null;
  if (sid) db.query(`UPDATE live_sessions SET ts_end=NOW() WHERE id=${sid}`).catch(() => {});
  return { ok: true };
}

function register(router, ctx) {
  const { db, obdState } = ctx;

  router.post('/api/obd/connect', requireHost(async (req, res) => {
    const b = await readJson(req);
    const r = await connectObd(obdState, db, b);
    sendJson(res, 200, r);
  }));

  router.post('/api/obd/disconnect', requireHost(async (req, res) => {
    sendJson(res, 200, await disconnectObd(obdState, db));
  }));

  router.get('/api/obd/status', async (req, res) => {
    sendJson(res, 200, {
      connected: !!obdState.session, transport: obdState.kind,
      connecting: obdState.connecting, lastError: obdState.lastError,
      live: { running: obdState.live.running, pids: obdState.live.pids, rate: obdState.live.rate, observers: obdState.live.observers.size },
    });
  });

  router.get('/api/obd/pids', async (req, res) => {
    sendJson(res, 200, { pids: PIDS, defaultWatch: DEFAULT_WATCH });
  });

  router.post('/api/obd/scan-dtc', requireHost(async (req, res) => {
    const b = await readJson(req);
    sendJson(res, 200, await scanDtc(obdState, db, b.vehicleId));
  }));

  router.post('/api/obd/clear-dtc', requireHost(async (req, res) => {
    const b = await readJson(req);
    if (!b.vehicleId) throw new Error('vehicleId erforderlich');
    sendJson(res, 200, await clearDtc(obdState, db, b.vehicleId));
  }));

  router.post('/api/obd/read-info', requireHost(async (req, res) => {
    const b = await readJson(req);
    sendJson(res, 200, await readInfo(obdState, db, b.vehicleId));
  }));

  router.post('/api/obd/live/start', requireHost(async (req, res) => {
    const b = await readJson(req);
    sendJson(res, 200, startLive(obdState, db, b, null));
  }));

  router.post('/api/obd/live/stop', async (req, res) => {
    sendJson(res, 200, stopLive(obdState, db));
  });

  router.get('/api/obd/sessions/:vehicleId', async (req, res, { params }) => {
    const r = await db.query(`SELECT * FROM obd_sessions WHERE vehicle_id=${+params.vehicleId} ORDER BY ts_start DESC LIMIT 20`);
    sendJson(res, 200, { sessions: r.rows || [] });
  });

  router.get('/api/obd/live/session/:id', async (req, res, { params }) => {
    const id = +params.id;
    const sess = (await db.query(`SELECT * FROM live_sessions WHERE id=${id}`)).rows?.[0];
    const samples = (await db.query(
      `SELECT pid, val, ts FROM live_samples WHERE live_session_id=${id} ORDER BY ts ASC LIMIT 20000`)).rows || [];
    sendJson(res, 200, { session: sess, samples });
  });
}

module.exports = { register, makeObdState, connectObd, disconnectObd, startLive, stopLive };
