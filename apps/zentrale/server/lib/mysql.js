// KFZ-Zentrale — MySQL/MariaDB-Protokoll-Client (Minimal, Null-Dependencies)
// Muster wie bgbrthr "mysql-mini": Handshake 4.1, mysql_native_password,
// COM_QUERY, Text-Resultsets. Fuer kfz_app-CRUD-Verbindung (keine DDL noetig).
// v1.1: asynchrones Paketlesen (Race-Fix) + korrekte HandshakeResponse41-Laenge.
'use strict';
const net = require('node:net');
const tls = require('node:tls');
const crypto = require('node:crypto');

const CAP_FLAGS =
  0x00000001 | // CLIENT_LONG_PASSWORD
  0x00000008 | // CLIENT_CONNECT_WITH_DB
  0x00000200 | // CLIENT_PROTOCOL_41
  0x00000800 | // CLIENT_SSL (TLS: Server verlangt require_secure_transport)
  0x00008000 | // CLIENT_SECURE_CONNECTION
  0x00080000 | // CLIENT_PLUGIN_AUTH
  0x00010000 | // CLIENT_MULTI_RESULTS
  0x00000004;  // CLIENT_LONG_FLAG

class MyError extends Error {
  constructor(msg, code) { super(msg); this.name = 'MyError'; this.code = code || 'KFZ_DB'; }
}

function readLenc(buf, off) {
  const f = buf[off++];
  if (f < 251) return [f, off];
  if (f === 0xfc) return [buf.readUInt16LE(off), off + 2];
  if (f === 0xfd) return [buf.readUIntLE(off, 3), off + 3];
  if (f === 0xfe) return [Number(buf.readBigUInt64LE(off)), off + 8];
  throw new MyError('ungueltiger lenenc ' + f);
}

function nativePasswordToken(password, salt) {
  const s1 = crypto.createHash('sha1').update(password, 'utf8').digest();
  const s2 = crypto.createHash('sha1').update(s1).digest();
  const h = crypto.createHash('sha1').update(salt).update(s2).digest();
  return Buffer.from(s1.map((b, i) => b ^ h[i]));
}

class PacketReader {
  constructor() { this.buf = Buffer.alloc(0); }
  push(chunk) { this.buf = this.buf.length ? Buffer.concat([this.buf, chunk]) : chunk; }
  next() { // naechstes Komplettpaket (inkl. 16MB-Fortsetzung)
    if (this.buf.length < 4) return null;
    let len = this.buf.readUIntLE(0, 3);
    if (this.buf.length < 4 + len) return null;
    let payload = this.buf.subarray(4, 4 + len);
    let consumed = 4 + len;
    while (len === 0xffffff) { // Fortsetzungspakete
      if (this.buf.length < consumed + 4) {
        // unvollstaendige Fortsetzung: zurueckrollen und warten
        return null;
      }
      const l2 = this.buf.readUIntLE(consumed, 3);
      if (this.buf.length < consumed + 4 + l2) return null;
      payload = Buffer.concat([payload, this.buf.subarray(consumed + 4, consumed + 4 + l2)]);
      consumed += 4 + l2;
      len = l2;
    }
    this.buf = this.buf.subarray(consumed);
    return payload;
  }
}

class Conn {
  constructor(cfg) {
    this.cfg = cfg;
    this.sock = null;
    this.reader = new PacketReader();
    this.queue = [];      // {onPacket(p)->true=fertig, reject}
    this.alive = false;
    this.closed = false;
    this.onClose = null;
  }

  connect() {
    return new Promise((resolve, reject) => {
      let settled = false;
      const sock = net.connect({ host: this.cfg.host, port: this.cfg.port });
      this.sock = sock;
      sock.setNoDelay(true);
      const fail = (err) => {
        this.alive = false;
        if (!settled) { settled = true; reject(err); }
        this._failAll(err);
        try { sock.destroy(); } catch (_) {}
      };
      sock.once('error', fail);
      sock.once('close', () => { this.alive = false; this._failAll(new MyError('DB-Verbindung geschlossen', 'KFZ_DB_CLOSED')); if (this.onClose) { try { this.onClose(this); } catch (_) {} } });
      sock.once('connect', async () => {
        this.alive = true;
        try {
          await this._handshake();
          if (!settled) { settled = true; resolve(this); }
        } catch (e) { fail(e); }
      });
      sock.on('data', (c) => { this.reader.push(c); this._drain(); });
      sock.setTimeout(30_000, () => fail(new MyError('DB-Socket-Timeout', 'KFZ_DB_TIMEOUT')));
    });
  }

  // naechstes Paket asynchron erwarten (Reihenfolge = FIFO ueber this.queue)
  _nextPacket(timeoutMs = 20_000) {
    return new Promise((resolve, reject) => {
      const t = setTimeout(() => {
        const i = this.queue.indexOf(waiter);
        if (i >= 0) this.queue.splice(i, 1);
        reject(new MyError('DB-Paket-Timeout', 'KFZ_DB_TIMEOUT'));
      }, timeoutMs);
      // gepufferte Pakete (ohne Auftrag angekommen) zuerst liefern
      if (this.holdPend && this.holdPend.length) {
        const p = this.holdPend.shift();
        clearTimeout(t);
        resolve(p);
        return;
      }
      const waiter = {
        onPacket: (p) => { clearTimeout(t); resolve(p); return true; },
        reject: (e) => { clearTimeout(t); reject(e); },
      };
      this.queue.push(waiter);
      this._drain(); // falls schon gepuffert
    });
  }

  _drain() {
    for (;;) {
      let p;
      try { p = this.reader.next(); } catch (e) { this._failAll(e); return; }
      if (!p) return;
      if (process.env.KFZ_DB_DEBUG) {
        console.error(`[mysql-debug] RX len=${p.length} hex=${p.subarray(0, 80).toString('hex')}`);
      }
      const w = this.queue[0];
      if (!w) {
        // Paket ohne laufenden Auftrag: gepuffert halten, nichts verwerfen
        this.holdPend = this.holdPend || [];
        this.holdPend.push(p);
        return;
      }
      let done = false;
      try { done = w.onPacket(p) === true; } catch (e) { this.queue.shift(); w.reject(e); continue; }
      if (done) this.queue.shift();
    }
  }

  _failAll(err) {
    while (this.queue.length) this.queue.shift().reject(err);
  }

  async _handshake() {
    const p = await this._nextPacket();
    if (p[0] === 0xff) throw this._errPacket(p);
    if (p[0] !== 10) throw new MyError('Unerwartetes Handshake-Paket ' + p[0]);
    let off = 1;
    let z = p.indexOf(0, off); const version = p.toString('utf8', off, z); off = z + 1;
    off += 4; // thread id
    const salt1 = p.subarray(off, off + 8); off += 8;
    off += 1; // filler
    const serverCaps = p.readUInt16LE(off); off += 2; // capability flags lower
    off += 1; // charset
    off += 2; // status
    const capsHi = p.readUInt16LE(off); off += 2;
    const authLen = p[off]; off += 1;
    off += 10; // reserved
    const salt2len = authLen > 0 ? Math.max(13, authLen - 8) : 13;
    const salt2 = p.subarray(off, off + salt2len);
    off += salt2len;
    if (authLen > 0) off = Math.min(p.length, off);
    let plugin = 'mysql_native_password';
    z = p.indexOf(0, off);
    if (z > off) plugin = p.toString('utf8', off, z);
    else if (z === -1 && off < p.length) plugin = p.toString('utf8', off).trim() || plugin;
    const salt = Buffer.concat([salt1, salt2.subarray(0, 12)]);
    const serverSsl = (serverCaps & 0x0800) !== 0;

    // --- TLS-Upgrade, wenn der Server SSL anbietet (require_secure_transport) ---
    if (serverSsl) {
      const sslRequest = Buffer.alloc(32);
      let so = 0;
      const withDb = this.cfg.database ? 0x8 : 0;
      sslRequest.writeUInt32LE(CAP_FLAGS | withDb, so); so += 4;
      sslRequest.writeUInt32LE(0xffffff, so); so += 4; // max packet: Protokoll-Maximum 16MB-1
      sslRequest[so++] = 45; // utf8mb4_general_ci
      sslRequest.fill(0, so, so + 23);
      this._writePacket(sslRequest, 1);
      // Rohsocket an TLS uebergeben: alte Listener abklemmen, Reader neu
      this.sock.removeAllListeners('data');
      this.alive = false; // bis TLS steht
      const raw = this.sock;
      const tlsSock = await new Promise((res, rej) => {
        const t = tls.connect({ socket: raw, rejectUnauthorized: false, servername: this.cfg.host }, () => res(t));
        t.once('error', rej);
      });
      this.sock = tlsSock;
      this.reader = new PacketReader();
      tlsSock.on('data', (c) => { this.reader.push(c); this._drain(); });
      tlsSock.on('error', (e) => { this._failAll(e); try { tlsSock.destroy(); } catch (_) {} });
      this.alive = true;
    }

    // HandshakeResponse41 (korrekt: 32-Byte-Kopf, KEINE zusaetzlichen Nullen)
    // Sequenz: ohne TLS seq=1; mit TLS (SSLRequest war seq=1) -> seq=2
    const u = Buffer.from(this.cfg.user, 'utf8');
    const db = this.cfg.database ? Buffer.from(this.cfg.database, 'utf8') : null;
    const token = nativePasswordToken(this.cfg.password || '', salt);
    const head = Buffer.alloc(32);
    let o = 0;
    head.writeUInt32LE(CAP_FLAGS | (db ? 0x8 : 0), o); o += 4;
    head.writeUInt32LE(0xffffff, o); o += 4; // max packet: Protokoll-Maximum 16MB-1
    head[o++] = 45; // utf8mb4_general_ci
    head.fill(0, o, o + 23);
    const parts = [head, u, Buffer.from([0]), Buffer.from([token.length]), token];
    if (db) parts.push(db, Buffer.from([0]));
    parts.push(Buffer.from(plugin, 'utf8'), Buffer.from([0]));
    this._writePacket(Buffer.concat(parts), serverSsl ? 2 : 1);

    // Auth-Switch + OK/ERR abwarten
    for (let guard = 0; guard < 3; guard++) {
      const r = await this._nextPacket();
      if (r[0] === 0x00) return; // OK
      if (r[0] === 0xff) throw this._errPacket(r);
      if (r[0] === 0xfe) { // Auth Switch Request
        let zz = r.indexOf(0, 1);
        const plug = zz === -1 ? '' : r.toString('utf8', 1, zz);
        const tok2 = nativePasswordToken(this.cfg.password || '', salt);
        this._writePacket(Buffer.concat([Buffer.from([tok2.length]), tok2]), 2);
        continue;
      }
      throw new MyError('Unerwartete Auth-Antwort 0x' + r[0].toString(16));
    }
    throw new MyError('Auth-Schleife zu oft');
  }

  _errPacket(p) {
    const code = p.readUInt16LE(1);
    const msg = p.toString('utf8', p[2] === 0x23 ? 9 : 3);
    return new MyError('MySQL ' + code + ': ' + msg, 'KFZ_DB_' + code);
  }

  _writePacket(payload, seq) {
    if (process.env.KFZ_DB_DEBUG) {
      let safe = Buffer.from(payload);
      // Token-Region (nach 32+user+\0+1) maskieren
      const uEnd = safe.indexOf(0, 32);
      if (uEnd > 0 && uEnd + 2 < safe.length) {
        const masked = Buffer.from(safe);
        for (let j = uEnd + 2; j < Math.min(uEnd + 22, masked.length); j++) masked[j] = 0x2a;
        safe = masked;
      }
      console.error(`[mysql-debug] TX seq=${seq} len=${payload.length} hex=${safe.subarray(0, 120).toString('hex')}`);
    }
    const chunks = [];
    let rest = payload.length;
    let s = seq;
    do {
      const take = Math.min(rest, 0xffffff);
      const head = Buffer.alloc(4);
      head.writeUIntLE(take, 0, 3); head[3] = s++;
      chunks.push(head, payload.subarray(payload.length - rest, payload.length - rest + take));
      rest -= take;
    } while (rest > 0);
    this.sock.write(Buffer.concat(chunks));
  }

  async query(sql) {
    if (!this.alive) throw new MyError('DB nicht verbunden', 'KFZ_DB_CLOSED');
    // Reihenfolge wahren: alles sequenziell ueber die Queue
    this._writePacket(Buffer.concat([Buffer.from([0x03]), Buffer.from(sql, 'utf8')]), 0);
    const result = { ok: false, cols: [], rows: [], affectedRows: 0, insertId: 0, fields: [] };

    let p = await this._nextPacket(60_000);
    if (p[0] === 0xff) throw this._errPacket(p);
    if (p[0] === 0x00) { // OK-Paket
      let o = 1;
      const [aff, o2] = readLenc(p, o);
      const [ins, o3] = readLenc(p, o2);
      result.ok = true; result.affectedRows = aff; result.insertId = ins;
      return result;
    }
    // Spaltenanzahl (lenenc)
    const [ncols] = readLenc(p, 0);
    // Spaltendefinitionen bis EOF
    for (;;) {
      const cp = await this._nextPacket();
      if (cp[0] === 0xfe && cp.length < 9) break; // EOF nach Spalten
      if (cp[0] === 0xff) throw this._errPacket(cp);
      // Name = 5. lenenc-String (catalog, schema, table, org_table, name)
      let o2 = 0, start = 0, len = 0;
      for (let j = 0; j < 5; j++) {
        const [ln, no] = readLenc(cp, o2);
        if (j === 4) { len = ln; start = no; }
        o2 = no + ln;
      }
      result.cols.push(cp.toString('utf8', start, start + len));
    }
    // Zeilen bis EOF
    for (;;) {
      const rp = await this._nextPacket();
      if (rp[0] === 0xfe && rp.length < 9) break; // EOF -> fertig
      if (rp[0] === 0xff) throw this._errPacket(rp);
      const row = {};
      let o = 0;
      for (let i = 0; i < result.cols.length; i++) {
        if (rp[o] === 0xfb) { row[result.cols[i]] = null; o += 1; continue; }
        const [ln, strStart] = readLenc(rp, o);
        row[result.cols[i]] = rp.toString('utf8', strStart, strStart + ln);
        o = strStart + ln;
      }
      result.rows.push(row);
    }
    result.ok = true;
    result.fields = result.cols;
    return result;
  }

  async ping() {
    if (!this.alive) throw new MyError('DB nicht verbunden');
    this._writePacket(Buffer.from([0x0e]), 0);
    const p = await this._nextPacket();
    if (p[0] === 0xff) throw this._errPacket(p);
    return true;
  }

  end() {
    this.closed = true;
    try { this._writePacket(Buffer.from([0x01]), 0); } catch (_) {}
    try { this.sock.destroy(); } catch (_) {}
    this.alive = false;
  }
}

// ---- Pool: Wiederverwendung + Neuaufbau ----
class Pool {
  constructor(cfg, size = 4) {
    this.cfg = cfg; this.size = size;
    this.free = []; this.all = []; this.waiters = [];
    this.closing = false;
  }
  async _new() {
    const c = new Conn(this.cfg);
    c.onClose = () => {
      const i = this.all.indexOf(c); if (i >= 0) this.all.splice(i, 1);
      const f = this.free.indexOf(c); if (f >= 0) this.free.splice(f, 1);
    };
    await c.connect();
    this.all.push(c);
    return c;
  }
  async acquire() {
    if (this.closing) throw new MyError('Pool geschlossen');
    while (this.free.length) {
      const c = this.free.pop();
      if (c.alive) return c;
    }
    if (this.all.length < this.size) {
      try { return await this._new(); }
      catch (e) { if (this.free.length) return this.free.pop(); throw e; }
    }
    return new Promise((res) => this.waiters.push(res));
  }
  release(c) {
    if (!c.alive) { try { c.end(); } catch (_) {} return; }
    const w = this.waiters.shift();
    if (w) { w(c); return; }
    this.free.push(c);
  }
  async query(sql) {
    const c = await this.acquire();
    try { return await c.query(sql); }
    finally {
      if (!c.alive) { try { c.end(); } catch (_) {} } else this.release(c);
    }
  }
  async close() {
    this.closing = true;
    for (const c of this.all) { try { c.end(); } catch (_) {} }
    this.all = []; this.free = [];
  }
}

function esc(v) {
  if (v === null || v === undefined) return 'NULL';
  if (typeof v === 'number') return Number.isFinite(v) ? String(v) : 'NULL';
  if (typeof v === 'boolean') return v ? '1' : '0';
  if (v instanceof Date) return `'${v.toISOString().slice(0, 19).replace('T', ' ')}'`;
  if (typeof v === 'object') return `'${JSON.stringify(v).replace(/\\/g, '\\\\').replace(/'/g, "\\'")}'`;
  return "'" + String(v).replace(/\\/g, '\\\\').replace(/'/g, "\\'").replace(/\0/g, '\\0').replace(/\n/g, '\\n').replace(/\r/g, '\\r').replace(/\x1a/g, '\\Z') + "'";
}
function escLike(v) { return esc(String(v)).replace(/%/g, '\\%').replace(/_/g, '\\_'); }

module.exports = { Pool, esc, escLike, MyError };
