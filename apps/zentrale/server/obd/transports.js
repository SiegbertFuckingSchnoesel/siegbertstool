// KFZ-Zentrale — OBD-Transports: TCP (AUTOGEN WiFi), Serial (BT/USB), Demo-Simulator
'use strict';
const net = require('node:net');
const fs = require('node:fs');
const { spawn } = require('node:child_process');

// ---------- TCP (AUTOGEN WiFi: 192.168.0.10:35000) ----------
function tcpTransport(host, port, log) {
  return new Promise((resolve, reject) => {
    const sock = net.connect({ host, port });
    let buf = '';
    let waiter = null;
    sock.setNoDelay(true);
    sock.once('error', (e) => { waiter && waiter([], e); reject(e); });
    sock.once('connect', () => {
      log && log('tcp', 'verbunden', `${host}:${port}`);
      resolve(makeTransport({
        exchange: (line, timeoutMs) => new Promise((res, rej) => {
          buf = '';
          const t = setTimeout(() => { waiter = null; res(buf); }, timeoutMs);
          waiter = (data, err) => {
            clearTimeout(t);
            err ? rej(err) : res(buf);
          };
          sock.write(line + '\r');
        }),
        drain: (ms) => new Promise((r) => { buf = ''; setTimeout(() => { r(buf); }, ms); }),
        close: () => sock.destroy(),
        onData: (cb) => { sock.on('data', (c) => { buf += c.toString('latin1'); if (buf.includes('>')) waiter && waiter(); }); cb && cb(); },
      }, () => {
        sock.on('data', (c) => { buf += c.toString('latin1'); if (buf.includes('>')) waiter && waiter(); });
      }));
    });
  });
}

// ---------- Serial (Bluetooth RFCOMM / USB) ----------
function serialTransport(dev, baud, log) {
  return new Promise((resolve, reject) => {
    try { spawn('stty', ['-F', dev, String(baud), 'raw', '-echo']).sync; } catch (_) {}
    let fd;
    try { fd = fs.openSync(dev, 'r+'); } catch (e) { return reject(e); }
    let buf = '';
    const stream = fs.createReadStream(null, { fd: fs.openSync(dev, 'r') });
    const wstream = fs.createWriteStream(null, { fd });
    stream.on('data', (c) => { buf += c.toString('latin1'); });
    log && log('serial', 'offen', dev, baud);
    resolve(makeTransport({
      exchange: (line, timeoutMs) => new Promise((res) => {
        buf = '';
        const t = setTimeout(() => res(buf), timeoutMs);
        wstream.write(line + '\r');
        const iv = setInterval(() => { if (buf.includes('>')) { clearInterval(iv); clearTimeout(t); res(buf); } }, 40);
      }),
      drain: (ms) => new Promise((r) => { buf = ''; setTimeout(() => r(buf), ms); }),
      close: () => { try { stream.close(); wstream.close(); fd = null; } catch (_) {} },
    }));
  });
}

// ---------- Demo-Simulator (virtuelles Fahrzeug: BMW E91 325i N52) ----------
function demoTransport(log) {
  const st = {
    rpm: 800, speed: 0, coolant: 22, iat: 20, maf: 3.2, throttle: 12,
    oel: 20, fuel: 62, volt: 12.4, load: 18, cat1: 60, lambd: 1.0,
    t: Date.now(), vin: 'WBAVD?51000' + 'DEMO001'.slice(0, 6), // syntaktisch plausibel, als Demo markiert
    dtcs: [{ code: 'P0171', status: 'aktiv' }, { code: 'P0420', status: 'aktiv' }, { code: '2A82', status: 'aktiv' }],
  };
  const started = Date.now();
  function tick() {
    const dt = (Date.now() - st.t) / 1000; st.t = Date.now();
    const warm = Math.min(1, (Date.now() - started) / 180000); // 3 min Warmlauf
    st.coolant = Math.round(22 + warm * 68 + Math.sin(Date.now() / 30000) * 2);
    st.oel = Math.round(st.coolant + 8 + warm * 5);
    st.iat = Math.round(20 + warm * 6);
    const drive = Math.sin(Date.now() / 7000) > 0.2;
    st.speed = Math.max(0, Math.round(drive ? 70 + Math.sin(Date.now() / 4000) * 45 : 0));
    st.rpm = Math.round(drive ? 1600 + st.speed * 12 + Math.sin(Date.now() / 900) * 200 : 800 + Math.sin(Date.now() / 1500) * 30);
    st.maf = Math.round((st.rpm / 800 * (drive ? 6 : 1.1) + st.speed / 90) * 100) / 100;
    st.throttle = Math.round(drive ? 18 + st.speed / 3 : 12);
    st.load = Math.round(drive ? 25 + st.speed / 2 : 18);
    st.volt = Math.round((12.4 + (st.coolant > 60 ? 0.9 : 0.3) + Math.sin(Date.now() / 9000) * 0.1) * 100) / 100;
    st.lambd = Math.round((1 + (drive ? 0.03 : -0.01) + Math.sin(Date.now() / 2000) * 0.01) * 1000) / 1000;
    st.cat1 = Math.round(st.coolant + (drive ? 40 : 5));
  }
  log && log('demo', 'Simulator gestartet (E91 325i N52)');
  const enc = (n, b) => Math.round(n).toString(16).padStart(b * 2, '0').toUpperCase().match(/.{2}/g).join(' ');
  return Promise.resolve(makeTransport({
    exchange: (line, timeoutMs) => new Promise((res) => {
      tick();
      const c = line.trim().toUpperCase();
      let out = '';
      if (c === 'ATZ') out = 'ELM327 v1.5 (KFZ-DEMO)';
      else if (c.startsWith('AT')) out = 'OK';
      else if (c === '0100') out = '41 00 BE 3F B8 13';
      else if (c === '010C') out = '41 0C ' + enc(st.rpm * 4, 2);
      else if (c === '010D') out = '41 0D ' + enc(st.speed, 1);
      else if (c === '0105') out = '41 05 ' + enc(st.coolant + 40, 1);
      else if (c === '010F') out = '41 0F ' + enc(st.iat + 40, 1);
      else if (c === '0110') out = '41 10 ' + enc(st.maf * 100, 2);
      else if (c === '0111') out = '41 11 ' + enc(st.throttle * 255 / 100, 1);
      else if (c === '015C') out = '41 5C ' + enc(st.oel + 40, 1);
      else if (c === '012F') out = '41 2F ' + enc(st.fuel * 255 / 100, 1);
      else if (c === '0142') out = '41 42 ' + enc(st.volt * 1000, 2);
      else if (c === '0104') out = '41 04 ' + enc(st.load * 255 / 100, 1);
      else if (c === '0143') out = '41 43 ' + enc(st.lambd * 32768, 2);
      else if (c === '0145') out = '41 45 ' + enc((st.cat1 + 40) * 10, 2);
      else if (c === '0303' || c === '03') out = '43 01 33' ; // P0171
      else if (c === '03') out = '43 01 33 01 71 00 00';
      else if (c === '07') out = '47 02 04 20 00 00';
      else if (c === '0A') out = '4A 01 33 00 00 00';
      else if (c === '04') { st.dtcs = []; out = '44'; }
      else if (c === '0902' || c === '0902 02' || c === '0902') {
        out = '49 02 01 00 00 00\r' + [st.vin].join('').split('').map((ch) => ch.charCodeAt(0).toString(16).padStart(2, '0').toUpperCase()).join(' ');
      }
      setTimeout(() => res(out || 'NO DATA'), Math.min(300, timeoutMs / 8));
    }),
    drain: (ms) => new Promise((r) => setTimeout(r, Math.min(ms, 200))),
    close: () => {},
  }));
}

// ---------- Transport-Huelle ----------
function makeTransport(impl, extraInit) {
  const t = {
    exchange: impl.exchange,
    drain: impl.drain,
    close: impl.close,
    kind: 'base',
  };
  extraInit && extraInit();
  return t;
}

async function connect(kind, opts, log) {
  if (kind === 'tcp') return tcpTransport(opts.host, opts.port, log);
  if (kind === 'serial') return serialTransport(opts.dev, opts.baud, log);
  if (kind === 'demo') return demoTransport(log);
  throw new Error('unbekannter Transport ' + kind);
}

module.exports = { connect };
