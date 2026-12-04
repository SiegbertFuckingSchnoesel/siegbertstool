// KFZ-Zentrale — Hauptserver: HTTP-API + WebSocket (Live) + Static PWA
// Aufruf: node apps/zentrale/server/index.js   (laeuft auf rpi8g, Port 5100)
'use strict';
const http = require('node:http');
const cfg = require('./config');
const { Router, sendJson, serveStatic } = require('./lib/http');
const { WSServer } = require('./lib/ws');
const { Pool } = require('./lib/mysql');
const { makeObdState, startLive, stopLive } = require('./api/obd');

const path = require('node:path');
const clientDir = path.join(__dirname, '..', 'client');

const db = new Pool(cfg.db, cfg.db.poolSize);
const obdState = makeObdState();
const ctx = { db, obdState, cfg, authKey: cfg.uiKey, workerKey: cfg.workerKey };

const router = new Router();
require('./api/vehicles').register(router, ctx);
require('./api/knowledge').register(router, ctx);
require('./api/service').register(router, ctx);
require('./api/obd').register(router, ctx);
require('./api/diag').register(router, ctx);
require('./api/diagdata').register(router, ctx);
require('./api/jobs').register(router, ctx);
require('./api/jarvis').register(router, ctx);
require('./api/sis').register(router, ctx);
require('./api/vision').register(router, ctx);

// Worker-Claim separat absichern (KFZ_WORKER_KEY)
router.post('/api/jobs/claim', async (req, res) => {
  const ok = !cfg.workerKey ||
    req.headers['x-kfz-worker'] === cfg.workerKey ||
    req.headers['x-kfz-key'] === cfg.workerKey;
  if (!ok) return sendJson(res, 401, { error: 'Worker-Key erforderlich' });
  const { readJson } = require('./lib/http');
  const b = await readJson(req);
  const { esc } = require('./lib/mysql');
  const types = (b.types && b.types.length) ? `AND type IN (${b.types.map((t) => esc(t)).join(',')})` : '';
  const claim = await db.query(
    `UPDATE jobs SET status='running', started_at=NOW()
     WHERE id=(SELECT id FROM (SELECT id FROM jobs WHERE status='queued' ${types} ORDER BY priority ASC, id ASC LIMIT 1) t)`);
  if (!(claim.affectedRows > 0)) return sendJson(res, 200, { job: null });
  const row = (await db.query(
    `SELECT j.* FROM jobs j WHERE j.status='running' ORDER BY j.started_at DESC LIMIT 1`)).rows?.[0];
  sendJson(res, 200, { job: row });
}, { auth: false });

const ws = new WSServer();
ws.on('live-start', (conn, msg) => {
  if (conn.meta.client !== 'host') {
    conn.send({ type: 'error', error: 'Live-Monitoring (OBD) nur auf Geraeten mit Host-Zugriff.' });
    return;
  }
  const r = startLive(obdState, db, msg, conn);
  conn.send({ type: 'live-started', ...r });
});
ws.on('live-stop', (conn) => {
  stopLive(obdState, db);
  ws.broadcast({ type: 'live-stopped' });
  conn.send({ type: 'live-stopped', ok: true });
});
ws.on('obd-status', (conn) => {
  conn.send({
    type: 'obd-status',
    connected: !!obdState.session, transport: obdState.kind,
    live: { running: obdState.live.running, pids: obdState.live.pids, rate: obdState.live.rate },
  });
});
ws.onOpen = (conn) => conn.send({ type: 'hello', server: 'kfz-zentrale', version: cfg.version });

const server = http.createServer(async (req, res) => {
  // Client-Klasse: "host" (LAN / native App mit Host-Key) vs "web"
  const ra = (req.socket.remoteAddress || '').replace(/^::ffff:/, '');
  const isHost = ra.startsWith(cfg.lanPrefix) ||
    (cfg.hostKey && req.headers['x-kfz-host'] === cfg.hostKey);
  req.kfzClient = isHost ? 'host' : 'web';
  req.kfzRemote = ra;

  // Health immer offen (auch ohne Key)
  if (req.url === '/api/health') {
    let dbOk = false;
    try { dbOk = !!(await db.query('SELECT 1 AS ok')).rows; } catch (_) {}
    return sendJson(res, 200, {
      ok: true, db: dbOk, version: cfg.version,
      client: req.kfzClient, remote: ra,
      obd: { connected: !!obdState.session, transport: obdState.kind },
      live: obdState.live.running, workers: ws.size, ts: new Date().toISOString(),
    });
  }
  try {
    const handled = await router.dispatch(req, res, ctx);
    if (!handled) serveStatic(cfg.repoRoot, clientDir)(req, res);
  } catch (e) {
    sendJson(res, 500, { error: String(e && e.message || e) });
  }
});

server.on('upgrade', (req, sock) => {
  const url = req.url || '';
  if (url.startsWith('/ws')) {
    const ra = (req.socket.remoteAddress || '').replace(/^::ffff:/, '');
    const isHost = ra.startsWith(cfg.lanPrefix) ||
      (cfg.hostKey && req.headers['x-kfz-host'] === cfg.hostKey);
    req.kfzClient = isHost ? 'host' : 'web';
    ws.handleUpgrade(req, sock, (conn) => { conn.meta.client = req.kfzClient; });
  }
  else sock.destroy();
});

server.listen(cfg.port, cfg.host, () => {
  console.log(`[kfz-zentrale] ${cfg.host}:${cfg.port} | UI-Key: ${cfg.uiKey ? 'aktiv' : 'aus (nur LAN)'} | DB ${cfg.db.user}@${cfg.db.host}:${cfg.db.port}/${cfg.db.database}`);
});

async function shutdown() {
  console.log('[kfz-zentrale] shutdown');
  try { stopLive(obdState, db); } catch (_) {}
  try { obdState.session && obdState.session.close(); } catch (_) {}
  try { await db.close(); } catch (_) {}
  process.exit(0);
}
process.on('SIGTERM', shutdown);
process.on('SIGINT', shutdown);
