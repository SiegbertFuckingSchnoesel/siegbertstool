// KFZ-Zentrale — DTC-Verarbeitung: Mode 03/07/0A-Antwort parsen, Formatierung
'use strict';

// ELM327-Antwortzeilen (CAN, 11-Bit, Header an) -> DTC-Liste
// Formate: "48 6B 10 43 01 33 01 71 00 00 00 00" oder ohne Header "43 01 33 01 71"
function parseDtcResponse(lines) {
  const codes = [];
  const bytes = [];
  for (const line of lines) {
    const hex = line.trim().match(/^[0-9A-Fa-f]{2}( [0-9A-Fa-f]{2})*$/);
    if (!hex) continue;
    for (const b of line.trim().split(/\s+/)) bytes.push(parseInt(b, 16));
  }
  // Erste 41 43..-Antwortzeile (Mode 43 = 03+40) oder roh 43
  let i = 0;
  while (i < bytes.length && bytes[i] !== 0x43 && bytes[i] !== 0x47 && bytes[i] !== 0x4a) i++;
  if (i >= bytes.length) return codes;
  const mode = bytes[i]; i++;
  while (i + 1 < bytes.length) {
    // CAN: [Anzahl] am Anfang wird ignoriert — wir scannen Paare
    const a = bytes[i], b = bytes[i + 1];
    i += 2;
    if (a === 0 && b === 0) continue;
    if (a === 0xff && b === 0xff) break;
    let code = '';
    const sys = a >> 6;             // 00=P 01=C 10=B 11=U
    const prefix = ['P', 'C', 'B', 'U'][sys];
    const d1 = ((a >> 4) & 0x3);
    const d2 = (a & 0xf).toString(16).toUpperCase();
    const d3 = (b >> 4).toString(16).toUpperCase();
    const d4 = (b & 0xf).toString(16).toUpperCase();
    code = `${prefix}${d1}${d2}${d3}${d4}`;
    if (/^[PCBU][0-3][0-9A-F]{3}$/.test(code)) codes.push(code);
  }
  return [...new Set(codes)];
}

function dtcStatus(mode) {
  if (mode === 0x43) return 'aktiv';
  if (mode === 0x47) return 'vorlaeufig';
  if (mode === 0x4a) return 'permanent';
  return 'unbekannt';
}

// ELM327-Multiframe (ISO-TP) fuer VIN (Mode 09 02) dekodieren
function parseVinResponse(lines) {
  let hex = '';
  for (const line of lines) {
    const t = line.trim();
    if (!/^[0-9A-Fa-f]{2}( [0-9A-Fa-f]{2})*$/.test(t)) continue;
    hex += t.replace(/\s+/g, '');
  }
  const bytes = hex.match(/.{2}/g) || [];
  // Header entfernen (z. B. 48 6B 10 49 02 01 00 00 00 / Folgeframes 48 6B 21 ..)
  const parts = [];
  let cur = [];
  for (let i = 0; i < bytes.length; i++) {
    const b = parseInt(bytes[i], 16);
    cur.push(b);
    // PCI: 0x10 = FirstFrame (naechste 2 Byte Laenge), 0x21.. = Consecutive
  }
  // pragmatisch: alle ASCII-Zeichen ab dem ersten '49 02' bzw. nach 0x21-Sequenz
  const joined = cur;
  let start = -1;
  for (let i = 0; i < joined.length - 1; i++) {
    if (joined[i] === 0x49 && joined[i + 1] === 0x02) { start = i + 3; break; }
  }
  if (start === -1) {
    // ohne Header: 49 02 direkt am Anfang
    for (let i = 0; i < joined.length - 1; i++) {
      if (joined[i] === 0x49 && joined[i + 1] === 0x02) { start = i + 3; break; }
    }
  }
  if (start === -1) return null;
  let vin = '';
  for (let i = start; i < joined.length && vin.length < 17; i++) {
    const c = joined[i];
    // PCI-Bytes der Folgeframes (0x21, 0x22 ...) ueberspringen: nach 0x00-Align
    if (c >= 0x20 && c <= 0x2f && joined[i - 1] === 0x00) continue;
    if (c >= 0x30 && c <= 0x3f && joined[i - 1] === 0x20) continue;
    if (c === 0x21 && joined[i + 1] === 0x21) continue;
    if (c >= 0x20 && c <= 0x5a) vin += String.fromCharCode(c);
  }
  vin = vin.replace(/[^A-HJ-NPR-Z0-9]/g, '');
  return vin.length === 17 ? vin : (vin.length >= 11 ? vin : null);
}

module.exports = { parseDtcResponse, parseVinResponse, dtcStatus };
