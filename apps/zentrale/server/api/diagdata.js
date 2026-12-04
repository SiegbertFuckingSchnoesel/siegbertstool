// KFZ-Zentrale — API: Diagnose-Datenbank
// CAN-Matrizen (opendbc), ODX-Extraktion (ECUs/DIDs/Routinen/Security),
// Grundeinstell-Routinen, Adresskonflikte, RE-Kataloge.
// Lesend; schreibende Diagnose-Operationen bleiben in diag.js/obd.js.
'use strict';
const { esc } = require('../lib/mysql');
const { sendJson } = require('../lib/http');

const CATALOG_CATS = ['diag-tools', 'diag-coding', 'diag-security', 'diag-standards',
  'diag-addressing', 'tool-funktionen', 'tool-artefakte', 're-methoden'];

function jparse(s, fb) { try { return JSON.parse(s); } catch { return fb; } }

function register(router, ctx) {
  const { db } = ctx;

  // Marken mit Statistik aus den DBC-Matrizen
  router.get('/api/diagdata/brands', async (req, res) => {
    const r = await db.query(`
      SELECT brand, COUNT(*) msgs, COUNT(DISTINCT sender) senders, COUNT(DISTINCT source_file) files
        FROM can_messages GROUP BY brand ORDER BY msgs DESC`);
    sendJson(res, 200, { brands: r.rows || [] });
  });

  // Botschaften je Marke, optional Suchfilter (Name/ID/Sender)
  router.get('/api/diagdata/messages', async (req, res, { query }) => {
    const brand = query.get('brand') || '';
    const q = (query.get('q') || '').toLowerCase();
    const limit = Math.min(+(query.get('limit') || 200), 500);
    let sql = `
      SELECT m.brand, m.bus, m.can_id_hex, m.can_id, m.message, m.dlc, m.sender, m.source_file,
             (SELECT COUNT(*) FROM can_signals s
               WHERE s.brand = m.brand AND s.can_id_hex = m.can_id_hex AND s.source_file = m.source_file) signals
        FROM can_messages m WHERE 1=1`;
    if (brand) sql += ` AND m.brand = ${esc(brand)}`;
    if (q) sql += ` AND (LOWER(m.message) LIKE ${esc('%' + q + '%')} OR m.can_id_hex LIKE ${esc('%' + q + '%')} OR LOWER(m.sender) LIKE ${esc('%' + q + '%')})`;
    sql += ` ORDER BY m.can_id LIMIT ${limit}`;
    const r = await db.query(sql);
    sendJson(res, 200, { messages: r.rows || [] });
  });

  // Signaldetails zu einer Botschaft (Bitlage, Skalierung, Checksummen-Rollen)
  router.get('/api/diagdata/signals', async (req, res, { query }) => {
    const brand = query.get('brand') || '';
    const msg = query.get('msg_id') || '';
    const file = query.get('file') || '';
    const r = await db.query(`
      SELECT signal_name, start_bit, length_bits, byte_order, sign, factor, offset_value,
             min, max, unit, role, receivers
        FROM can_signals
       WHERE brand = ${esc(brand)} AND can_id_hex = ${esc(msg)}
         ${file ? `AND source_file = ${esc(file)}` : ''}
       ORDER BY start_bit + 0`);
    sendJson(res, 200, { signals: r.rows || [] });
  });

  // Grundeinstell-Routinen (Pruefablaeufe als Klassen, RID herstellerspezifisch)
  router.get('/api/diagdata/routines', async (req, res) => {
    const r = await db.query(
      `SELECT title, content, tags FROM knowledge_docs WHERE category = 'diag-routine' ORDER BY title`);
    sendJson(res, 200, { routines: (r.rows || []).map((x) => ({ title: x.title, tags: x.tags, ...jparse(x.content, {}) })) });
  });

  // ODX-Extraktion: ECU-Adressen + Zaehler + Adresskonflikte gegen DBC
  router.get('/api/diagdata/odx', async (req, res) => {
    const [ecus, cnt, conf] = await Promise.all([
      db.query(`SELECT source_pdx, ecu, layer_type, recv_id_hex, send_id_hex, func_req_id_hex, state_charts
                  FROM odx_ecus ORDER BY source_pdx, ecu`),
      db.query(`SELECT (SELECT COUNT(*) FROM odx_services) services,
                       (SELECT COUNT(*) FROM odx_dids) dids,
                       (SELECT COUNT(*) FROM odx_routines) routinen,
                       (SELECT COUNT(*) FROM odx_security) security`),
      db.query(`SELECT source_pdx, ecu, art, diag_id_hex, dbc_brand, dbc_bus,
                       dbc_msg_id_hex, dbc_msg_name, dbc_source_file FROM odx_conflicts`),
    ]);
    sendJson(res, 200, { ecus: ecus.rows || [], counts: (cnt.rows || [])[0] || {}, conflicts: conf.rows || [] });
  });

  // Kataloge: Werkzeuge, Codier-/Security-Verfahren, Standards, RE-Methodik
  router.get('/api/diagdata/catalog', async (req, res, { query }) => {
    const cat = query.get('category') || 'diag-tools';
    if (!CATALOG_CATS.includes(cat)) throw new Error('unbekannte Kategorie: ' + cat);
    const r = await db.query(
      `SELECT title, content FROM knowledge_docs WHERE category = ${esc(cat)} ORDER BY title`);
    sendJson(res, 200, { category: cat, docs: (r.rows || []).map((x) => jparse(x.content, { title: x.title })) });
  });
}

module.exports = { register };
