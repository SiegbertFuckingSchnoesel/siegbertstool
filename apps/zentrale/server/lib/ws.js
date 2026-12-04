// KFZ-Zentrale — WebSocket-Server (RFC 6455, Null-Dependencies)
// Fuer Live-Monitoring-Streams (OBD-PIDs), Kennfeld-Live-Bewertung und Status-Push.
'use strict';
const crypto = require('node:crypto');

const GUID = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11';

class WSConn {
  constructor(sock, srv) {
    this.sock = sock;
    this.srv = srv;
    this.buf = Buffer.alloc(0);
    this.fragments = null; // {opcode, parts: []}
    this.closed = false;
    this.isAlive = true;
    this.meta = {};
    sock.on('data', (c) => this._onData(c));
    sock.on('error', () => this._teardown());
    sock.on('close', () => this._teardown());
    sock.on('pong', () => { this.isAlive = true; });
  }
  _teardown() {
    if (this.closed) return;
    this.closed = true;
    try { this.sock.destroy(); } catch (_) {}
    this.srv._drop(this);
  }
  _onData(chunk) {
    this.buf = Buffer.concat([this.buf, chunk]);
    for (;;) {
      const frame = this._parseFrame();
      if (!frame) return;
      this._handleFrame(frame);
      if (this.closed) return;
    }
  }
  _parseFrame() {
    const b = this.buf;
    if (b.length < 2) return null;
    const fin = (b[0] & 0x80) !== 0;
    const opcode = b[0] & 0x0f;
    const masked = (b[1] & 0x80) !== 0;
    let len = b[1] & 0x7f;
    let off = 2;
    if (len === 126) { if (b.length < 4) return null; len = b.readUInt16BE(2); off = 4; }
    else if (len === 127) { if (b.length < 10) return null; len = Number(b.readBigUInt64BE(2)); off = 10; }
    let mask = null;
    if (masked) { if (b.length < off + 4) return null; mask = b.subarray(off, off + 4); off += 4; }
    if (b.length < off + len) return null;
    let payload = b.subarray(off, off + len);
    if (mask) payload = Buffer.from(payload.map((v, i) => v ^ mask[i % 4]));
    this.buf = b.subarray(off + len);
    return { fin, opcode, payload };
  }
  _handleFrame(f) {
    switch (f.opcode) {
      case 0x0: // continuation
        if (this.fragments) { this.fragments.parts.push(f.payload); if (f.fin) this._emit(this.fragments.opcode, Buffer.concat(this.fragments.parts)); }
        break;
      case 0x1: case 0x2: // text/binary
        if (!f.fin) this.fragments = { opcode: f.opcode, parts: [f.payload] };
        else this._emit(f.opcode, f.payload);
        break;
      case 0x8: // close
        this._sendFrame(0x8, f.payload.subarray(0, 2));
        this._teardown();
        break;
      case 0x9: this._sendFrame(0xA, f.payload); break; // ping -> pong
      case 0xA: this.isAlive = true; break; // pong
      default: this._teardown();
    }
  }
  _emit(opcode, payload) {
    if (opcode === 0x1) {
      let msg = null;
      try { msg = JSON.parse(payload.toString('utf8')); } catch (_) { return; }
      this.srv._dispatch(this, msg);
    }
  }
  _sendFrame(opcode, payload) {
    if (this.closed) return;
    const len = payload.length;
    let head;
    if (len < 126) { head = Buffer.from([0x80 | opcode, len]); }
    else if (len < 65536) { head = Buffer.alloc(4); head[0] = 0x80 | opcode; head[1] = 126; head.writeUInt16BE(len, 2); }
    else { head = Buffer.alloc(10); head[0] = 0x80 | opcode; head[1] = 127; head.writeBigUInt64BE(BigInt(len), 2); }
    this.sock.write(Buffer.concat([head, payload]));
  }
  send(obj) { this._sendFrame(0x1, Buffer.from(JSON.stringify(obj), 'utf8')); }
  ping() { this._sendFrame(0x9, Buffer.alloc(0)); }
  close(code = 1000) {
    const b = Buffer.alloc(2); b.writeUInt16BE(code, 0);
    this._sendFrame(0x8, b);
    this._teardown();
  }
}

class WSServer {
  constructor() {
    this.conns = new Set();
    this.handlers = {};   // action -> fn(conn, msg)
    this.anyHandler = null;
    this.heartbeat = setInterval(() => {
      for (const c of this.conns) {
        if (!c.isAlive) { c.close(); continue; }
        c.isAlive = false; c.ping();
      }
    }, 30000);
    this.heartbeat.unref();
  }
  on(action, fn) { this.handlers[action] = fn; }
  onAny(fn) { this.anyHandler = fn; }
  broadcast(obj, filter) {
    const s = JSON.stringify(obj);
    for (const c of this.conns) { if (!filter || filter(c)) { try { c.send(typeof obj === 'string' ? JSON.parse(s) : obj); } catch (_) {} } }
  }
  _dispatch(conn, msg) {
    const a = msg && msg.action;
    const h = a && this.handlers[a];
    if (h) { try { h(conn, msg); } catch (e) { conn.send({ type: 'error', error: String(e && e.message || e) }); } return; }
    if (this.anyHandler) { try { this.anyHandler(conn, msg); } catch (_) {} }
  }
  _drop(conn) { this.conns.delete(conn); if (this.onClose) { try { this.onClose(conn); } catch (_) {} } }
  handleUpgrade(req, sock) {
    const key = req.headers['sec-websocket-key'];
    const version = req.headers['sec-websocket-version'];
    if (!key || version !== '13') { sock.destroy(); return; }
    const accept = crypto.createHash('sha1').update(key + GUID).digest('base64');
    const head =
      'HTTP/1.1 101 Switching Protocols\r\n' +
      'Upgrade: websocket\r\n' +
      'Connection: Upgrade\r\n' +
      `Sec-WebSocket-Accept: ${accept}\r\n` +
      '\r\n';
    sock.write(head);
    const conn = new WSConn(sock, this);
    this.conns.add(conn);
    if (this.onOpen) { try { this.onOpen(conn); } catch (_) {} }
  }
  get size() { return this.conns.size; }
}

module.exports = { WSServer };
