// KFZ-Zentrale — Konfiguration (Env-Datei + Umgebungsvariablen)
'use strict';
const fs = require('node:fs');
const path = require('node:path');

function loadEnvFile(p) {
  try {
    const lines = fs.readFileSync(p, 'utf8').split('\n');
    for (const l of lines) {
      const m = l.match(/^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$/);
      if (m && process.env[m[1]] === undefined) process.env[m[1]] = m[2];
    }
  } catch (_) { /* Env-Datei optional */ }
}

const ENV_PATHS = [
  process.env.KFZ_ENV_FILE,
  path.join(process.env.HOME || '/root', '.config/kfz/kfz.env'),
  path.join(__dirname, '..', 'kfz.env'),
].filter(Boolean);

for (const p of ENV_PATHS) loadEnvFile(p);

const cfg = {
  version: '1.0.0',
  env: process.env.KFZ_ENV || 'prod',
  host: process.env.KFZ_HOST || '0.0.0.0',
  port: Number(process.env.KFZ_PORT || 5100),
  uiKey: process.env.KFZ_UI_KEY || '',           // leer = nur LAN ohne Auth
  workerKey: process.env.KFZ_WORKER_KEY || '',
  hostKey: process.env.KFZ_HOST_KEY || '',       // native Apps/Programme mit Host-Zugriff (X-KFZ-Host)
  lanPrefix: process.env.KFZ_LAN_PREFIX || '192.168.188.',

  db: {
    host: process.env.KFZ_DB_HOST || '127.0.0.1',
    port: Number(process.env.KFZ_DB_PORT || 33007),
    user: process.env.KFZ_DB_USER || 'kfz_app',
    password: process.env.KFZ_DB_PASS || '',
    database: process.env.KFZ_DB_NAME || 'kfz',
    poolSize: Number(process.env.KFZ_DB_POOL || 4),
  },

  ai: {
    token: process.env.CF_AI_TOKEN || '',
    account: process.env.CF_ACCOUNT_ID || '06da7ab3e0cc162de6063482383bf928',
    gateway: process.env.CF_AI_GATEWAY || 'gateway1',
    model: process.env.CF_AI_MODEL || '@cf/zai-org/glm-5.3',
    baseUrl: process.env.CF_AI_URL || '',
  },

  jarvis: {
    url: process.env.JARVIS_URL || 'https://jarvis.schmapfel.app',
    key: process.env.JARVIS_UI_KEY || '',
  },

  obd: {
    defaultTransport: process.env.KFZ_OBD_TRANSPORT || 'demo',      // demo | tcp | serial
    tcpHost: process.env.KFZ_OBD_TCP_HOST || '192.168.0.10',         // AUTOGEN WiFi-Dongle
    tcpPort: Number(process.env.KFZ_OBD_TCP_PORT || 35000),
    serialDev: process.env.KFZ_OBD_SERIAL || '/dev/rfcomm0',
    serialBaud: Number(process.env.KFZ_OBD_BAUD || 38400),
    openvciPy: process.env.KFZ_OPENVCI_PY || 'python3',
  },

  research: {
    tavilyKey: process.env.TAVILY_API_KEY || '',
    braveKey: process.env.BRAVE_SEARCH_API_KEY || '',
    googleCseKey: process.env.GOOGLE_CSE_KEY || '',
    googleCseCx: process.env.GOOGLE_CSE_CX || '',
    serpapiKey: process.env.SERPAPI_KEY || '',
    ebay: {
      clientId: process.env.EBAY_CLIENT_ID || '',
      clientSecret: process.env.EBAY_CLIENT_SECRET || '',
    },
  },

  knowledgeDir: path.join(__dirname, '..', '..', '..', 'knowledge'),
  repoRoot: path.join(__dirname, '..', '..', '..'),
};

cfg.ai.url = cfg.ai.baseUrl ||
  `https://gateway.ai.cloudflare.com/v1/${cfg.ai.account}/${cfg.ai.gateway}/workers-ai`;

module.exports = cfg;
