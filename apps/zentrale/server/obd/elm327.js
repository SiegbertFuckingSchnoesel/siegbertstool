// KFZ-Zentrale — ELM327-Sitzung: AT-Init, Protokoll-Erkennung, OBD-Requests
// Transport-agnostisch (tcp/serial/demo liefern sendLine/close)
'use strict';
const { parseDtcResponse, parseVinResponse, dtcStatus } = require('./dtc');
const { PIDS, decodePid } = require('./pids');

const INIT_CMDS = [
  'ATZ',    // Reset
  'ATE0',   // Echo aus
  'ATL0',   // Linefeeds aus
  'ATS0',   // Spaces aus (wir behalten sie zur Sicherheit: siehe unten)
  'ATAT1',  // adaptives Timeout
  'ATST64', // 4 s Timeout
  'ATSP0',  // Protokoll auto
];

class ElmSession {
  constructor(transport, log) {
    this.t = transport;
    this.log = log || (() => {});
    this.protocol = null;
    this.ready = false;
    this.busy = false;
  }

  async cmd(line, timeoutMs = 8000) {
    const raw = await this.t.exchange(line, timeoutMs);
    return raw
      .split('\r')
      .map((l) => l.replace(/^>/g, '').trim())
      .filter((l) => l.length && l !== line && !/^SEARCHING/i.test(l));
  }

  async init() {
    this.protocol = null;
    await this.cmd('ATZ', 4000);
    await this.t.drain(1200); // Reset-Spam abwarten
    for (const c of ['ATE0', 'ATL1', 'ATS1', 'ATAT1', 'ATST64', 'ATSP0']) {
      const r = await this.cmd(c, 4000);
      this.log('elm', c, r.join(' | '));
    }
    // Protokoll-Erkennung mit Test-Anfrage
    const probe = await this.cmd('0100', 12000);
    const protoLine = (await this.cmd('ATDPN', 3000))[0] || '?';
    this.protocol = String(protoLine).trim();
    this.ready = probe.length > 0 || !/NIET|NO DATA/.test(probe.join(''));
    return { ok: this.ready, protocol: this.protocol, probe: probe.slice(0, 3) };
  }

  async request(hexMode, hexPid, timeoutMs = 6000) {
    const cmdStr = hexPid ? `${hexMode}${hexPid}` : `${hexMode}`;
    const lines = await this.cmd(cmdStr, timeoutMs);
    // Bytes extrahieren
    const bytes = [];
    for (const l of lines) {
      if (!/^[0-9A-Fa-f]/.test(l)) continue;
      const b = l.split(/\s+/).filter((x) => /^[0-9A-Fa-f]{2}$/.test(x));
      bytes.push(...b.map((x) => parseInt(x, 16)));
    }
    // Modus+40 suchen
    const want = parseInt(hexMode, 16) + 0x40;
    let i = bytes.indexOf(want);
    if (i === -1) return null;
    const pidByte = hexPid ? bytes[i + 1] : undefined;
    const data = bytes.slice(i + (hexPid ? 2 : 1));
    return { lines, bytes, data, pid: pidByte };
  }

  async readPid(pid) {
    const def = PIDS[pid];
    if (!def) throw new Error('unbekannte PID ' + pid);
    const r = await this.request('01', pid);
    if (!r || !r.data.length) return { pid, ...decodePid(pid, []), value: null, raw: r ? r.lines : [] };
    return { pid, ...decodePid(pid, r.data), ts: Date.now() };
  }

  async readDtc() {
    const out = [];
    for (const [mode, label] of [['03', 'aktiv'], ['07', 'vorlaeufig'], ['0A', 'permanent']]) {
      const r = await this.request(mode, null, 9000);
      const codes = r ? parseDtcResponse(r.lines) : [];
      for (const c of codes) out.push({ code: c, status: label });
      this.log('dtc', mode, codes.join(','));
    }
    return out;
  }

  async clearDtc() {
    const r = await this.cmd('04', 9000);
    return { ok: r.length > 0 && !/NOT READY|ERROR/i.test(r.join(' ')), resp: r };
  }

  async readVin() {
    const r = await this.request('09', '02', 12000);
    return r ? parseVinResponse(r.lines) : null;
  }

  async ecuScan() {
    // UDS-Steuergeraet-Suche 0x7E0..0x7E7 via offenes CAN (konservativ)
    const found = [];
    for (let n = 0; n < 8; n++) {
      const tx = (0x7e0 + n).toString(16).toUpperCase();
      const rx = (0x7e8 + n).toString(16).toUpperCase();
      await this.cmd('ATSH' + tx, 2000).catch(() => {});
      const r = await this.cmd('0902', 4000).catch(() => []);
      const vin = parseVinResponse(r);
      found.push({ ecu: 'DME-' + n, tx, rx, answered: r.length > 0, vin });
    }
    await this.cmd('ATSH7DF', 2000).catch(() => {});
    return found.filter((f) => f.answered);
  }

  close() { try { this.t.close(); } catch (_) {} this.ready = false; }
}

module.exports = { ElmSession };
