// KFZ-Zentrale — HTTP-Basis: Router, JSON-Body, Static-Server, Auth (Null-Dependencies)
'use strict';
const fs = require('node:fs');
const path = require('node:path');

const MIME = {
  '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8', '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml', '.png': 'image/png', '.jpg': 'image/jpeg', '.webp': 'image/webp',
  '.ico': 'image/x-icon', '.webmanifest': 'application/manifest+json',
  '.woff2': 'font/woff2', '.txt': 'text/plain; charset=utf-8', '.md': 'text/markdown; charset=utf-8',
  '.pdf': 'application/pdf', '.zip': 'application/zip',
};

function sendJson(res, code, obj) {
  const body = JSON.stringify(obj);
  res.writeHead(code, { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' });
  res.end(body);
}

function readBody(req, maxBytes = 8 * 1024 * 1024) {
  return new Promise((resolve, reject) => {
    let size = 0; const chunks = [];
    req.on('data', (c) => {
      size += c.length;
      if (size > maxBytes) { reject(new Error('Body zu gross')); req.destroy(); return; }
      chunks.push(c);
    });
    req.on('end', () => resolve(Buffer.concat(chunks)));
    req.on('error', reject);
  });
}

async function readJson(req) {
  const b = await readBody(req);
  if (!b.length) return {};
  return JSON.parse(b.toString('utf8'));
}

class Router {
  constructor() { this.routes = []; }
  add(method, pattern, fn, opts = {}) {
    // Pattern: /api/vehicles/:id/odometer -> params
    const keys = [];
    const rx = new RegExp('^' + pattern.replace(/\/+$/, '').replace(/:[^/]+/g, (m) => { keys.push(m.slice(1)); return '([^/]+)'; }) + '/?$');
    this.routes.push({ method, rx, keys, fn, auth: opts.auth !== false });
    return this;
  }
  get(p, f, o) { return this.add('GET', p, f, o); }
  post(p, f, o) { return this.add('POST', p, f, o); }
  patch(p, f, o) { return this.add('PATCH', p, f, o); }
  put(p, f, o) { return this.add('PUT', p, f, o); }
  delete(p, f, o) { return this.add('DELETE', p, f, o); }

  async dispatch(req, res, ctx) {
    const url = new URL(req.url, 'http://kfz.local');
    const pathname = decodeURIComponent(url.pathname);
    for (const r of this.routes) {
      if (r.method !== req.method) continue;
      const m = pathname.match(r.rx);
      if (!m) continue;
      const params = {};
      r.keys.forEach((k, i) => { params[k] = m[i + 1]; });
      // Kein Login/keine Session mehr: API offen (Schutz durch Cloudflare Access bzw. LAN).
      // Worker-Claim wird separat in index.js per X-KFZ-Worker geprueft.
      try {
        await r.fn(req, res, { params, query: url.searchParams, ctx, url });
      } catch (e) {
        const msg = String(e && e.message || e);
        const code = /nicht gefunden/.test(msg) ? 404 : /ungueltig|fehlt|erforderlich/.test(msg) ? 400 : 500;
        if (code === 500) console.error('[api]', msg);
        sendJson(res, code, { error: msg });
      }
      return true;
    }
    return false;
  }
}

function serveStatic(rootDir, clientDir) {
  return function (req, res) {
    const url = new URL(req.url, 'http://kfz.local');
    let p = decodeURIComponent(url.pathname);
    if (p === '/') p = '/index.html';
    const file = path.normalize(path.join(clientDir, p));
    if (!file.startsWith(clientDir)) { res.writeHead(403); res.end('Forbidden'); return; }
    fs.readFile(file, (err, data) => {
      if (err) {
        // SPA-Fallback: unbekannte Pfade -> index.html (Hash-Routing wird vom Client aufgeloest)
        if (p !== '/index.html' && !path.extname(p)) {
          fs.readFile(path.join(clientDir, 'index.html'), (e2, d2) => {
            if (e2) { res.writeHead(404); res.end('Nicht gefunden'); return; }
            res.writeHead(200, { 'Content-Type': MIME['.html'], 'Cache-Control': 'no-store' });
            res.end(d2);
          });
          return;
        }
        res.writeHead(404); res.end('Nicht gefunden');
        return;
      }
      const ext = path.extname(file).toLowerCase();
      const mime = MIME[ext] || 'application/octet-stream';
      res.writeHead(200, { 'Content-Type': mime, 'Cache-Control': 'no-store' });
      res.end(data);
    });
  };
}

// Host-Gate: OBD/Dongle-Operationen NUR fuer Geraete mit Host-Zugriff (LAN oder native App mit Host-Key).
// Browser-Variante (ueber Tunnel/Cloudflare, Quell-IP = loopback des cloudflared) wird ausgesperrt.
function requireHost(handler) {
  return async (req, res, ctx) => {
    if (req.kfzClient !== 'host') {
      sendJson(res, 403, {
        error: 'Diagnose-Zugriff nur im LAN oder mit Host-Key (native App).',
        client: req.kfzClient, remote: req.kfzRemote,
      });
      return;
    }
    return handler(req, res, ctx);
  };
}

module.exports = { Router, sendJson, readJson, readBody, serveStatic, MIME, requireHost };
