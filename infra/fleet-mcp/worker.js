// bgbrthr-fleet — MCP-Wrapper ueber die Cloudflare-Worker-Flotte (30.11.2026)
//
// Endpunkt: POST /mcp  (Streamable HTTP, bewusst zustandslos) — Muster: bgbrthr-vision
// Tools:    fleet_status, worker_request, complex_task_run, jarvis_chat, model_orchestra
// Auth:     Authorization: Bearer <FLEET_KEY> (Secret; im MCP-Portal als Bearer-Credential hinterlegt)
// Aufrufkontext: MCP-Portal mcp.schmapfel.app — dort registriert als Upstream "bgbrthr-fleet".
//
// Schutz: Ohne gueltigen Bearer-Key wird jede Anfrage mit 401 abgewiesen.
// Die Ziel-Worker behalten ihre eigene Auth (x-jarvis-Key etc.) — dieser Worker
// injiziert die Keys NUR serverseitig aus seinen Secrets und gibt sie nie zurueck.

const VERSION = "1.0.0";
const SERVER_NAME = "bgbrthr-fleet";
const PROTOCOL_VERSION = "2025-03-26";
const SUBDOMAIN = "example.workers.dev";

// Worker-Flotte: Name -> Basis-URL (Custom-Domain, sonst workers.dev)
const FLEET = {
  "jarvis": "https://jarvis.schmapfel.app",
  "complex-task": "https://complex-task.schmapfel.app",
  "model-orchestra": "https://model-orchestra.schmapfel.app",
  "bgbrthr": `https://bgbrthr.${SUBDOMAIN}`,
  "bgbrthr-vision": `https://bgbrthr-vision.${SUBDOMAIN}/mcp`,
  "image-to-video-workflow": `https://image-to-video-workflow.${SUBDOMAIN}`,
  "user": `https://user.${SUBDOMAIN}`,
  "private-ki": `https://private-ki.${SUBDOMAIN}`,
  "modelfabrik": `https://modelfabrik.${SUBDOMAIN}`,
  "pi-coder-apt": `https://pi-coder-apt.${SUBDOMAIN}`,
  "pi-coder-model": `https://pi-coder-model.${SUBDOMAIN}`,
  "sandbox-code-interpreter": `https://sandbox-code-interpreter.${SUBDOMAIN}`,
  "wecker-des-todes": `https://wecker-des-todes.${SUBDOMAIN}`,
};

// Worker, die den jarvis-UI-Key als x-jarvis-key erwarten
const JARVIS_KEY_WORKERS = new Set(["jarvis", "complex-task", "model-orchestra"]);

const JSON_HEADERS = { "content-type": "application/json", "cache-control": "no-store" };
const MAX_BODY = 16 * 1024;

const TOOLS = [
  {
    name: "fleet_status",
    description: "Health-Check der kompletten bgbrthr-Worker-Flotte (13 Worker): HTTP-Status und Latenz je Worker, parallel gemessen.",
    inputSchema: { type: "object", properties: {} },
  },
  {
    name: "worker_request",
    description: "Generischer authentifizierter Aufruf eines bgbrthr-Workers. Der passenden Worker bekommt serverseitig seinen UI-Key injiziert; eigene Header sind zusaetzlich moeglich. Liefert HTTP-Status und Body (max 16 KB).",
    inputSchema: {
      type: "object",
      properties: {
        worker: { type: "string", description: "Name aus der Flotte: " + Object.keys(FLEET).join(", ") },
        path: { type: "string", description: "Pfad, z. B. /health oder /result" },
        method: { type: "string", description: "GET (Standard) oder POST" },
        body: { type: "object", description: "JSON-Body bei POST" },
        headers: { type: "object", description: "zusaetzliche Header" },
      },
      required: ["worker"],
    },
  },
  {
    name: "complex_task_run",
    description: "Startet eine komplexe Mehrstufen-Aufgabe im complex-task-Worker (GLM-5.3-Agent mit Tools: web_search, nas_sql, rpi_exec ...). Liefert eine Task-ID (sid) zum Pollen mit worker_request (worker=complex-task, path=/result).",
    inputSchema: {
      type: "object",
      properties: { task: { type: "string", description: "Aufgabenstellung auf Deutsch" } },
      required: ["task"],
    },
  },
  {
    name: "jarvis_chat",
    description: "Chats an J.A.R.V.I.S. (jarvis-Worker /chat): persoenlicher Assistent mit Gedaechtnis (nas0-MariaDB), Websuche und App-Anbindung. Max 800 Zeichen pro Nachricht.",
    inputSchema: {
      type: "object",
      properties: { text: { type: "string", description: "Nachricht an Jarvis" } },
      required: ["text"],
    },
  },
  {
    name: "model_orchestra",
    description: "Model-Orchestra (model-orchestra.schmapfel.app): mehrmodelliges Council (/council) oder Einzelerzeugung (/generate).",
    inputSchema: {
      type: "object",
      properties: {
        mode: { type: "string", description: "generate (Standard) oder council" },
        messages: { type: "array", items: { type: "object" }, description: "Chat-Nachrichten [{role, content}]" },
        max_tokens: { type: "number", description: "max. Ausgabetokens (Standard 300)" },
      },
      required: ["messages"],
    },
  },
];

function jr(obj, status = 200) {
  return new Response(JSON.stringify(obj), { status, headers: JSON_HEADERS });
}

function authed(request, env) {
  if (!env.FLEET_KEY) return false; // ohne Secret: komplett dicht
  const h = request.headers.get("authorization") || "";
  return h === "Bearer " + env.FLEET_KEY;
}

function targetHeaders(worker, extra, env) {
  const h = { "content-type": "application/json" };
  // Keys werden vom Aufrufer nie gesehen; nur bekannte Worker bekommen ihren Key.
  if (JARVIS_KEY_WORKERS.has(worker)) {
    h["x-jarvis-key"] = String((env && env.JARVIS_UI_KEY) || "");
  }
  if (extra && typeof extra === "object") {
    for (const [k, v] of Object.entries(extra)) {
      if (/^(authorization|cf-access)/i.test(k)) continue; // keine Fremd-Auth durchreichen
      h[k] = String(v);
    }
  }
  return h;
}

async function callWorker(env, worker, path = "/", method = "GET", body, extra) {
  const base = FLEET[worker];
  if (!base) throw new Error("unbekannter Worker: " + worker + " (verfuegbar: " + Object.keys(FLEET).join(", ") + ")");
  const url = base.replace(/\/$/, "") + (path.startsWith("/") ? path : "/" + path);
  const init = { method, headers: targetHeaders(worker, extra, env), signal: AbortSignal.timeout(25_000) };
  if (method === "POST" && body !== undefined) init.body = JSON.stringify(body);
  const res = await fetch(url, init);
  const text = (await res.text()).slice(0, MAX_BODY);
  let parsed = text;
  try { parsed = JSON.parse(text); } catch { /* Klartext lassen */ }
  return { status: res.status, ok: res.ok, body: parsed };
}

async function toolFleetStatus(env) {
  const jobs = Object.entries(FLEET).map(async ([name, base]) => {
    const t0 = Date.now();
    try {
      const res = await fetch(base.replace(/\/$/, "") + "/health", {
        headers: name === "jarvis" || name === "complex-task" || name === "model-orchestra" ? { "x-jarvis-key": String(env.JARVIS_UI_KEY || "") } : {},
        signal: AbortSignal.timeout(8_000),
      });
      return { worker: name, status: res.status, ok: res.ok, ms: Date.now() - t0 };
    } catch (e) {
      return { worker: name, status: 0, ok: false, error: String(e).slice(0, 120), ms: Date.now() - t0 };
    }
  });
  const results = await Promise.all(jobs);
  return { ok: true, fleet: results, healthy: results.filter((r) => r.ok).length + "/" + results.length, ts: new Date().toISOString() };
}

async function toolWorkerRequest(env, a) {
  const r = await callWorker(env, a.worker, a.path || "/", (a.method || "GET").toUpperCase() === "POST" ? "POST" : "GET", a.body, a.headers);
  return r;
}

async function toolComplexTask(env, a) {
  return callWorker(env, "complex-task", "/run", "POST", { task: String(a.task || "").slice(0, 4000) });
}

async function toolJarvisChat(env, a) {
  return callWorker(env, "jarvis", "/chat", "POST", { text: String(a.text || "").slice(0, 800) });
}

async function toolModelOrchestra(env, a) {
  const path = a.mode === "council" ? "/council" : "/generate";
  const body = { messages: Array.isArray(a.messages) ? a.messages.slice(0, 12) : [], max_tokens: Math.min(4000, Math.max(8, Number(a.max_tokens) || 300)) };
  if (a.mode) body.mode = a.mode;
  return callWorker(env, "model-orchestra", path, "POST", body);
}

const HANDLERS = {
  fleet_status: toolFleetStatus,
  worker_request: toolWorkerRequest,
  complex_task_run: toolComplexTask,
  jarvis_chat: toolJarvisChat,
  model_orchestra: toolModelOrchestra,
};

function rpcOk(id, result) {
  // Rohes Result (initialize, ping, tools/list)
  return { jsonrpc: "2.0", id, result };
}

function rpcToolResult(id, result) {
  // Tool-Aufruf-Ergebnis (tools/call) — content-wrapped
  return { jsonrpc: "2.0", id, result: { content: [{ type: "text", text: JSON.stringify(result) }] } };
}

function rpcError(id, code, message) {
  return { jsonrpc: "2.0", id, error: { code, message } };
}

async function handleMcp(request, env) {
  let body;
  try { body = await request.json(); } catch { return jr({ error: "JSON unlesbar" }, 400); }
  const id = body.id ?? null;
  const method = body.method;

  if (method === "initialize") {
    return jr(rpcOk(id, {
      protocolVersion:
        body.params && body.params.protocolVersion ? body.params.protocolVersion : PROTOCOL_VERSION,
      capabilities: { tools: { listChanged: false } },
      serverInfo: { name: SERVER_NAME, version: VERSION },
      instructions:
        "Wrapper ueber die bgbrthr-Worker-Flotte. Werkzeuge: fleet_status (Health aller Worker), " +
        "worker_request (generischer authentifizierter Aufruf), complex_task_run (Mehrstufen-Aufgaben), " +
        "jarvis_chat (Assistent), model_orchestra (mehrmodellige Erzeugung).",
    }));
  }
  if (method === "ping") return jr(rpcOk(id, {}));
  if (method && String(method).startsWith("notifications/")) return new Response(null, { status: 202 });
  if (method === "tools/list") return jr(rpcOk(id, { tools: TOOLS }));
  if (method === "tools/call") {
    const name = body.params?.name;
    const args = body.params?.arguments || {};
    const fn = HANDLERS[name];
    if (!fn) return jr(rpcError(id, -32601, "Tool unbekannt: " + name));
    try {
      const result = await fn(env, args);
      return jr(rpcToolResult(id, result));
    } catch (e) {
      return jr(rpcToolResult(id, { ok: false, error: String(e && e.message || e) }));
    }
  }
  return jr(rpcError(id, -32601, "Methode ununterstuetzt: " + method));
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);

    if (url.pathname === "/mcp" || url.pathname === "/mcp/") {
      if (!authed(request, env)) return jr({ error: "unbefugt (Bearer FLEET_KEY erforderlich)" }, 401);
      if (request.method !== "POST") {
        return new Response(null, { status: 405, headers: { Allow: "POST" } });
      }
      return handleMcp(request, env);
    }

    if (url.pathname === "/" || url.pathname === "/health") {
      return jr({ server: SERVER_NAME, version: VERSION, fleetSize: Object.keys(FLEET).length, ok: true });
    }

    return jr({ error: "pfad: /mcp, /health" }, 404);
  },
};
