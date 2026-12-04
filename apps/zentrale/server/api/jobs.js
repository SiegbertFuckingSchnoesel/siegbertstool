// KFZ-Zentrale — API: Job-Queue (Worker), Teile, Preise (eBay Browse API), KI-Diagnosen
'use strict';
const { esc, escLike } = require('../lib/mysql');
const { sendJson, readJson } = require('../lib/http');
const cfg = require('../config');

// eBay OAuth (Client-Credentials, 2 h Cache)
let ebayToken = { v: null, exp: 0 };
async function ebayOAuth() {
  const { clientId, clientSecret } = cfg.research.ebay;
  if (!clientId || !clientSecret) throw new Error('eBay nicht konfiguriert (EBAY_CLIENT_ID/SECRET in kfz.env)');
  if (ebayToken.v && ebayToken.exp > Date.now()) return ebayToken.v;
  const basic = Buffer.from(`${clientId}:${clientSecret}`).toString('base64');
  const res = await fetch('https://api.ebay.com/identity/v1/oauth2/token', {
    method: 'POST',
    headers: { 'Authorization': 'Basic ' + basic, 'Content-Type': 'application/x-www-form-urlencoded' },
    body: 'grant_type=client_credentials&scope=https://api.ebay.com/oauth/api_scope',
    signal: AbortSignal.timeout(15_000),
  });
  if (!res.ok) throw new Error('eBay OAuth ' + res.status);
  const d = await res.json();
  ebayToken = { v: d.access_token, exp: Date.now() + (d.expires_in - 120) * 1000 };
  return ebayToken.v;
}

async function ebayPrice(query, limit = 12) {
  const tok = await ebayOAuth();
  const url = `https://api.ebay.com/buy/browse/v1/item_summary/search?q=${encodeURIComponent(query)}&limit=${limit}&filter=buyingOptions:FIXED_PRICE`;
  const res = await fetch(url, {
    headers: { 'Authorization': 'Bearer ' + tok, 'X-EBAY-C-MARKETPLACE-ID': 'EBAY_DE' },
    signal: AbortSignal.timeout(15_000),
  });
  if (!res.ok) throw new Error('eBay Browse ' + res.status);
  const d = await res.json();
  return (d.itemSummaries || []).map((i) => ({
    shop: 'eBay: ' + (i.seller?.username || ''),
    title: i.title, price: +(i.price?.value || 0), currency: i.price?.currency || 'EUR',
    url: i.itemWebUrl, availability: i.condition || 'neu', image: i.image?.imageUrl,
  }));
}

// ---------- Job-Queue ----------
function register(router, ctx) {
  const { db } = ctx;

  router.post('/api/jobs', async (req, res) => {
    const b = await readJson(req);
    const allowed = ['ai-diagnose', 'part-research', 'price-check', 'web-research', 'service-research', 'enginecode-research', 'dimo-sync'];
    if (!allowed.includes(b.type)) throw new Error('typ ungueltig: ' + allowed.join(', '));
    const r = await db.query(`INSERT INTO jobs (type, payload_json, priority) VALUES (${esc(b.type)}, ${esc(JSON.stringify(b.payload || {}))}, ${+b.priority || 5})`);
    sendJson(res, 201, { id: r.insertId, type: b.type });
  });

  router.get('/api/jobs', async (req, res, { query }) => {
    const status = query.get('status');
    const rows = (await db.query(
      `SELECT id, type, status, priority, created_at, started_at, finished_at, error, LEFT(result_json, 500) AS result_preview
       FROM jobs ${status ? `WHERE status=${esc(status)}` : ''} ORDER BY id DESC LIMIT 50`)).rows || [];
    sendJson(res, 200, { jobs: rows });
  });

  router.get('/api/jobs/:id', async (req, res, { params }) => {
    const row = (await db.query(`SELECT * FROM jobs WHERE id=${+params.id}`)).rows?.[0];
    if (!row) throw new Error('Job nicht gefunden');
    sendJson(res, 200, row);
  });

  // Worker-Schnittstelle: /api/jobs/claim und /api/jobs/:id/result —
  // claim-Route ist in index.js mit Worker-Key-Absicherung registriert;
  // hier nur das Ergebnis-Endpunkt des Workers.

  router.post('/api/jobs/:id/result', async (req, res, { params }) => {
    const b = await readJson(req);
    const newStatus = b.error ? 'failed' : 'done';
    await db.query(`UPDATE jobs SET status=${esc(newStatus)}, finished_at=NOW(), result_json=${esc(JSON.stringify(b.result || null))}, error=${esc(b.error || null)} WHERE id=${+params.id}`);
    sendJson(res, 200, { ok: true });
  });

  // ---------- Teile + Preise ----------
  router.get('/api/parts', async (req, res, { query }) => {
    const vid = query.get('vehicleId');
    const q = query.get('q');
    const conds = [];
    if (vid) conds.push(`vehicle_id=${+vid}`);
    if (q) conds.push(`(name LIKE ${escLike('%' + q + '%')} OR part_number LIKE ${escLike('%' + q + '%')} OR oem_number LIKE ${escLike('%' + q + '%')})`);
    const where = conds.length ? 'WHERE ' + conds.join(' AND ') : '';
    const rows = (await db.query(`SELECT * FROM parts ${where} ORDER BY created_at DESC LIMIT 100`)).rows || [];
    const withPrices = [];
    for (const p of rows) {
      const prices = (await db.query(`SELECT shop, price, currency, url, availability, ts FROM part_prices WHERE part_id=${p.id} ORDER BY ts DESC LIMIT 8`)).rows || [];
      withPrices.push({ ...p, prices });
    }
    sendJson(res, 200, { parts: withPrices });
  });

  router.post('/api/parts', async (req, res) => {
    const b = await readJson(req);
    if (!b.part_number || !b.name) throw new Error('part_number + name erforderlich');
    const r = await db.query(`INSERT INTO parts (vehicle_id, part_number, oem_number, name, manufacturer, category, notes)
      VALUES (${b.vehicleId ? +b.vehicleId : 'NULL'}, ${esc(b.part_number)}, ${esc(b.oem_number || null)}, ${esc(b.name)}, ${esc(b.manufacturer || null)}, ${esc(b.category || null)}, ${esc(b.notes || null)})`);
    sendJson(res, 201, { id: r.insertId });
  });

  // Preis-Check: eBay live + gespeicherte Preise
  router.post('/api/price-check', async (req, res) => {
    const b = await readJson(req);
    const q = b.query || b.part_number;
    if (!q) throw new Error('query oder part_number erforderlich');
    let ebay = null;
    try { ebay = await ebayPrice(q); } catch (e) { ebay = { error: String(e && e.message || e) }; }
    sendJson(res, 200, { query: q, ebay });
  });

  // ---------- KI-Diagnosen ----------
  router.get('/api/diagnoses', async (req, res, { query }) => {
    const vid = query.get('vehicleId');
    const rows = (await db.query(
      `SELECT id, vehicle_id, job_id, dtc_json, verdict_json, reasoning, model, created_at FROM diagnoses ${vid ? `WHERE vehicle_id=${+vid}` : ''} ORDER BY created_at DESC LIMIT 30`)).rows || [];
    sendJson(res, 200, { diagnoses: rows });
  });

  router.get('/api/diagnoses/:id', async (req, res, { params }) => {
    const row = (await db.query(`SELECT * FROM diagnoses WHERE id=${+params.id}`)).rows?.[0];
    if (!row) throw new Error('Diagnose nicht gefunden');
    sendJson(res, 200, row);
  });

  // Persistenz fuer den Worker (X-KFZ-Worker-Key)
  router.post('/api/diagnoses/store', async (req, res) => {
    const b = await readJson(req);
    const r = await db.query(`INSERT INTO diagnoses (vehicle_id, job_id, dtc_json, params_json, context_json, research_json, verdict_json, reasoning, model)
      VALUES (${b.vehicleId ? +b.vehicleId : 'NULL'}, ${b.jobId ? +b.jobId : 'NULL'}, ${esc(b.dtc_json || '[]')}, ${esc(b.params_json || '{}')},
      ${esc(b.context_json || 'NULL')}, ${esc(b.research_json || 'NULL')}, ${esc(b.verdict_json || 'NULL')},
      ${esc(b.reasoning || '')}, ${esc(b.model || 'workers-ai')})`);
    sendJson(res, 201, { id: r.insertId });
  });

  // AI-Proxy fuer den Worker (Token bleibt in der Zentrale/kfz.env)
  router.post('/api/ai/proxy', async (req, res) => {
    const b = await readJson(req);
    const { aiChat } = require('../lib/ai');
    const out = await aiChat(b.messages || [], { maxTokens: b.maxTokens || 2600, temperature: b.temperature ?? 0.25 });
    sendJson(res, 200, out);
  });
}

module.exports = { register, ebayPrice };
