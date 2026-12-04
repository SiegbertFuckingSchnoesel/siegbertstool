// KFZ-Zentrale — API: Fahrzeuge, Halter, Kilometerstand, Historie, Arbeitsjournal
'use strict';
const { esc, escLike } = require('../lib/mysql');
const { sendJson, readJson } = require('../lib/http');
const { decodeVinLocal, kbaLookup, engineLookup } = require('./knowledge');

function rowToVehicle(r) {
  if (!r) return null;
  return {
    id: +r.id, vin: r.vin, hsn: r.hsn, tsn: r.tsn,
    brand: r.brand, model: r.model, variant: r.variant,
    engine_code: r.engine_code, fuel: r.fuel, power_kw: r.power_kw ? +r.power_kw : null,
    displacement_cm3: r.displacement_cm3 ? +r.displacement_cm3 : null,
    gearbox: r.gearbox, body: r.body, year_first_reg: r.year_first_reg,
    color: r.color, license_plate: r.license_plate, km_current: +r.km_current,
    status: r.status, notes: r.notes,
    created_at: r.created_at, updated_at: r.updated_at,
  };
}

async function vehicleDetail(db, id) {
  const v = (await db.query(`SELECT * FROM vehicles WHERE id=${+id}`)).rows?.[0];
  if (!v) throw new Error('Fahrzeug nicht gefunden');
  const owners = (await db.query(
    `SELECT o.*, vo.valid_from, vo.valid_until FROM vehicle_owners vo JOIN owners o ON o.id=vo.owner_id WHERE vo.vehicle_id=${+id} ORDER BY vo.valid_from DESC`)).rows || [];
  const dtcCount = (await db.query(
    `SELECT COUNT(*) AS c FROM dtc_events WHERE vehicle_id=${+id} AND status='aktiv'`)).rows?.[0]?.c || 0;
  const odometer = (await db.query(
    `SELECT km, ts FROM odometer_log WHERE vehicle_id=${+id} ORDER BY ts DESC LIMIT 10`)).rows || [];
  const work = (await db.query(
    `SELECT * FROM work_log WHERE vehicle_id=${+id} ORDER BY ts DESC LIMIT 20`)).rows || [];
  const rules = (await db.query(
    `SELECT * FROM service_rules WHERE vehicle_id=${+id} ORDER BY task`)).rows || [];
  return { ...rowToVehicle(v), owners, dtc_open: +dtcCount, odometer, work, service_rules: rules };
}

function register(router, ctx) {
  const { db } = ctx;

  router.get('/api/vehicles', async (req, res) => {
    const q = (ctx.q || '').trim();
    const rows = q
      ? (await db.query(`SELECT * FROM vehicles WHERE (brand LIKE ${escLike('%' + q + '%')} OR model LIKE ${escLike('%' + q + '%')} OR variant LIKE ${escLike('%' + q + '%')} OR vin LIKE ${escLike('%' + q + '%')} OR license_plate LIKE ${escLike('%' + q + '%')} OR CONCAT(hsn,' ',tsn) LIKE ${escLike('%' + q + '%')}) AND status!='verkauft' ORDER BY brand, model`)).rows
      : (await db.query(`SELECT * FROM vehicles ORDER BY status='aktiv' DESC, updated_at DESC`)).rows;
    sendJson(res, 200, { vehicles: (rows || []).map(rowToVehicle) });
  });

  router.post('/api/vehicles', async (req, res) => {
    const b = await readJson(req);
    if (!b.vin && !b.hsn && !b.brand) throw new Error('mindestens VIN, HSN/TSN oder Marke+Modell erforderlich');
    // Automatische Anreicherung: VIN-Decoding (lokal + NHTSA), KBA-Lookup, Motorcode
    let extra = {};
    if (b.vin) extra = { ...decodeVinLocal(b.vin) };
    if (b.hsn && b.tsn) {
      const kba = kbaLookup(b.hsn, b.tsn);
      if (kba) extra = { ...kba, ...extra };
    }
    const eng = b.engine_code ? engineLookup(b.engine_code) : null;
    const vin = b.vin ? String(b.vin).toUpperCase().replace(/[^A-Z0-9]/g, '') : null;
    if (vin && vin.length !== 17) throw new Error('VIN muss 17 Stellen haben');
    const dt = (v) => (v && String(v).trim()) ? esc(String(v).trim()) : 'NULL';
    const r = await db.query(`INSERT INTO vehicles
      (vin, hsn, tsn, brand, model, variant, engine_code, fuel, power_kw, displacement_cm3, gearbox, body, year_first_reg, color, license_plate, km_current, notes)
      VALUES (${esc(vin)}, ${esc(b.hsn || extra.hsn)}, ${esc(b.tsn || extra.tsn)},
        ${esc(b.brand || extra.brand || '')}, ${esc(b.model || extra.model || '')}, ${esc(b.variant || extra.variant || '')},
        ${esc(b.engine_code || extra.engine_code || '')}, ${esc(b.fuel || extra.fuel || '')},
        ${b.power_kw ?? extra.power_kw ?? 'NULL'}, ${b.displacement_cm3 ?? extra.displacement_cm3 ?? 'NULL'},
        ${esc(b.gearbox || extra.gearbox || '')}, ${esc(b.body || extra.body || '')},
        ${dt(b.year_first_reg || extra.year_first_reg)}, ${esc(b.color || '')},
        ${esc(b.license_plate || '')}, ${+b.km_current || 0}, ${esc(b.notes || '')})`);
    const id = r.insertId;
    if (+b.km_current > 0) await db.query(`INSERT INTO odometer_log (vehicle_id, km, source) VALUES (${id}, ${+b.km_current}, 'manuell')`);
    if (eng && eng.fuellmengen) await db.query(`INSERT INTO settings (k, v) VALUES ('fuellmengen_${id}', ${esc(JSON.stringify(eng.fuellmengen))} ) ON DUPLICATE KEY UPDATE v=VALUES(v)`);
    sendJson(res, 201, { id, vehicle: await vehicleDetail(db, id) });
  });

  router.get('/api/vehicles/:id', async (req, res, { params }) => {
    sendJson(res, 200, await vehicleDetail(db, params.id));
  });

  router.patch('/api/vehicles/:id', async (req, res, { params }) => {
    const b = await readJson(req);
    const sets = [];
    for (const k of ['brand', 'model', 'variant', 'engine_code', 'fuel', 'gearbox', 'body', 'color', 'license_plate', 'notes', 'status', 'hsn', 'tsn', 'year_first_reg']) {
      if (b[k] !== undefined) sets.push(`${k}=${esc(b[k])}`);
    }
    for (const k of ['power_kw', 'displacement_cm3']) {
      if (b[k] !== undefined) sets.push(`${k}=${+b[k] || 'NULL'}`);
    }
    if (sets.length) await db.query(`UPDATE vehicles SET ${sets.join(', ')} WHERE id=${+params.id}`);
    sendJson(res, 200, await vehicleDetail(db, params.id));
  });

  router.post('/api/vehicles/:id/odometer', async (req, res, { params }) => {
    const b = await readJson(req);
    const km = +b.km;
    if (!(km > 0)) throw new Error('km erforderlich');
    await db.query(`INSERT INTO odometer_log (vehicle_id, km, source) VALUES (${+params.id}, ${km}, ${esc(b.source || 'manuell')})`);
    await db.query(`UPDATE vehicles SET km_current=${km} WHERE id=${+params.id} AND km_current<${km}`);
    sendJson(res, 200, { ok: true, km });
  });

  router.get('/api/vehicles/:id/history', async (req, res, { params }) => {
    const id = +params.id;
    const dtc = (await db.query(`SELECT id, ts, km, ecu, code, status, description FROM dtc_events WHERE vehicle_id=${id} ORDER BY ts DESC LIMIT 200`)).rows || [];
    const work = (await db.query(`SELECT id, ts, km, type, title, description, cost_eur, labor_min, performed_by FROM work_log WHERE vehicle_id=${id} ORDER BY ts DESC LIMIT 200`)).rows || [];
    const odo = (await db.query(`SELECT id, km, ts, source FROM odometer_log WHERE vehicle_id=${id} ORDER BY ts DESC LIMIT 200`)).rows || [];
    sendJson(res, 200, { timeline: { dtc, work, odometer: odo } });
  });

  router.post('/api/vehicles/:id/work', async (req, res, { params }) => {
    const b = await readJson(req);
    if (!b.title) throw new Error('title erforderlich');
    const r = await db.query(`INSERT INTO work_log (vehicle_id, km, type, title, description, parts_json, cost_eur, labor_min, performed_by)
      VALUES (${+params.id}, ${b.km ? +b.km : 'NULL'}, ${esc(b.type || 'sonstiges')}, ${esc(b.title)}, ${esc(b.description || '')},
      ${b.parts ? esc(JSON.stringify(b.parts)) : 'NULL'}, ${b.cost_eur ? +b.cost_eur : 'NULL'}, ${b.labor_min ? +b.labor_min : 'NULL'}, ${esc(b.performed_by || '')})`);
    sendJson(res, 201, { id: r.insertId, ok: true });
  });

  // Halter
  router.post('/api/owners', async (req, res) => {
    const b = await readJson(req);
    if (!b.name) throw new Error('name erforderlich');
    const r = await db.query(`INSERT INTO owners (name, relation, contact, notes) VALUES (${esc(b.name)}, ${esc(b.relation || '')}, ${esc(b.contact || '')}, ${esc(b.notes || '')})`);
    sendJson(res, 201, { id: r.insertId });
  });

  router.post('/api/vehicles/:id/owners', async (req, res, { params }) => {
    const b = await readJson(req);
    if (!b.owner_id) throw new Error('owner_id erforderlich');
    await db.query(`INSERT INTO vehicle_owners (vehicle_id, owner_id, valid_from, valid_until) VALUES (${+params.id}, ${+b.owner_id}, ${esc(b.valid_from || null)}, ${esc(b.valid_until || null)})`);
    sendJson(res, 201, { ok: true });
  });
}

module.exports = { register, rowToVehicle, vehicleDetail };
