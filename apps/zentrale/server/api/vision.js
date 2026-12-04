// KFZ-Zentrale — API: Foto-Tool (Vision-Import)
// TUV-Protokolle, Fahrzeugschein (ZB1), Fahrzeugbrief (ZB2), Photos ->
// strukturierte Extraktion -> Fahrzeug + Halter anlegen / Historie fuellen.
'use strict';
const { esc } = require('../lib/mysql');
const { sendJson, readJson, requireHost } = require('../lib/http');
const { visionExtract } = require('../lib/vision');
const { kbaLookup, decodeVinLocal } = require('./knowledge');

const SCHEMA = `{"typ":"fahrzeugschein|fahrzeugbrief|tuev_protokoll|foto",
 "fahrzeug":{"brand":"","model":"","variant":"","vin":"","hsn":"","tsn":"","engine_code":"","fuel":"","power_kw":null,"displacement_cm3":null,"first_reg":"","color":"","license_plate":""},
 "halter":{"name":"","address":"","city":"","birth_date":""},
 "tuev":{"date":"","km":null,"result":"ok|maengel|abweisung","maengel":[],"au_benzin":{"co_gemessen":null,"co_grenzwert":null,"lambda":null},"au_diesel":{"truebung":null,"grenzwert":null}},
 "sonstiges":""}`;

const PROMPTS = {
  schein: `Analysiere dieses Foto eines deutschen ZULASSUNGSBEWEIS (ZB1, Fahrzeugschein). Lies ALLE Felder moeglichst exakt ab. Antworte NUR mit JSON nach diesem Schema: ${SCHEMA} — fuelle "typ":"fahrzeugschein". Wichtige Felder: Marke/Modell (Feld 1), Typschluesselnummer HSN/TSN (2.1/2.2, 4-stellig/nur bei ZB1), VIN/Fahrgestellnummer (2.3 bei Brief, E – Fahrzeug-Ident-Nr), Erstzulassung (3), Name/Anschrift Halter (7 bzw. 8), Kennzeichen (1), Kraftstoff (3.1), Hubraum (3.2), Leistung in kW (P.2). Unsicheres weglassen (null), niemals raten.`,
  brief: `Analysiere dieses Foto eines deutschen FAHRZEUGBRIEFS (ZB2). Antworte NUR mit JSON nach Schema: ${SCHEMA} — "typ":"fahrzeugbrief". Wichtig: Marke (1), Typ (2), Pruefzeichen (2.4), VIN/Fahrgestellnummer (E), Erstzulassung (B), Eigentuemer Name+Anschrift (D.1/D.2 = Halter), Kraftstoff (L), Hubraum (P.1), Leistung kW (P.2). Unsicheres null.`,
  tuev: `Analysiere dieses Foto eines TUV/HU-AU-Protokolls (Pruefbericht). Antworte NUR mit JSON nach Schema: ${SCHEMA} — "typ":"tuev_protokoll". Lies ab: Datum der Pruefung, Kilometerstand/Pruefkilometerstand, Pruefergebnis (bestanden/Maengel/abgewiesen), alle aufgefuehrten Maengel als Liste, und falls AU-Werte erkennbar: CO-Gehalt gemessen + Grenzwert (Benziner) oder Truebungswert + Grenzwert (Diesel), Lambdawert. Halter = Inhaber des Fahrzeugs falls angegeben.`,
  auto: `Analysiere dieses Foto. Falls es ein Fahrzeug dokumentiert (Schein, Brief, TUV-Protokoll, Fahrtenschreiber, Armaturenbrett mit km-Stand), extrahiere ALLE erkennbaren Fahrzeug-/Halter-/Zahlendaten. Antworte NUR mit JSON nach Schema: ${SCHEMA} — "typ":"foto". Unsicheres null.`,
};

// Deutsche Datumsformate -> SQL-Datum ("07.2010" -> "2010-07-01", "01.07.2010" -> "2010-07-01")
function normalizeDate(s) {
  const t = String(s || '').trim();
  if (!t) return null;
  let m = t.match(/^(\d{1,2})\.(\d{1,2})\.(\d{4})$/); // TT.MM.JJJJ
  if (m) return `${m[3]}-${String(+m[2]).padStart(2, '0')}-${String(+m[1]).padStart(2, '0')}`;
  m = t.match(/^(\d{1,2})\.(\d{4})$/); // MM.JJJJ
  if (m) return `${m[2]}-${String(+m[1]).padStart(2, '0')}-01`;
  m = t.match(/^(\d{4})-(\d{1,2})/); // ISO
  if (m) return `${m[1]}-${String(+m[2]).padStart(2, '0')}-01`;
  return null;
}

async function createVehicleFromData(db, ex) {
  const f = ex.fahrzeug || {};
  const halter = ex.halter || {};
  // Anreicherung: VIN lokal + KBA
  const vinInfo = f.vin ? decodeVinLocal(f.vin) : {};
  const kbaEntry = (f.hsn && f.tsn) ? kbaLookup(f.hsn, f.tsn) : null;
  const brand = f.brand || kbaEntry?.brand || vinInfo.brand || '';
  const model = f.model || kbaEntry?.model || '';
  const powerKw = f.power_kw ?? kbaEntry?.power_kw ?? null;
  const firstReg = normalizeDate(f.first_reg);
  const dtSql = firstReg ? esc(firstReg) : 'NULL';
  const vin = f.vin ? String(f.vin).toUpperCase().replace(/[^A-Z0-9]/g, '') : null;
  const r = await db.query(`INSERT INTO vehicles
    (vin, hsn, tsn, brand, model, variant, engine_code, fuel, power_kw, displacement_cm3, color, license_plate, year_first_reg, km_current, notes)
    VALUES (${esc(vin)}, ${esc(f.hsn || kbaEntry?.hsn || '')}, ${esc(f.tsn || kbaEntry?.tsn || '')},
      ${esc(brand)}, ${esc(model)}, ${esc(f.variant || kbaEntry?.variant || '')},
      ${esc(f.engine_code || kbaEntry?.engine_code || '')}, ${esc(f.fuel || kbaEntry?.fuel || '')},
      ${powerKw ?? 'NULL'}, ${f.displacement_cm3 ?? kbaEntry?.displacement_cm3 ?? 'NULL'},
      ${esc(f.color || '')}, ${esc(f.license_plate || '')},
      ${dtSql}, ${f.km ? +f.km : 0}, ${esc('Angelegt per Foto-Import (' + (ex.typ || 'foto') + ')')})`);
  const vid = r.insertId;

  // Halter anlegen + verknuepfen (falls Name erkannt)
  let ownerId = null;
  if (halter.name) {
    const or = await db.query(`INSERT INTO owners (name, relation, contact, notes) VALUES (${esc(halter.name)}, 'Halter', ${esc(haler_address(halter))}, ${esc('aus Foto-Import')})`);
    ownerId = or.insertId;
    await db.query(`INSERT INTO vehicle_owners (vehicle_id, owner_id, valid_from) VALUES (${vid}, ${ownerId}, ${esc(firstReg || null)})`);
  }
  return { vid, ownerId };
}

function haler_address(h) {
  return [h.address, h.city].filter(Boolean).join(', ');
}

async function importTuevFindings(db, vid, tuev, km) {
  if (!vid) return;
  const t = tuev || {};
  if (t.km || km) {
    const k = +t.km || +km || 0;
    if (k > 0) {
      await db.query(`INSERT INTO odometer_log (vehicle_id, km, source) VALUES (${vid}, ${k}, 'tuev-protokoll')`);
      await db.query(`UPDATE vehicles SET km_current=${k} WHERE id=${vid} AND km_current<${k}`);
    }
  }
  if (t.result || (t.maengel && t.maengel.length)) {
    await db.query(`INSERT INTO work_log (vehicle_id, km, type, title, description)
      VALUES (${vid}, ${t.km ? +t.km : 'NULL'}, 'diagnose', ${esc('TUV/HU-Protokoll: ' + (t.result || 'dokumentiert'))},
      ${esc('Mängel: ' + (t.maengel || []).join(' | ') + (t.au_benzin?.co_gemessen ? ' | AU CO gemessen ' + t.au_benzin.co_gemessen + ' % vol (Grenzwert ' + t.au_benzin.co_grenzwert + ')' : '') + (t.au_diesel?.truebung ? ' | AU Trübung ' + t.au_diesel.truebung + ' 1/m (Grenzwert ' + t.au_diesel.grenzwert + ')' : ''))})`);
  }
}

function register(router, ctx) {
  const { db } = ctx;

  router.post('/api/vision/import', async (req, res) => {
    const b = await readJson(req, 25 * 1024 * 1024); // grosse Fotos erlauben
    const docType = ['schein', 'brief', 'tuev', 'auto'].includes(b.doc_type) ? b.doc_type : 'auto';
    const { text, json } = await visionExtract(b.image_b64, PROMPTS[docType]);
    if (!json) {
      sendJson(res, 200, { ok: false, rohtext: text.slice(0, 1500), fehler: 'kein JSON erkannt' });
      return;
    }
    const ex = { typ: docType, ...json };
    let created = null;
    // Fahrzeug anlegen, wenn Fahrzeugdaten erkannt und nicht schon vorhanden
    const vin = (ex.fahrzeug?.vin || '').toUpperCase().replace(/[^A-Z0-9]/g, '');
    const plate = String(ex.fahrzeug?.license_plate || '').trim();
    if (vin) {
      const exists = (await db.query(`SELECT id FROM vehicles WHERE vin=${esc(vin)}`)).rows?.[0];
      if (exists) {
        created = { vid: exists.id, ownerId: null, vorhanden: true };
        await importTuevFindings(db, exists.id, ex.tuev, ex.fahrzeug?.km);
      } else if (ex.fahrzeug && (ex.fahrzeug.brand || ex.fahrzeug.hsn)) {
        created = await createVehicleFromData(db, ex);
        await importTuevFindings(db, created.vid, ex.tuev, ex.fahrzeug?.km);
      }
    } else if (plate) {
      // TUV-Protokoll ohne VIN: bestehendes Fahrzeug am Kennzeichen festmachen
      const byPlate = (await db.query(`SELECT id FROM vehicles WHERE license_plate=${esc(plate)}`)).rows?.[0];
      if (byPlate) {
        created = { vid: byPlate.id, ownerId: null, vorhanden: true };
        await importTuevFindings(db, byPlate.id, ex.tuev, ex.fahrzeug?.km);
      }
    }
    if (!created && ex.fahrzeug && (ex.fahrzeug.brand || ex.fahrzeug.hsn || ex.halter?.name)) {
      created = await createVehicleFromData(db, ex);
      await importTuevFindings(db, created.vid, ex.tuev, ex.fahrzeug?.km);
    }
    sendJson(res, 201, { ok: true, extraktion: ex, angelegt: created, rohtext: text.slice(0, 300) });
  });

  // Freier Vision-Aufruf (z. B. Werkstattfotos, Teilefotos)
  router.post('/api/vision/analyze', async (req, res) => {
    const b = await readJson(req, 25 * 1024 * 1024);
    const { text, json } = await visionExtract(b.image_b64, b.prompt || 'Analysiere dieses Bild. Antworte mit JSON unter dem Schluessel "ergebnis".');
    sendJson(res, 200, { ok: true, json, text: text.slice(0, 2000) });
  });
}

module.exports = { register };
