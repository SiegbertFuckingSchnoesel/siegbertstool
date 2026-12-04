// KFZ-Zentrale — OBD-II PID-Tabelle (SAE J1979, Mode 01) mit Formeln
'use strict';

// pid, Bytes, Formel(A), Einheit, Name, min, max (fuer Gauges/Charts)
const PIDS = {
  '04': { name: 'Motorlast', bytes: 1, calc: (A) => A * 100 / 255, unit: '%', min: 0, max: 100 },
  '05': { name: 'Kuehlmittel-Temperatur', bytes: 1, calc: (A) => A - 40, unit: '°C', min: -40, max: 140 },
  '06': { name: 'Kurzzeit-Korrektur B1', bytes: 1, calc: (A) => (A - 128) * 100 / 128, unit: '%', min: -100, max: 99 },
  '07': { name: 'Langzeit-Korrektur B1', bytes: 1, calc: (A) => (A - 128) * 100 / 128, unit: '%', min: -100, max: 99 },
  '0A': { name: 'Kraftstoffdruck', bytes: 1, calc: (A) => A * 3, unit: 'kPa', min: 0, max: 765 },
  '0B': { name: 'Ansaugdruck (MAP)', bytes: 1, calc: (A) => A, unit: 'kPa', min: 0, max: 255 },
  '0C': { name: 'Drehzahl', bytes: 2, calc: (A, B) => ((A * 256) + B) / 4, unit: 'rpm', min: 0, max: 8000 },
  '0D': { name: 'Geschwindigkeit', bytes: 1, calc: (A) => A, unit: 'km/h', min: 0, max: 255 },
  '0E': { name: 'Zuendwinkel', bytes: 1, calc: (A) => A / 2 - 64, unit: '° v. OT', min: -64, max: 63 },
  '0F': { name: 'Ansaugluft-Temperatur', bytes: 1, calc: (A) => A - 40, unit: '°C', min: -40, max: 215 },
  '10': { name: 'Luftmassenmesser (MAF)', bytes: 2, calc: (A, B) => ((A * 256) + B) / 100, unit: 'g/s', min: 0, max: 655 },
  '11': { name: 'Drosselklappenstellung', bytes: 1, calc: (A) => A * 100 / 255, unit: '%', min: 0, max: 100 },
  '14': { name: 'O2-Sensor B1S1 Spannung', bytes: 2, calc: (A) => A / 200, unit: 'V', min: 0, max: 1.275 },
  '15': { name: 'O2-Sensor B1S2 Spannung', bytes: 1, calc: (A) => A / 200, unit: 'V', min: 0, max: 1.275 },
  '1F': { name: 'Laufzeit seit Start', bytes: 2, calc: (A, B) => (A * 256) + B, unit: 's', min: 0, max: 65535 },
  '21': { name: 'Kilometerstand (OBD)', bytes: 4, calc: (A, B, C, D) => ((A * 16777216) + (B * 65536) + (C * 256) + D), unit: 'km', min: 0, max: 4e9 },
  '2F': { name: 'Kraftstoffstand', bytes: 1, calc: (A) => A * 100 / 255, unit: '%', min: 0, max: 100 },
  '31': { name: 'Reisedistanz seit Loeschen', bytes: 2, calc: (A, B) => (A * 256) + B, unit: 'km', min: 0, max: 65535 },
  '33': { name: 'Barometerdruck', bytes: 1, calc: (A) => A, unit: 'kPa', min: 0, max: 255 },
  '42': { name: 'Bordspannung', bytes: 2, calc: (A, B) => ((A * 256) + B) / 1000, unit: 'V', min: 0, max: 65 },
  '43': { name: 'Lambda (Equals 1)', bytes: 2, calc: (A, B) => ((A * 256) + B) / 32768, unit: 'λ', min: 0, max: 2 },
  '44': { name: 'AFR', bytes: 2, calc: (A, B) => ((A * 256) + B) / 32768 * 14.7, unit: ':1', min: 8, max: 25 },
  '45': { name: 'Katalysator-Temp B1S1', bytes: 2, calc: (A, B) => ((A * 256) + B) / 10 - 40, unit: '°C', min: -40, max: 1000 },
  '46': { name: 'Katalysator-Temp B1S2', bytes: 2, calc: (A, B) => ((A * 256) + B) / 10 - 40, unit: '°C', min: -40, max: 1000 },
  '47': { name: 'Katalysator-Temp B2S1', bytes: 2, calc: (A, B) => ((A * 256) + B) / 10 - 40, unit: '°C', min: -40, max: 1000 },
  '49': { name: 'Katalysator-Temp B2S2', bytes: 2, calc: (A, B) => ((A * 256) + B) / 10 - 40, unit: '°C', min: -40, max: 1000 },
  '5A': { name: 'Rel. Gaspedalstellung', bytes: 1, calc: (A) => A * 100 / 255, unit: '%', min: 0, max: 100 },
  '5C': { name: 'Oeltemperatur', bytes: 1, calc: (A) => A - 40, unit: '°C', min: -40, max: 210 },
  '5E': { name: 'Kraftstoffverbrauch', bytes: 2, calc: (A, B) => ((A * 256) + B) / 20, unit: 'l/h', min: 0, max: 3276 },
};

// Standard-Watchliste fuer Live-Monitoring
const DEFAULT_WATCH = ['0C', '0D', '05', '0F', '10', '11', '5C', '2F', '42', '04'];

function decodePid(pid, dataBytes) {
  const def = PIDS[pid];
  if (!def) return { value: null, unit: '', name: 'PID ' + pid };
  const args = dataBytes.slice(0, def.bytes);
  while (args.length < def.bytes) args.push(0);
  try {
    const v = def.calc(...args);
    return { value: Math.round(v * 100) / 100, unit: def.unit, name: def.name, min: def.min, max: def.max };
  } catch { return { value: null, unit: def.unit, name: def.name }; }
}

module.exports = { PIDS, DEFAULT_WATCH, decodePid };
