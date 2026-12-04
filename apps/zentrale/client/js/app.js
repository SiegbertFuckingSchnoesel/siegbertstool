/* KFZ-Zentrale — SPA (Vanilla, keine Abhaengigkeiten)
   Ansichten: Dashboard, Fahrzeuge, Detail, Diagnose, Live, Stellglieder,
   Codierung, Kennfeld, Teile & Preise, KI-Diagnose, Wissen (+OelFinder), Einstellungen
*/
'use strict';

// ---------- API-Basis (kein Login; optionaler UI-Key aus localStorage für Skripte) ----------
const API_KEY = localStorage.getItem('kfz_key') || '';
async function api(method, path, body) {
  const headers = { 'Content-Type': 'application/json' };
  if (API_KEY) headers['X-KFZ-Key'] = API_KEY;
  const res = await fetch(path, { method, headers, body: body ? JSON.stringify(body) : undefined });
  if (!res.ok) {
    const t = await res.text().catch(() => '');
    throw new Error(`${res.status} ${t.slice(0, 200)}`);
  }
  return res.json();
}
const GET = (p) => api('GET', p);
const POST = (p, b) => api('POST', p, b);
const PATCH = (p, b) => api('PATCH', p, b);

// ---------- WebSocket (Live) ----------
let ws = null;
function wsConnect() {
  const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
  ws = new WebSocket(`${proto}//${location.host}/ws`);
  ws.onopen = () => { ws.send(JSON.stringify({ action: 'obd-status' })); };
  ws.onmessage = (e) => {
    try { const m = JSON.parse(e.data); route.wsMsg(m); } catch {}
  };
  ws.onclose = () => setTimeout(wsConnect, 3000);
}
function wsSend(o) { if (ws && ws.readyState === 1) ws.send(JSON.stringify(o)); }

// ---------- Router ----------
const VIEWS = {};
let currentHash = location.hash || '#/';
function nav(h) { location.hash = h; }
window.addEventListener('hashchange', render);

const NAV = [
  ['#/', 'Dashboard', '⌂'],
  ['#/fahrzeuge', 'Fahrzeuge', '🚗'],
  ['#/foto', 'Foto-Import', '📸'],
  ['#/diagnose', 'Diagnose', '🔧'],
  ['#/diagdaten', 'Diagnose-Daten', '🗄'],
  ['#/checkliste', 'Checklisten', '✅'],
  ['#/sis', 'Geführte Suche', '🧭'],
  ['#/systeme', 'Systeme', '🏗'],
  ['#/live', 'Live', '📈'],
  ['#/stellglieder', 'Stellglieder', '⚡'],
  ['#/codierung', 'Codierung', '🧩'],
  ['#/kennfeld', 'Kennfeld', '🗺'],
  ['#/teile', 'Teile & Preise', '📦'],
  ['#/ki', 'KI-Diagnose', '🧠'],
  ['#/wissen', 'Wissen & Ölfinder', '📚'],
  ['#/einstellungen', 'Einstellungen', '⚙'],
];

// Tab-Zuordnung fuer die Bottom-Tab-Bar (erste Treffer-Präfix gewinnt)
const TAB_OF = [
  ['#/fahrzeuge', 'veh'], ['#/diagnose', 'diag'], ['#/diagdaten', 'diag'], ['#/live', 'diag'],
  ['#/stellglieder', 'diag'], ['#/codierung', 'diag'], ['#/kennfeld', 'diag'],
  ['#/systeme', 'diag'], ['#/sis', 'diag'],
  ['#/wissen', 'wiss'], ['#/ki', 'wiss'], ['#/teile', 'wiss'],
  ['#/menue', 'more'], ['#/einstellungen', 'more'], ['#/checkliste', 'more'],
];

function el(html) { const t = document.createElement('template'); t.innerHTML = html.trim(); return t.content.firstElementChild; }
function esc(s) { return String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c])); }
function fmtD(s) { return s ? new Date(s).toLocaleString('de-DE', { dateStyle: 'short', timeStyle: 'short' }) : '—'; }
function km(n) { return (n ?? 0).toLocaleString('de-DE') + ' km'; }
function setStatusBar(l, r) { document.getElementById('status-left').textContent = l || ''; document.getElementById('status-right').textContent = r || ''; }

async function render() {
  currentHash = location.hash || '#/';
  document.getElementById('nav').innerHTML = NAV.map(([h, t, i]) =>
    `<a href="${h}" class="${currentHash.startsWith(h === '#/' ? '#/' : h) && (h !== '#/' || currentHash === '#/') ? 'active' : ''}">${t}</a>`).join('');
  const tab = currentHash === '#/' || currentHash === ''
    ? 'home' : (TAB_OF.find(([p]) => currentHash.startsWith(p)) || [, 'more'])[1];
  document.querySelectorAll('#tabbar a').forEach((a) => a.classList.toggle('active', a.dataset.tab === tab));
  const view = document.getElementById('view');
  const [, path, arg] = currentHash.match(/^#(\/[\w-]*)(?:\/(\d+))?/) || [];
  view.innerHTML = '<div class="muted">lade…</div>';
  try {
    const v = VIEWS[path || '/'] || VIEWS['/'];
    await v(view, arg);
  } catch (e) {
    view.innerHTML = `<div class="card"><h2>Fehler</h2><p class="mono">${esc(e.message)}</p></div>`;
  }
}

// ---------- Health-Ticker ----------
async function healthTick() {
  try {
    const h = await GET('/api/health');
    document.getElementById('obd-dot').classList.toggle('on', h.obd?.connected);
    document.getElementById('live-dot').classList.toggle('on', !!h.live);
    setStatusBar(h.db ? 'DB ✓' : 'DB ✗', `OBD: ${h.obd?.transport || '—'} | Live: ${h.live ? 'an' : 'aus'} | Worker-Verbindungen: ${h.workers ?? 0}`);
  } catch { setStatusBar('Zentrale nicht erreichbar'); }
}
setInterval(healthTick, 10000);

// ---------- Ansichten ----------
VIEWS['/'] = async (view) => {
  const [veh, jobs] = await Promise.all([GET('/api/vehicles'), GET('/api/jobs')]);
  const vs = veh.vehicles || [];
  const dtcOpen = vs.reduce((a, v) => a + (v.dtc_open || 0), 0);
  view.innerHTML = `
    <h1>Werkstatt-Übersicht</h1>
    <div class="kpi-row">
      <div class="kpi accent"><div class="v">${vs.length}</div><div class="l">Fahrzeuge</div></div>
      <div class="kpi ${dtcOpen ? 'err' : 'ok'}"><div class="v">${dtcOpen}</div><div class="l">offene Fehler</div></div>
      <div class="kpi"><div class="v">${(jobs.jobs || []).filter(j => j.status === 'queued').length}</div><div class="l">Jobs in Warteschlange</div></div>
    </div>
    <div class="tiles">
      ${[['#/fahrzeuge', '🚗', 'Fahrzeuge'], ['#/diagnose', '🔧', 'Diagnose'], ['#/checkliste', '✅', 'Checkliste'],
         ['#/diagdaten', '🗄', 'Diagnose-Daten'], ['#/ki', '🧠', 'KI-Diagnose'], ['#/sis', '🧭', 'SIS'],
         ['#/wissen', '📚', 'Wissen'], ['#/menue', '☰', 'Mehr']].map(([h, i, t]) =>
        `<a class="tile" href="${h}"><span class="ti">${i}</span><span class="tl">${t}</span></a>`).join('')}
    </div>
    <div class="grid cols-2">
      <div class="card"><h3>Fahrzeuge</h3>
        ${vs.map(v => `<div class="timeline-item"><span class="when">${esc(v.license_plate || '')}</span>
          <div><a href="#/fahrzeuge/${v.id}"><b>${esc(v.brand)} ${esc(v.model)}</b> ${esc(v.variant || '')}</a><br>
          <span class="muted small">${esc(v.engine_code || '')} · ${km(v.km_current)} · ${v.dtc_open ? `<span class="badge-dtc">${v.dtc_open} Fehler</span>` : '<span class="pill ok">keine Fehler</span>'}</span></div></div>`).join('') || '<p class="muted">Noch keine Fahrzeuge — unter „Fahrzeuge" anlegen.</p>'}
      </div>
      <div class="card"><h3>Nächste Wartungen</h3><p class="muted small">Je Fahrzeug unter <a href="#/fahrzeuge">Fahrzeuge → Detail</a> — dort „Service-Zusammenstellung".</p>
        <pre class="json">„Stell mir den anfallenden Service zusammen" — auch über Jarvis fragen (💬 oben rechts).</pre>
      </div>
    </div>`;
};

VIEWS['/fahrzeuge'] = async (view, arg) => {
  if (arg) return vehicleDetail(view, +arg);
  const { vehicles } = await GET('/api/vehicles');
  view.innerHTML = `
    <h1>Fahrzeuge</h1>
    <div class="searchbar"><input id="vf-q" placeholder="Suchen: Marke, Modell, VIN, Kennzeichen, HSN TSN" onkeydown="if(event.key==='Enter')nav('#/fahrzeuge?q='+encodeURIComponent(this.value))"></div>
    <div class="card">
    <table><thead><tr><th>Fahrzeug</th><th>Motor</th><th>km</th><th>Status</th><th>Fehler</th><th></th></tr></thead>
    <tbody>${(vehicles || []).map(v => `<tr>
      <td><a href="#/fahrzeuge/${v.id}"><b>${esc(v.brand)} ${esc(v.model)}</b><br><span class="muted small">${esc(v.variant || '')} ${v.license_plate ? '· ' + esc(v.license_plate) : ''}</span></a></td>
      <td class="mono small">${esc(v.engine_code || '—')}<br><span class="muted">${v.power_kw || '?'} kW · ${esc(v.fuel || '')}</span></td>
      <td class="num">${km(v.km_current)}</td>
      <td>${v.status === 'aktiv' ? '<span class="pill ok">aktiv</span>' : `<span class="pill info">${esc(v.status)}</span>`}</td>
      <td>${v.dtc_open ? `<span class="badge-dtc">${v.dtc_open}</span>` : '—'}</td>
      <td><a class="btn sm" href="#/fahrzeuge/${v.id}">öffnen</a></td></tr>`).join('')}</tbody></table></div>
    <div class="card"><h3>Neues Fahrzeug</h3>
      <div class="form-grid">
        <label>VIN (17)</label><input id="nv-vin" placeholder="WBAVD...">
        <label>HSN / TSN</label><div class="row"><input id="nv-hsn" placeholder="0001"><input id="nv-tsn" placeholder="ALL"></div>
        <label>Marke / Modell</label><div class="row"><input id="nv-brand" placeholder="BMW"><input id="nv-model" placeholder="325i touring"></div>
        <label>Motorcode</label><input id="nv-engine" placeholder="N52B30">
        <label>Kennzeichen</label><input id="nv-plate" placeholder="...">
        <label>km-Stand</label><input id="nv-km" type="number" value="0">
      </div>
      <div class="row" style="margin-top:12px"><button class="btn primary" id="nv-save">Anlegen (auto. Anreicherung VIN/KBA/Motor)</button>
      <span class="muted small">Daten werden automatisch aus KBA/VIN/Motorcode aufgereichert.</span></div>
    </div>`;
  document.getElementById('nv-save').onclick = async () => {
    const body = {
      vin: document.getElementById('nv-vin').value.trim(),
      hsn: document.getElementById('nv-hsn').value.trim(),
      tsn: document.getElementById('nv-tsn').value.trim(),
      brand: document.getElementById('nv-brand').value.trim(),
      model: document.getElementById('nv-model').value.trim(),
      engine_code: document.getElementById('nv-engine').value.trim(),
      license_plate: document.getElementById('nv-plate').value.trim(),
      km_current: +document.getElementById('nv-km').value || 0,
    };
    if (!body.vin && !body.hsn && !body.brand) { alert('VIN, HSN/TSN oder Marke angeben'); return; }
    await POST('/api/vehicles', body);
    render();
  };
};

async function vehicleDetail(view, id) {
  const v = await GET(`/api/vehicles/${id}`);
  const hist = await GET(`/api/vehicles/${id}/history`);
  const svc = await GET(`/api/service/${id}`);
  const oel = await GET(`/api/oelfinder?brand=${encodeURIComponent(v.brand)}&model=${encodeURIComponent(v.model)}&engine=${encodeURIComponent(v.engine_code || '')}${v.hsn ? `&hsn=${v.hsn}&tsn=${v.tsn}` : ''}`);
  const due = (svc.faellig || []);
  const oelData = oel.oel || {};
  view.innerHTML = `
    <div class="row"><h1 style="margin:0">${esc(v.brand)} ${esc(v.model)} <span class="muted">${esc(v.variant || '')}</span></h1>
      <span class="spacer"></span><a class="btn sm" href="#/diagnose">Diagnose</a> <a class="btn sm" href="#/fahrzeuge">← Liste</a></div>
    <div class="kpi-row">
      <div class="kpi"><div class="v small" style="font-size:15px">${esc(v.license_plate || '—')}</div><div class="l">Kennzeichen</div></div>
      <div class="kpi"><div class="v">${km(v.km_current)}</div><div class="l">Kilometerstand</div></div>
      <div class="kpi ${v.dtc_open ? 'err' : 'ok'}"><div class="v">${v.dtc_open}</div><div class="l">offene Fehler</div></div>
      <div class="kpi"><div class="v small" style="font-size:13px" class="mono">${esc(v.vin || '—')}</div><div class="l">VIN</div></div>
    </div>
    <div class="grid cols-2">
      <div class="card"><h3>Service-Zusammenstellung ${due.length ? `<span class="pill err">${due.length} fällig</span>` : ''}</h3>
        <table><tbody>
        ${(due.length ? due : (svc.hinweis ? [] : [])).map(r => `<tr><td><b>${esc(r.task)}</b><br><span class="muted small">${r.due_km ? 'fällig bei ' + km(r.due_km) : ''} ${r.due_date ? 'bis ' + esc(r.due_date) : ''}</span></td>
          <td class="num"><button class="btn sm" onclick="markDone(${id},${r.id})">erledigt</button></td></tr>`).join('')}
        </tbody></table>
        ${due.length ? '' : `<p class="muted small">${esc(svc.hinweis || 'Keine fälligen Wartungen.')}</p>
        <details><summary class="small">Wartungsregeln verwalten / Vorschlag anlegen</summary>
        <div id="rule-suggest"></div>
        <div class="row" style="margin-top:8px">
          <input id="rule-task" placeholder="Aufgabe"><input id="rule-km" type="number" placeholder="Intervall km" style="max-width:110px">
          <input id="rule-mo" type="number" placeholder="Monate" style="max-width:90px">
          <button class="btn sm primary" onclick="addRule(${id})">+ Regel</button></div>
        ${(svc.vorschlag_regeln || []).map(r => `<div class="row small" style="margin-top:6px"><span>${esc(r.task)} (${r.interval_km ? r.interval_km + ' km' : ''}${r.interval_months ? '/' + r.interval_months + ' Mon.' : ''})</span>
          <button class="btn sm" onclick="addRuleFrom(${id},'${esc(r.task)}',${r.interval_km || 'null'},${r.interval_months || 'null'})">übernehmen</button></div>`).join('')}
        </details>`}
        <h3>Öl-Service</h3>
        <table><tbody>
          <tr><td>Ölmenge (mit Filter)</td><td class="num mono">${oelData.fuellmengen?.motoroel?.mit_filter ?? svc.oelservice?.oel_menge_l ?? '—'} L</td></tr>
          <tr><td>Viskosität</td><td>${esc(svc.oelservice?.viskositaet || oelData.viskositaeten?.[0] || '—')}</td></tr>
          <tr><td>Freigaben</td><td>${(svc.oelservice?.freigaben || oelData.freigaben || []).map(f => `<span class="pill info">${esc(f)}</span>`).join(' ') || '—'}</td></tr>
          <tr><td>Ölfilter</td><td>${(svc.oelservice?.teile || []).map(t => `${esc(t.name)} <span class="mono small">${esc(t.oe)}</span>`).join('<br>') || '—'}</td></tr>
        </tbody></table>
      </div>
      <div class="card"><h3>Stammdaten</h3>
        <table><tbody>
          <tr><td>HSN/TSN</td><td class="mono">${esc(v.hsn || '—')} / ${esc(v.tsn || '—')}</td></tr>
          <tr><td>Motorcode</td><td class="mono">${esc(v.engine_code || '—')}</td></tr>
          <tr><td>Kraftstoff</td><td>${esc(v.fuel || '—')}</td></tr>
          <tr><td>Leistung/Hubraum</td><td>${v.power_kw || '—'} kW / ${v.displacement_cm3 || '—'} cm³</td></tr>
          <tr><td>Getriebe</td><td>${esc(v.gearbox || '—')}</td></tr>
          <tr><td>Erstzulassung</td><td>${esc(v.year_first_reg || '—')}</td></tr>
          <tr><td>Öl-Produkte (Ölfinder)</td><td>${(oelData.produkte || []).map(p => `<span class="pill info" title="${esc(p.freigaben?.join(', ') || '')}">${esc(p.marke)} ${esc(p.name)} · ${esc(p.artikelnummer)}</span>`).join(' ') || '<span class="muted small">keine kuratierten Produkte — Worker bemühen</span>'}</td></tr>
          <tr><td>Abgas-Solldaten (AU)</td><td id="vd-abgas"><span class="muted small">lade…</span></td></tr>
        </tbody></table>
        <h3>km-Stand aktualisieren</h3>
        <div class="row"><input id="odo-km" type="number" placeholder="neuer km-Stand"><button class="btn sm primary" onclick="addOdo(${id})">speichern</button></div>
      </div>
    </div>
    <div class="card"><h3>Historie</h3>
      ${[...(hist.timeline.dtc || []), ...(hist.timeline.work || []), ...(hist.timeline.odometer || [])]
        .sort((a, b) => (b.ts || '').localeCompare(a.ts || ''))
        .slice(0, 40)
        .map(x => `<div class="timeline-item"><span class="when">${fmtD(x.ts)}</span><div>
          ${x.code ? `<span class="badge-dtc mono">${esc(x.code)}</span> ${esc(x.description || x.status || '')} ${x.km ? '<span class="muted small">' + km(x.km) + '</span>' : ''}`
            : x.title ? `<b>${esc(x.title)}</b> ${x.cost_eur ? '<span class="muted small">' + x.cost_eur + ' €</span>' : ''} ${x.km ? '<span class="muted small">' + km(x.km) + '</span>' : ''}`
            : `Kilometerstand: ${km(x.km)} <span class="muted small">(${esc(x.source || '')})</span>`}</div></div>`).join('') || '<p class="muted">Noch keine Einträge.</p>'}
      <h3>Arbeit protokollieren</h3>
      <div class="form-grid">
        <label>Titel</label><input id="wl-title" placeholder="z. B. Bremsscheiben VA gewechselt">
        <label>Art</label><select id="wl-type"><option>wartung</option><option>reparatur</option><option>diagnose</option><option>codierung</option><option>tuning</option><option>einbau</option><option>sonstiges</option></select>
        <label>Beschreibung</label><input id="wl-desc">
        <label>Kosten €</label><input id="wl-cost" type="number">
      </div>
      <div class="row" style="margin-top:10px"><button class="btn primary sm" onclick="addWork(${id})">ins Journal</button></div>
    </div>`;
  // Abgas-Solldaten (AU-Grenzwerte) live nachladen
  const abgasEl = document.getElementById('vd-abgas');
  if (abgasEl) {
    GET(`/api/abgas?fuel=${encodeURIComponent((v.fuel || '').toLowerCase().includes('diesel') ? 'diesel' : 'benzin')}&first_reg=${encodeURIComponent(v.year_first_reg || '')}`)
      .then((a) => {
        const r = a.anwendbar;
        if (!r) { abgasEl.innerHTML = '<span class="muted small">—</span>'; return; }
        const bits = [];
        if (r.co_erhoehter_leerlauf_vol_prozent != null) bits.push(`CO ≤ ${r.co_erhoehter_leerlauf_vol_prozent} %vol (erhöhter Leerlauf)`);
        if (r.co_leerlauf_vol_prozent != null) bits.push(`CO ≤ ${r.co_leerlauf_vol_prozent} %vol (Leerlauf)`);
        if (r.lambda) bits.push(`λ ${r.lambda[0]}–${r.lambda[1]}`);
        if (r.truebung_max_k_pro_m != null) bits.push(`Trübung ≤ ${r.truebung_max_k_pro_m} m⁻¹`);
        if (r.pn_max_pro_cm3) bits.push(`PN ≤ 2,5×10⁵ /cm³`);
        abgasEl.innerHTML = bits.join(' · ') || '—' + ` <span class="muted small">(${r.bedingung})</span>`;
      })
      .catch(() => { abgasEl.innerHTML = '<span class="muted small">—</span>'; });
  }

  window.markDone = async (vid, rid) => { await POST(`/api/service/${vid}/rules/${rid}/done`, {}); vehicleDetail(document.getElementById('view'), vid); };
  window.addRule = async (vid) => {
    await POST(`/api/service/${vid}/rules`, {
      task: document.getElementById('rule-task').value,
      interval_km: +document.getElementById('rule-km').value || null,
      interval_months: +document.getElementById('rule-mo').value || null,
    }); vehicleDetail(document.getElementById('view'), vid);
  };
  window.addRuleFrom = async (vid, task, kmI, moI) => { await POST(`/api/service/${vid}/rules`, { task, interval_km: kmI, interval_months: moI }); vehicleDetail(document.getElementById('view'), vid); };
  window.addOdo = async (vid) => { await POST(`/api/vehicles/${vid}/odometer`, { km: +document.getElementById('odo-km').value }); vehicleDetail(document.getElementById('view'), vid); };
  window.addWork = async (vid) => {
    await POST(`/api/vehicles/${vid}/work`, {
      title: document.getElementById('wl-title').value,
      type: document.getElementById('wl-type').value,
      description: document.getElementById('wl-desc').value,
      cost_eur: +document.getElementById('wl-cost').value || null,
    }); vehicleDetail(document.getElementById('view'), vid);
  };
};

VIEWS['/diagnose'] = async (view) => {
  const st = await GET('/api/obd/status');
  const vehs = await GET('/api/vehicles');
  view.innerHTML = `
    <h1>Diagnose <span class="pill ${st.connected ? 'ok' : 'info'}">${st.connected ? 'verbunden (' + esc(st.transport || '') + ')' : 'getrennt'}</span></h1>
    <div class="card"><h3>OBD-Dongle (AUTOGEN WiFi / Bluetooth / Demo)</h3>
      <div class="form-grid">
        <label>Transport</label>
        <select id="obd-kind">
          <option value="demo">Demo-Simulator (E91 325i)</option>
          <option value="tcp">WiFi AUTOGEN (192.168.0.10:35000)</option>
          <option value="serial">Bluetooth/USB (serial)</option>
        </select>
        <label>Host (WiFi)</label><input id="obd-host" value="192.168.0.10">
        <label>Port</label><input id="obd-port" type="number" value="35000">
        <label>Fahrzeug-Zuordnung</label>
        <select id="obd-veh"><option value="">— keins —</option>${(vehs.vehicles || []).map(v => `<option value="${v.id}">${esc(v.brand + ' ' + v.model + ' (' + (v.license_plate || v.vin || v.id) + ')')}</option>`).join('')}</select>
      </div>
      <div class="row" style="margin-top:12px">
        <button class="btn primary" id="obd-connect">Verbinden</button>
        <button class="btn" id="obd-disc" ${st.connected ? '' : 'disabled'}>Trennen</button>
        <button class="btn" id="obd-read" ${st.connected ? '' : 'disabled'}>VIN & km lesen</button>
        <button class="btn" id="obd-scan" ${st.connected ? '' : 'disabled'}>Fehlerspeicher lesen</button>
        <button class="btn danger" id="obd-clear" ${st.connected ? '' : 'disabled'}>Fehlerspeicher löschen</button>
      </div>
      <div id="obd-result" style="margin-top:12px"></div>
    </div>`;
  const sel = () => document.getElementById('obd-veh').value || null;
  document.getElementById('obd-connect').onclick = async () => {
    const kind = document.getElementById('obd-kind').value;
    const r = await POST('/api/obd/connect', { transport: kind, host: document.getElementById('obd-host').value, port: +document.getElementById('obd-port').value, vehicleId: sel() ? +sel() : null });
    document.getElementById('obd-result').innerHTML = `<pre class="json">${esc(JSON.stringify(r, null, 2))}</pre>`;
    healthTick(); render();
  };
  document.getElementById('obd-disc').onclick = async () => { await POST('/api/obd/disconnect', {}); render(); };
  document.getElementById('obd-read').onclick = async () => {
    const r = await POST('/api/obd/read-info', { vehicleId: sel() ? +sel() : null });
    document.getElementById('obd-result').innerHTML = `<pre class="json">VIN: ${esc(r.vin || 'nicht lesbar')}\nkm (PID 21): ${r.km ?? '—'}\nECUs: ${esc(JSON.stringify(r.ecus || [], null, 2))}</pre>`;
  };
  document.getElementById('obd-scan').onclick = async () => {
    const r = await POST('/api/obd/scan-dtc', { vehicleId: sel() ? +sel() : null });
    document.getElementById('obd-result').innerHTML =
      `<h3>Fehlerspeicher: ${r.count}</h3>` + (r.dtcs || []).map(d =>
        `<div class="diag-item"><div class="diag-head"><span class="badge-dtc mono">${esc(d.code)}</span>
        <span class="pill ${d.status === 'aktiv' ? 'err' : 'warn'}">${esc(d.status)}</span></div>
        <div>${esc(d.description || '—')}</div>
        <button class="btn sm" onclick="nav('#/ki?code=${esc(d.code)}')">KI-Diagnose starten</button></div>`).join('');
  };
  document.getElementById('obd-clear').onclick = async () => {
    if (!confirm('Fehlerspeicher wirklich löschen? Freeze-Frames werden im Journal als gelöscht markiert.')) return;
    const r = await POST('/api/obd/clear-dtc', { vehicleId: sel() ? +sel() : null });
    document.getElementById('obd-result').innerHTML = `<pre class="json">${esc(JSON.stringify(r, null, 2))}</pre>`;
  };
};

VIEWS['/live'] = async (view) => {
  const st = await GET('/api/obd/status');
  const pids = await GET('/api/obd/pids');
  view.innerHTML = `
    <h1>Live-Monitoring</h1>
    <div class="card"><div class="row">
      <label style="margin:0">PIDs</label>
      <select id="live-pids" multiple size="6" style="min-width:280px">
        ${Object.entries(pids.pids).map(([k, d]) => `<option value="${k}" ${(pids.defaultWatch || []).includes(k) ? 'selected' : ''}>${k} — ${esc(d.name)} (${esc(d.unit)})</option>`).join('')}
      </select>
      <label style="margin:0">Rate (Hz)</label><input id="live-rate" type="number" value="2" min="1" max="10" style="max-width:80px">
      <button class="btn primary" id="live-start" ${st.connected ? '' : 'disabled'}>Start</button>
      <button class="btn" id="live-stop">Stop</button>
    </div></div>
    <div class="gauges" id="gauges"></div>`;
  const gauges = {};
  const gaugeFor = (pid, name, unit, min, max) => {
    if (!gauges[pid]) {
      const g = el(`<div class="gauge"><div class="name">${esc(name)}</div><div class="val">—</div><div class="unit">${esc(unit || '')}</div><div class="bar"><i></i></div></div>`);
      document.getElementById('gauges').appendChild(g);
      gauges[pid] = g;
    }
    return gauges[pid];
  };
  route.wsMsg = (m) => {
    if (m.type === 'live') {
      const g = gaugeFor(m.pid, m.name, m.unit);
      g.querySelector('.val').textContent = m.value.toLocaleString('de-DE');
      const pct = Math.max(0, Math.min(100, m.value));
      g.querySelector('.bar i').style.width = pct + '%';
    }
    if (m.type === 'live-stopped') { setStatusBar('Live gestoppt'); }
  };
  document.getElementById('live-start').onclick = () => {
    const sel = [...document.getElementById('live-pids').selectedOptions].map(o => o.value);
    wsSend({ action: 'live-start', pids: sel, rate: +document.getElementById('live-rate').value });
  };
  document.getElementById('live-stop').onclick = () => wsSend({ action: 'live-stop' });
};

VIEWS['/stellglieder'] = async (view) => {
  const p = await GET('/api/actuators');
  view.innerHTML = `
    <h1>Stellglied-Ansteuerung</h1>
    <p class="muted small">Zwei-Stufen-Sicherheit: Vorbereiten → prüfen → bestätigen. Nur mit aktiver OBD-Verbindung; Demo-Modus simuliert.</p>
    ${(p.profiles || []).map(a => `<div class="card"><div class="row">
      <div><b>${esc(a.name)}</b> <span class="pill info">${esc(a.ecu)}</span><br>
      <span class="muted small">${esc(a.beschreibung || '')} · Risiko: ${esc(a.risiko || '—')} · ${esc(a.voraussetzung || '')}</span></div>
      <span class="spacer"></span>
      ${a.befehle.map(c => `<button class="btn sm" onclick="actPrepare('${esc(a.id)}','${c}')">${c}</button>`).join('')}
    </div></div>`).join('')}
    <div id="act-result"></div>`;
  window.actPrepare = async (id, cmd) => {
    const r = await POST('/api/actuator/prepare', { actuator: id, command: cmd });
    if (!confirm(`${r.warnung}\n\nJetzt ausführen?`)) return;
    const res = await POST('/api/actuator/confirm', { token: r.confirm_token, confirmedBy: 'ui' });
    document.getElementById('act-result').innerHTML = `<pre class="json">${esc(JSON.stringify(res, null, 2))}</pre>`;
  };
};

VIEWS['/codierung'] = async (view) => {
  const p = await GET('/api/coding/profiles');
  const bk = await GET('/api/coding/backups');
  view.innerHTML = `
    <h1>Codierung & Bauteile</h1>
    <p class="muted small">Backup vor jedem Write (erzwungen). UDS-Write via openvci oder Demo-Simulation.</p>
    <div class="grid cols-2">
    ${(p.profiles || []).map(pr => `<div class="card"><h3>${esc(pr.id)} <span class="muted small">${esc(pr.ecu)} · ${esc(pr.hersteller || '')}</span></h3>
      ${(pr.parameter || []).map(par => `<div class="row" style="margin-bottom:8px">
        <div><b>${esc(par.key)}</b> <span class="muted small">${esc(par.typ)} · Standard: ${esc(par.default)}</span>${par.hinweis ? `<br><span class="muted small">${esc(par.hinweis)}</span>` : ''}</div>
        <span class="spacer"></span>
        <input class="cv" id="cv-${esc(pr.id)}-${esc(par.key)}" placeholder="${esc(par.werte?.join('/') || 'wert')}" style="max-width:140px">
        <button class="btn sm" onclick="codWrite('${esc(pr.ecu)}','${esc(par.key)}',document.getElementById('cv-${esc(pr.id)}-${esc(par.key)}').value)">schreiben</button>
      </div>`).join('')}</div>`).join('')}
    </div>
    <div class="card"><h3>Backups</h3>
      <button class="btn sm" onclick="codBackup()">Backup jetzt erstellen</button>
      <table><tbody>${(bk.backups || []).map(b => `<tr><td class="mono">${esc(b.checksum?.slice(0, 12) || '')}</td><td>${esc(b.ecu)} ${esc(b.label || '')}</td><td>${fmtD(b.ts)}</td><td class="num">${b.size_bytes} B</td></tr>`).join('') || '<tr><td class="muted">keine</td></tr>'}</tbody></table>
    </div><div id="cod-result"></div>`;
  window.codWrite = async (ecu, key, value) => {
    if (!value) { alert('Wert angeben'); return; }
    const r = await POST('/api/coding/write', { ecu, key, value });
    if (!confirm(`Codierung schreiben: ${ecu}/${key} = ${value}\n\nEs wird automatisch ein Backup angelegt. Fortfahren?`)) return;
    const res = await POST('/api/coding/confirm', { token: r.confirm_token });
    document.getElementById('cod-result').innerHTML = `<pre class="json">${esc(JSON.stringify(res, null, 2))}</pre>`;
  };
  window.codBackup = async () => { const r = await POST('/api/coding/backup', {}); document.getElementById('cod-result').innerHTML = `<pre class="json">${esc(JSON.stringify(r, null, 2))}</pre>`; };
};

VIEWS['/kennfeld'] = async (view) => {
  const p = await GET('/api/kennfeld/presets');
  const entries = Object.entries(p.presets || {});
  view.innerHTML = `
    <h1>Kennfeld-Optimierung</h1>
    <p class="muted small">Presets nach Betreibervorgabe — <b>Laufruhe und geringes Risiko immer an erster Stelle</b>. Guard-Bänder sind hart: ALARM = Rückfall auf Stock.</p>
    <div class="grid cols-2">
      ${entries.map(([k, v]) => `<div class="card"><h3>${esc(v.label)} <span class="pill ${v.risikoklasse <= 1 ? 'ok' : v.risikoklasse >= 4 ? 'err' : 'warn'}">Risiko ${v.risikoklasse}</span></h3>
        <p class="small">${esc(v.ziel || '')}</p><p class="muted small">${esc(v.beschreibung || '')}</p>
        <button class="btn primary sm" onclick="kfOptimize('${k}')">KI-Optimierung erzeugen</button></div>`).join('')}
    </div>
    <div class="card"><h3>Karten (aus DME-Auslesen/Flash-Dumps)</h3>
      <p class="muted small">Import: <span class="mono">POST /api/kennfeld/maps</span> — Auslesen über openvci (kennfeld scan-dump) oder MSQ-Referenzen (third_party/fff).</p>
    </div>
    <div id="kf-result"></div>`;
  window.kfOptimize = async (preset) => {
    const r = await POST('/api/kennfeld/optimize', { preset });
    document.getElementById('kf-result').innerHTML = `<h3>Vorschlag (${esc(preset)})</h3><pre class="json">${esc(JSON.stringify(r.vorschlag, null, 2).slice(0, 4000))}</pre>`;
  };
};

VIEWS['/teile'] = async (view) => {
  view.innerHTML = `
    <h1>Teile & Preise</h1>
    <div class="searchbar">
      <input id="tq" placeholder="Teilenummer / OE-Nummer / Name (z. B. HU 816/4 z oder 11427513249)">
      <button class="btn primary" id="t-go">Preise vergleichen (eBay)</button>
    </div>
    <div id="t-out" class="card" style="display:none"></div>
    <div class="card"><h3>Teil recherchieren (Worker)</h3>
      <div class="row"><input id="t-req" placeholder="z. B. Oelfilter BMW E91 325i N52">
      <button class="btn" onclick="partJob()">Job anlegen (part-research)</button></div>
      <div class="row" style="margin-top:8px"><input id="t-veh" type="number" placeholder="Fahrzeug-ID (optional)" style="max-width:180px">
      <button class="btn" onclick="priceJob()">Preis-Check-Job (price-check)</button></div>
    </div>
    <div class="card"><h3>Gespeicherte Teile</h3><div id="t-list"><span class="muted">lade…</span></div></div>
    <div class="card"><h3>Jobs</h3><div id="t-jobs"><span class="muted">lade…</span></div></div>`;
  const refresh = async () => {
    const [parts, jobs] = await Promise.all([GET('/api/parts'), GET('/api/jobs')]);
    document.getElementById('t-list').innerHTML = (parts.parts || []).map(p =>
      `<div class="timeline-item"><div><b>${esc(p.name)}</b> <span class="mono small">${esc(p.part_number)} / OE ${esc(p.oem_number || '—')}</span><br>
      ${(p.prices || []).slice(0, 3).map(pr => `<span class="pill info">${esc(pr.shop)}: ${pr.price} €</span>`).join(' ')}</div></div>`).join('') || '<span class="muted">keine</span>';
    document.getElementById('t-jobs').innerHTML = (jobs.jobs || []).slice(0, 10).map(j =>
      `<div class="timeline-item"><span class="when">${fmtD(j.created_at)}</span><div><b>${esc(j.type)}</b> <span class="pill ${j.status === 'done' ? 'ok' : j.status === 'failed' ? 'err' : 'warn'}">${j.status}</span> ${j.error ? `<span class="muted small">${esc(j.error.slice(0, 100))}</span>` : ''}</div></div>`).join('');
  };
  refresh(); setInterval(refresh, 8000);
  document.getElementById('t-go').onclick = async () => {
    const q = document.getElementById('tq').value.trim();
    if (!q) return;
    const out = document.getElementById('t-out'); out.style.display = ''; out.innerHTML = 'suche…';
    const r = await POST('/api/price-check', { query: q });
    out.innerHTML = `<h3>eBay-Preise</h3>` + ((r.ebay && !r.ebay.error) ? `<table><tbody>${r.ebay.map(e =>
      `<tr><td><a href="${esc(e.url)}" target="_blank" rel="noopener">${esc(e.title || e.titel || '')}</a><br><span class="muted small">${esc(e.shop || '')}</span></td>
       <td class="num mono"><b>${e.price ?? e.preis} €</b></td></tr>`).join('')}</tbody></table>` : `<pre class="json">${esc(JSON.stringify(r.ebay, null, 2).slice(0, 500))}</pre>`);
  };
  window.partJob = async () => { await POST('/api/jobs', { type: 'part-research', payload: { query: document.getElementById('t-req').value } }); refresh(); };
  window.priceJob = async () => { const v = document.getElementById('t-veh').value; await POST('/api/jobs', { type: 'price-check', payload: { part_number: document.getElementById('t-req').value || document.getElementById('tq').value, vehicleId: v ? +v : null } }); refresh(); };
};

VIEWS['/ki'] = async (view) => {
  const vehs = await GET('/api/vehicles');
  const dgs = await GET('/api/diagnoses');
  const qs = new URLSearchParams(location.hash.split('?')[1] || '');
  view.innerHTML = `
    <h1>KI-Diagnose</h1>
    <div class="card"><h3>Neue Diagnose (Worker-Job: Recherche + KI mit Wahrscheinlichkeiten)</h3>
      <div class="form-grid">
        <label>Fahrzeug</label><select id="k-veh">${(vehs.vehicles || []).map(v => `<option value="${v.id}">${esc(v.brand + ' ' + v.model)}</option>`).join('')}</select>
        <label>DTC-Codes (Komma)</label><input id="k-dtc" value="${esc(qs.get('code') || '')}" placeholder="P0171, P0420, 2A82">
        <label>Parameter/Freeze-Frame (JSON)</label><textarea id="k-par" rows="3" placeholder='{"rpm": 800, "lambda": 1.12, "oeltemp": 92}'>${''}</textarea>
        <label>Fehlerbeschreibung</label><input id="k-txt" placeholder="ruckelt kalt, Leerlauf schwankt …">
      </div>
      <div class="row" style="margin-top:12px"><button class="btn primary" id="k-go">Diagnose starten</button>
      <span class="muted small">Der Worker recherchiert Foren/Dokumente, ruft GLM-5.3 (Workers AI) und liefert Ursachen mit %-Wahrscheinlichkeiten + Begründung.</span></div>
    </div>
    <div id="k-out"></div>
    <div class="card"><h3>Frühere Diagnosen</h3>
      ${(dgs.diagnoses || []).map(d => `<div class="timeline-item"><span class="when">${fmtD(d.created_at)}</span>
        <div><a href="#/ki/${d.id}"><b>${esc(String(d.dtc_json || '').slice(0, 60))}</b></a> <span class="muted small">${esc(d.model || '')}</span></div></div>`).join('') || '<p class="muted">noch keine</p>'}
    </div>`;
  document.getElementById('k-go').onclick = async () => {
    const dtcs = document.getElementById('k-dtc').value.split(',').map(s => s.trim()).filter(Boolean).map(c => ({ code: c }));
    const veh = (vehs.vehicles || []).find(v => v.id === +document.getElementById('k-veh').value) || {};
    const payload = {
      vehicleId: veh.id || null,
      dtcs,
      vehicle: { brand: veh.brand, model: veh.model, variant: veh.variant, engine_code: veh.engine_code, km: veh.km_current, fuel: veh.fuel },
      params: (() => { try { return JSON.parse(document.getElementById('k-par').value || '{}'); } catch { return {}; } })(),
      beschreibung: document.getElementById('k-txt').value,
    };
    const job = await POST('/api/jobs', { type: 'ai-diagnose', payload, priority: 2 });
    document.getElementById('k-out').innerHTML = `<div class="card"><h3>Job #${job.id} läuft…</h3><p class="muted small">Worker recherchiert und rechnet — Ergebnis erscheint unter „Frühere Diagnosen".</p></div>`;
  };
};

VIEWS['/wissen'] = async (view) => {
  view.innerHTML = `
    <h1>Wissensdatenbank</h1>
    <div class="grid cols-2">
      <div class="card"><h3>HSN/TSN-Suche (KBA)</h3>
        <div class="searchbar"><input id="kba-hsn" placeholder="HSN z. B. 0001" style="max-width:120px"><input id="kba-tsn" placeholder="TSN z. B. ALL"><button class="btn primary" id="kba-go">suchen</button></div>
        <div id="kba-out"></div>
      </div>
      <div class="card"><h3>VIN-Decoding (lokal + NHTSA vPIC)</h3>
        <div class="searchbar"><input id="vin-in" placeholder="17-stellige VIN"><button class="btn primary" id="vin-go">decoden</button></div>
        <div id="vin-out"></div>
        <button class="btn sm" id="rec-go" style="margin-top:8px">Rückrufe (NHTSA) prüfen</button>
      </div>
      <div class="card"><h3>Ölfinder (Liqui-Moly-Prinzip)</h3>
        <div class="searchbar"><input id="oe-brand" placeholder="Marke" style="max-width:140px"><input id="oe-model" placeholder="Modell"><input id="oe-eng" placeholder="Motorcode" style="max-width:130px"><button class="btn primary" id="oe-go">finden</button></div>
        <div id="oe-out"></div>
      </div>
      <div class="card"><h3>DTC-Lookup</h3>
        <div class="searchbar"><input id="dtc-in" placeholder="P0171, 2A82 …" style="max-width:160px"><button class="btn primary" id="dtc-go">nachschlagen</button></div>
        <div id="dtc-out"></div>
      </div>
      <div class="card"><h3>Abgas-Solldaten (AU-Grenzwerte)</h3>
        <div class="searchbar">
          <select id="ab-fuel" style="max-width:130px"><option value="benzin">Benzin</option><option value="diesel">Diesel</option></select>
          <input id="ab-ez" type="date" title="Erstzulassung">
          <input id="ab-euro" placeholder="z. B. euro6 (optional)" style="max-width:180px">
          <button class="btn primary" id="ab-go">Grenzwerte</button>
        </div>
        <div id="ab-out"></div>
      </div>
    </div>
    <div class="card"><h3>Volltextsuche (Reparatur-/Wissens-Dokumente)</h3>
      <div class="searchbar"><input id="ws-q" placeholder="Suchbegriff… (z. B. VANOS, Steuerkette)"><button class="btn primary" id="ws-go">suchen</button></div>
      <div id="ws-out"></div>
    </div>`;
  document.getElementById('kba-go').onclick = async () => {
    const hsn = document.getElementById('kba-hsn').value, tsn = document.getElementById('kba-tsn').value;
    const r = hsn ? await GET(`/api/kba?hsn=${encodeURIComponent(hsn)}&tsn=${encodeURIComponent(tsn)}`) : await GET('/api/kba');
    document.getElementById('kba-out').innerHTML = (r.entry ? `<pre class="json">${esc(JSON.stringify(r.entry, null, 2))}</pre>` : `<table><tbody>${(r.entries || []).slice(0, 8).map(e => `<tr><td class="mono">${esc(e.hsn)}/${esc(e.tsn)}</td><td><b>${esc(e.brand)} ${esc(e.model)}</b><br><span class="muted small">${esc(e.variant || '')}</span></td></tr>`).join('')}</tbody></table>`);
  };
  document.getElementById('vin-go').onclick = async () => {
    const r = await POST('/api/vin/decode', { vin: document.getElementById('vin-in').value });
    document.getElementById('vin-out').innerHTML = `<pre class="json">${esc(JSON.stringify(r, null, 2))}</pre>`;
  };
  document.getElementById('rec-go').onclick = async () => {
    const vin = document.getElementById('vin-in').value.trim();
    const r = await GET(`/api/vin/recalls?vin=${encodeURIComponent(vin)}`);
    document.getElementById('vin-out').innerHTML = `<h3>Rückrufe</h3>` + ((r.recalls || []).map(x => `<div class="timeline-item"><div><b>${esc(x.nhtsa_id || '')}</b> ${esc(x.component || '')}<br><span class="muted small">${esc(x.summary || '')}</span></div></div>`).join('') || '<p class="muted">keine bekannt</p>');
  };
  document.getElementById('oe-go').onclick = async () => {
    const q = `brand=${encodeURIComponent(document.getElementById('oe-brand').value)}&model=${encodeURIComponent(document.getElementById('oe-model').value)}&engine=${encodeURIComponent(document.getElementById('oe-eng').value)}`;
    const r = await GET('/api/oelfinder?' + q);
    const o = r.oel || {};
    document.getElementById('oe-out').innerHTML = `
      ${r.fahrzeug ? `<p class="small"><b>${esc(r.fahrzeug.brand)} ${esc(r.fahrzeug.model)}</b> — ${esc(r.fahrzeug.engine_code || '')}</p>` : ''}
      <table><tbody>
        <tr><td>Ölmenge</td><td class="num mono">${o.fuellmengen?.motoroel?.mit_filter ?? '—'} L</td></tr>
        <tr><td>Viskosität</td><td>${esc(o.viskositaeten?.join(', ') || '—')}</td></tr>
        <tr><td>Freigaben</td><td>${(o.freigaben || []).map(f => `<span class="pill info">${esc(f)}</span>`).join(' ') || '—'}</td></tr>
        <tr><td>Getriebe</td><td class="small">${esc(o.fuellmengen?.getriebe?.art || '—')} — ${esc(o.fuellmengen?.getriebe?.menge || '')}</td></tr>
        <tr><td>Kältemittel</td><td class="small">${esc(o.fuellmengen?.kaeltemittel?.typ || '—')} ${esc(o.fuellmengen?.kaeltemittel?.gramm || '')} g / Öl ${esc(o.fuellmengen?.kaeltemittel?.kompressoroel_ml || '')} ml</td></tr>
      </tbody></table>
      <h3>Passende Produkte</h3>
      ${(o.produkte || []).map(p => `<div class="timeline-item"><div><b>${esc(p.marke)} ${esc(p.name)}</b><br><span class="mono small">Art. ${esc(p.artikelnummer)}</span> ${p.freigaben?.map(f => `<span class="pill info">${esc(f)}</span>`).join(' ')}</div></div>`).join('') || `<p class="muted small">${esc(o.hinweis || '—')}</p>`}`;
  };
  document.getElementById('ab-go').onclick = async () => {
    const fuel = document.getElementById('ab-fuel').value;
    const ez = document.getElementById('ab-ez').value;
    const euro = document.getElementById('ab-euro').value;
    const r = await GET(`/api/abgas?fuel=${fuel}&first_reg=${ez}&euro=${encodeURIComponent(euro)}`);
    const a = r.anwendbar;
    document.getElementById('ab-out').innerHTML = a
      ? `<div class="timeline-item"><div><b>${esc(a.bedingung)}</b><br><span class="mono small">${esc(JSON.stringify(Object.fromEntries(Object.entries(a).filter(([k]) => k !== 'bedingung' && k !== 'hinweis'))))}</span>${a.hinweis ? `<br><span class="muted small">${esc(a.hinweis)}</span>` : ''}<br><span class="muted small">Prüfung: ${esc(r.pruefumfang || '')}</span></div></div>`
      : '<p class="muted small">Angaben unvollständig — Trefferschärfe erhöhen.</p>';
  };
  document.getElementById('dtc-go').onclick = async () => {
    const r = await GET(`/api/dtc/${encodeURIComponent(document.getElementById('dtc-in').value.trim())}`);
    document.getElementById('dtc-out').innerHTML = `<pre class="json">${esc(JSON.stringify(r, null, 2))}</pre>`;
  };
  document.getElementById('ws-go').onclick = async () => {
    const r = await GET(`/api/knowledge/search?q=${encodeURIComponent(document.getElementById('ws-q').value)}`);
    document.getElementById('ws-out').innerHTML = (r.results || []).map(x =>
      `<div class="timeline-item"><div><b>${esc(x.title)}</b> <span class="pill info">${esc(x.category)}</span><br><span class="muted small">${esc(x.excerpt || '')}</span></div></div>`).join('') || '<p class="muted">nichts gefunden</p>';
  };
};

// ---------- Systeme & SIS (nach ESI[tronic]/mega macs-Vorbild) ----------
VIEWS['/systeme'] = async (view) => {
  const s = await GET('/api/systems');
  const g = s.gruppen || {};
  const obd = await GET('/api/obd/status');
  view.innerHTML = `
    <h1>Systeme <span class="pill ${obd.connected ? 'ok' : 'info'}">${obd.connected ? 'OBD verbunden' : 'kein Dongle'}</span></h1>
    <p class="muted small">System-Baum nach Werkstatt-Systematik (Motor → Getriebe → Fahrwerk → Karosserie → Infotainment). Grundlage: openvci ECU-Datenbank + Live-ECU-Scan.</p>
    ${Object.entries(g).map(([sys, list]) => `
      <div class="card"><h3>${esc(sys)}</h3>
      ${(Array.isArray(list) ? list : []).map(e => `<div class="timeline-item"><div>
        <b>${esc(e.name || e)}</b>${e.protokoll ? ` <span class="pill info">${esc(e.protokoll)}</span>` : ''}
        ${e.adresse ? `<span class="mono small"> ${esc(e.adresse)}</span>` : ''}
        ${e.hersteller ? `<br><span class="muted small">${esc(e.hersteller)}</span>` : ''}
      </div></div>`).join('')}</div>`).join('')}
    <div class="card"><h3>Live ECU-Scan</h3>
      <p class="muted small">Mit verbundener Diagnose („Diagnose"-Ansicht) werden die antwortenden Steuergeräte im Fahrzeug-Detail unter „Diagnose → VIN & km lesen" erkannt (UDS 0x7E0–0x7E7).</p>
    </div>`;
};

VIEWS['/sis'] = async (view, arg) => {
  if (arg) return sisRun(view, +arg);
  const vehs = await GET('/api/vehicles');
  const procs = await GET('/api/sis/procedures');
  view.innerHTML = `
    <h1>Geführte Fehlersuche <span class="pill info">SIS-Prinzip</span></h1>
    <p class="muted small">Prüfpfade mit Sollwerten, Messpunkten und Entscheidungsbaum — nach dem Vorbild von ESI[tronic] SIS und mega macs SI-Check. Pfade werden aus Wissen + Recherche von der KI erzeugt (gekennzeichnet) und können kuratiert werden.</p>
    <div class="card"><h3>Neuen Prüfpfad starten</h3>
      <div class="form-grid">
        <label>Fahrzeug</label><select id="sis-veh"><option value="">— keins —</option>${(vehs.vehicles || []).map(v => `<option value="${v.id}">${esc(v.brand + ' ' + v.model + ' (' + (v.license_plate || v.id) + ')')}</option>`).join('')}</select>
        <label>System</label><select id="sis-sys"><option>Motor</option><option>Getriebe</option><option>Fahrwerk/ABS</option><option>Karosserie/Komfort</option><option>Infotainment</option><option>Klima</option></select>
        <label>Einstieg</label><select id="sis-ein"><option value="dtc">Fehlercode</option><option value="symptom">Symptom</option><option value="wartung">Wartungsaufgabe</option></select>
        <label>Beschreibung / Code</label><input id="sis-txt" placeholder="z. B. P0171 oder ruckelt kalt im Leerlauf">
      </div>
      <div class="row" style="margin-top:12px"><button class="btn primary" id="sis-go">Prüfpfad generieren (KI)</button></div>
    </div>
    <div class="card"><h3>Frühere Pfade</h3>
      ${(procs.procedures || []).map(p => `<div class="timeline-item"><span class="when">${fmtD(p.created_at)}</span>
      <div><a href="#/sis/${p.id}"><b>${esc(p.einstieg_text || '')}</b></a> <span class="pill ${p.status === 'abgeschlossen' ? 'ok' : 'warn'}">${esc(p.status)}</span><br>
      <span class="muted small">${esc(p.vehicle_desc || '')} · ${esc(p.system || '')} · Quelle: ${esc(p.quelle)}</span></div></div>`).join('') || '<p class="muted">noch keine</p>'}
    </div>`;
  document.getElementById('sis-go').onclick = async () => {
    const btn = document.getElementById('sis-go'); btn.disabled = true; btn.textContent = 'generiert…';
    const r = await POST('/api/sis/start', {
      vehicleId: document.getElementById('sis-veh').value || null,
      system: document.getElementById('sis-sys').value,
      einstieg: document.getElementById('sis-ein').value,
      einstieg_text: document.getElementById('sis-txt').value,
    });
    location.hash = `#/sis/${r.id}`;
  };
};

async function sisRun(view, id) {
  const d = await GET(`/api/sis/procedures/${id}`);
  const p = d.prozedur;
  view.innerHTML = `
    <div class="row"><h1 style="margin:0">${esc(p.einstieg_text || '')}</h1><span class="spacer"></span><a class="btn sm" href="#/sis">← Liste</a></div>
    <p class="muted small">${esc(p.vehicle_desc || '')} · ${esc(p.system || '')} · Quelle: ${esc(p.quelle)} · Status: ${esc(p.status)}</p>
    ${(d.schritte || []).map(s => `
    <div class="card" id="step-${s.id}">
      <h3>Schritt ${s.nr} ${s.ts_done ? `<span class="pill ${s.entscheidung === 'ok' ? 'ok' : 'warn'}">${s.entscheidung}</span>` : ''}</h3>
      <p>${esc(s.text || '')}</p>
      <table><tbody>
        ${s.messpunkt ? `<tr><td>Messpunkt</td><td>${esc(s.messpunkt)}</td></tr>` : ''}
        ${s.sollwert ? `<tr><td>Sollwert</td><td class="mono">${esc(s.sollwert)}</td></tr>` : ''}
        ${s.pruefmittel ? `<tr><td>Prüfmittel</td><td>${esc(s.pruefmittel)}</td></tr>` : ''}
        ${s.istwert ? `<tr><td>Istwert</td><td class="mono">${esc(s.istwert)}</td></tr>` : ''}
      </tbody></table>
      ${s.ts_done ? '' : `<div class="row" style="margin-top:10px">
        <input id="ist-${s.id}" placeholder="Istwert eintragen" style="max-width:220px">
        <button class="btn sm ok" onclick="sisStep(${s.id},'ok')">Sollwert erfüllt → weiter</button>
        <button class="btn sm danger" onclick="sisStep(${s.id},'abweichend')">Abweichung → Verzweigung</button>
      </div>`}
    </div>`).join('')}
    <div class="card"><h3>Abschluss</h3>
      <textarea id="sis-erg" rows="3" placeholder="Ursache + durchgeführte Maßnahmen">${esc(p.ergebnis || '')}</textarea>
      <div class="row" style="margin-top:8px"><button class="btn primary" onclick="sisFinish(${id})">Diagnose abschließen (ins Journal)</button></div>
    </div>
    <div id="sis-next"></div>`;
  window.sisStep = async (sid, ent) => {
    const ist = document.getElementById('ist-' + sid)?.value || '';
    const r = await POST(`/api/sis/step/${sid}/result`, { istwert: ist, entscheidung: ent });
    document.getElementById('sis-next').innerHTML = r.hinweis ? `<div class="card"><b>Verzweigung:</b> ${esc(r.hinweis)}</div>` : '';
    if (r.fertig) { alert('Pfad beendet: ' + (r.abschluss?.ursache || '')); sisRun(document.getElementById('view'), id); return; }
    if (r.next) location.hash = `#/sis/${id}`; render();
  };
  window.sisFinish = async (pid) => {
    await POST(`/api/sis/procedures/${pid}/finish`, { ergebnis: document.getElementById('sis-erg').value });
    render();
  };
}

VIEWS['/checkliste'] = async (view, arg) => {
  const vehs = await GET('/api/vehicles');
  const vid = arg || (vehs.vehicles?.[0]?.id);
  if (!vid) { view.innerHTML = '<h1>Service-Checklisten</h1><p class="muted">Zuerst Fahrzeug anlegen.</p>'; return; }
  const cl = await GET(`/api/service/${vid}/checklist`);
  const state = { positions: [] };
  view.innerHTML = `
    <div class="row no-print"><h1 style="margin:0">Service-Checkliste</h1>
      <select id="cl-veh" onchange="nav('#/checkliste/'+this.value)">
        ${(vehs.vehicles || []).map(v => `<option value="${v.id}" ${+v.id === +vid ? 'selected' : ''}>${esc(v.brand + ' ' + v.model + ' (' + (v.license_plate || v.id) + ')')}</option>`).join('')}
      </select>
      <span class="spacer"></span>
      <button class="btn" onclick="window.print()">🖨 drucken</button>
      <button class="btn primary" id="cl-finish">Abschließen & ins Journal</button>
    </div>
    <div class="print-sheet card" style="max-width:860px">
      <div style="display:flex;justify-content:space-between;align-items:baseline">
        <h2 style="margin:0">Service-Checkliste — ${esc(cl.fahrzeug.brand)} ${esc(cl.fahrzeug.model)} ${esc(cl.fahrzeug.variant || '')}</h2>
        <span class="mono small">${fmtD(cl.erstellt)}</span>
      </div>
      <p class="small muted">Motor: ${esc(cl.fahrzeug.engine_code || '—')} · VIN: ${esc(cl.fahrzeug.vin || '—')} · km-Stand: <b>${km(cl.fahrzeug.km)}</b></p>
      ${cl.abschnitte.map((a, ai) => `
        <h3 style="margin-top:14px">${esc(a.titel)}</h3>
        ${a.werkstatt_hinweis ? `<p class="small" style="background:var(--bg3);padding:6px 10px;border-radius:6px">${esc(a.werkstatt_hinweis)}</p>` : ''}
        <table><tbody>
        ${a.positionen.map((p, pi) => `<tr><td style="width:32px"><input type="checkbox" data-ai="${ai}" data-pi="${pi}" style="width:18px;height:18px" onchange="clToggle(${ai},${pi},this.checked)"></td>
          <td><b>${esc(p.text)}</b>${p.hinweis ? `<br><span class="muted small">↳ ${esc(p.hinweis)}</span>` : ''}
          ${p.teile ? `<br><span class="small mono">${esc(p.teile)}</span>` : ''}</td>
          <td class="num small mono" style="width:220px">${esc(p.sollwert || '')}</td></tr>`).join('')}
        </tbody></table>`).join('')}
      <div style="margin-top:18px" class="small">
        <b>Stempel/Unterschrift:</b> ______________________ &nbsp;&nbsp; <b>Arbeitszeit:</b> ______ min &nbsp;&nbsp; <b>Teile/Öl:</b> ______________________
      </div>
    </div>`;
  cl.abschnitte.forEach((a) => a.positionen.forEach((p) => state.positions.push({ ...p, erledigt: false })));
  window.clToggle = (ai, pi, done) => {
    const a = cl.abschnitte[ai]; const p = a.positionen[pi];
    const idx = state.positions.findIndex((x) => x.text === p.text);
    if (idx >= 0) state.positions[idx].erledigt = done;
  };
  document.getElementById('cl-finish').onclick = async () => {
    const doneCount = state.positions.filter((p) => p.erledigt).length;
    const labor = prompt(`Abschließen: ${doneCount}/${state.positions.length} erledigt.\nArbeitszeit in Minuten (leer = egal):`, '');
    await POST(`/api/service/${vid}/checklist/done`, {
      title: `Service-Checkliste (${doneCount}/${state.positions.length})`,
      positionen: state.positions,
      labor_min: labor ? +labor : null,
      performed_by: 'user',
    });
    alert('Ins Arbeitsjournal dokumentiert ✓');
  };
  (async () => { const sel = document.getElementById('cl-veh'); if (sel) sel.value = String(vid); })();
};

// ---------- Diagnose-Daten (CAN-Matrizen, ODX, Routinen, Konflikte) ----------
VIEWS['/diagdaten'] = async (view) => {
  const [brands, routines, odx] = await Promise.all([
    GET('/api/diagdata/brands'), GET('/api/diagdata/routines'), GET('/api/diagdata/odx')]);
  const br = brands.brands || [];
  const totalMsgs = br.reduce((a, b) => a + (+b.msgs || 0), 0);
  view.innerHTML = `
    <h1>Diagnose-Daten <span class="pill info">Fahrbetriebsbusse</span></h1>
    <div class="kpi-row">
      <div class="kpi accent"><div class="v">${br.length}</div><div class="l">Marken (DBC)</div></div>
      <div class="kpi"><div class="v">${totalMsgs.toLocaleString('de-DE')}</div><div class="l">Botschaften</div></div>
      <div class="kpi"><div class="v">${(routines.routines || []).length}</div><div class="l">Grundeinstell-Routinen</div></div>
      <div class="kpi ${(odx.conflicts || []).length ? 'warn' : ''}"><div class="v">${(odx.conflicts || []).length}</div><div class="l">Adresskonflikte</div></div>
    </div>
    <div class="card"><h3>CAN-Matrix (opendbc)</h3>
      <div class="searchbar">
        <select id="dd-brand" style="max-width:190px"><option value="">— Marke —</option>
          ${br.map((b) => `<option value="${esc(b.brand)}">${esc(b.brand)} (${b.msgs})</option>`).join('')}</select>
        <input id="dd-q" placeholder="Botschaft / ID / Sender suchen…">
        <button class="btn primary" id="dd-go">laden</button>
      </div>
      <div class="table-scroll"><table><thead><tr><th>ID</th><th>Botschaft</th><th>Sender</th><th>Signale</th></tr></thead>
        <tbody id="dd-msgs"></tbody></table></div>
      <div id="dd-sig"></div>
    </div>
    <div class="card"><h3>Grundeinstell-Routinen</h3>
      <p class="muted small">Klassen, keine Modelltabelle — RID und Vorbedingungen sind herstellerspezifisch (ODX / Herstellersoftware).</p>
      ${(routines.routines || []).map((r) => `<div class="diag-item">
        <div class="diag-head"><b>${esc(r.routine || r.title)}</b> <span class="pill info">${esc(r.uds_service || '')}</span>
          ${r.security_access ? `<span class="pill warn">Sec: ${esc(r.security_access)}</span>` : ''}</div>
        <span class="small"><b>Kennung:</b> ${esc(r.identifier || '—')} · <b>Dauer:</b> ${esc(r.duration || '—')}</span><br>
        <span class="muted small">${esc(r.preconditions || '')}${r.notes ? ' — ' + esc(r.notes) : ''}</span>
      </div>`).join('')}
    </div>
    <div class="card"><h3>ODX &amp; Adressen ${odx.counts?.services ? `<span class="pill info">${odx.counts.services} Services · ${odx.counts.dids} DIDs</span>` : ''}</h3>
      <p class="muted small">Derzeit Schemaübung an somersault.pdx — echte PDXs (ODIS/ISTA/psdzdata) fließen über den Extraktor ein.</p>
      ${(odx.ecus || []).length ? `<div class="table-scroll"><table>
        <thead><tr><th>ECU</th><th>Typ</th><th>Request</th><th>Response</th><th>PDX</th></tr></thead><tbody>
        ${odx.ecus.map((e) => `<tr><td><b>${esc(e.ecu)}</b></td><td class="mono small">${esc(e.layer_type)}</td>
          <td class="mono">${esc(e.recv_id_hex || '—')}</td><td class="mono">${esc(e.send_id_hex || '—')}</td>
          <td class="small muted">${esc(e.source_pdx)}</td></tr>`).join('')}</tbody></table></div>` : '<p class="muted">keine ODX-Daten</p>'}
      ${(odx.conflicts || []).length ? `<h3>Adresskonflikte</h3>
        ${odx.conflicts.map((c) => `<div class="timeline-item"><span class="when">${esc(c.art)}</span>
          <div><b>${esc(c.ecu)}</b> <span class="mono">${esc(c.diag_id_hex)}</span> kollidiert mit
          <b>${esc(c.dbc_brand)}</b> <span class="mono">${esc(c.dbc_msg_id_hex)}</span> ${esc(c.dbc_msg_name || '')}
          <span class="muted small">(${esc(c.dbc_source_file)})</span></div></div>`).join('')}` : ''}
    </div>`;
  const loadMsgs = async () => {
    const brand = document.getElementById('dd-brand').value;
    const q = document.getElementById('dd-q').value;
    const r = await GET(`/api/diagdata/messages?brand=${encodeURIComponent(brand)}&q=${encodeURIComponent(q)}&limit=200`);
    document.getElementById('dd-msgs').innerHTML = (r.messages || []).map((m) => `
      <tr data-brand="${esc(m.brand)}" data-id="${esc(m.can_id_hex)}" data-file="${esc(m.source_file)}" onclick="ddSignals(this)">
        <td class="mono">${esc(m.can_id_hex)}</td>
        <td><b>${esc(m.message)}</b><br><span class="muted small">${esc(m.source_file)} · DLC ${esc(m.dlc)}</span></td>
        <td class="mono small">${esc(m.sender)}</td><td class="num">${m.signals}</td>
      </tr>`).join('') || '<tr><td colspan="4" class="muted">nichts gefunden</td></tr>';
  };
  window.ddSignals = async (tr) => {
    const r = await GET(`/api/diagdata/signals?brand=${encodeURIComponent(tr.dataset.brand)}&msg_id=${encodeURIComponent(tr.dataset.id)}&file=${encodeURIComponent(tr.dataset.file)}`);
    document.getElementById('dd-sig').innerHTML = `<h3>Signale ${esc(tr.dataset.id)} — ${(r.signals || []).length}</h3>
      <div class="table-scroll"><table><thead><tr><th>Signal</th><th>Bit</th><th>Länge</th><th>Skalierung</th><th>Einheit</th><th>Rolle</th></tr></thead><tbody>
      ${(r.signals || []).map((s) => `<tr><td><b>${esc(s.signal_name)}</b><br><span class="muted small">${esc(s.receivers || '')}</span></td>
        <td class="mono num">${esc(s.start_bit)}</td><td class="mono num">${esc(s.length_bits)}</td>
        <td class="mono small">${esc(s.factor || '1')}·x+${esc(s.offset_value || '0')}</td>
        <td class="mono">${esc(s.unit || '')}</td>
        <td>${s.role ? `<span class="pill ${s.role === 'checksum' ? 'err' : 'warn'}">${esc(s.role)}</span>` : ''}</td></tr>`).join('')}
      </tbody></table></div>`;
  };
  document.getElementById('dd-go').onclick = loadMsgs;
  document.getElementById('dd-q').onkeydown = (e) => { if (e.key === 'Enter') loadMsgs(); };
  if (br.length) { document.getElementById('dd-brand').value = br[0].brand; loadMsgs(); }
};

VIEWS['/menue'] = async (view) => {
  view.innerHTML = `
    <h1>Menü</h1>
    <div class="tiles">
      ${[
        ['#/checkliste', '✅', 'Checklisten', 'Service-Checks, druckbar'],
        ['#/sis', '🧭', 'Geführte Suche', 'SIS-Prüfpfade mit Sollwerten'],
        ['#/diagdaten', '🗄', 'Diagnose-Daten', 'CAN-Matrizen, ODX, Routinen'],
        ['#/systeme', '🏗', 'Systeme', 'ECU-Baum nach Systematik'],
        ['#/live', '📈', 'Live', 'Messwerte als Gauges'],
        ['#/stellglieder', '⚡', 'Stellglieder', 'Confirm-Flow aktiv'],
        ['#/codierung', '🧩', 'Codierung', 'Writes mit Backup'],
        ['#/kennfeld', '🗺', 'Kennfeld', 'Presets & Karten'],
        ['#/teile', '📦', 'Teile & Preise', 'eBay-Vergleich, Recherche'],
        ['#/ki', '🧠', 'KI-Diagnose', 'Wahrscheinlichkeiten + Prüfschritte'],
        ['#/einstellungen', '⚙', 'Einstellungen', 'Key, Quellen, Dongle'],
      ].map(([h, i, t, d]) => `<a class="tile" href="${h}"><span class="ti">${i}</span><span class="tl">${t}</span><span class="td">${d}</span></a>`).join('')}
    </div>`;
};

// ---------- Foto-Import (Vision) ----------
VIEWS['/foto'] = async (view) => {
  view.innerHTML = `
    <h1>Foto-Import <span class="pill info">Vision</span></h1>
    <p class="muted small">TÜV-Protokoll, Fahrzeugschein (ZB1), Fahrzeugbrief (ZB2) oder Foto aufnehmen/hochladen — die KI extrahiert alle Daten, legt das Fahrzeug mit Halter an und füllt die Historie (km, Mängel, AU-Werte).</p>
    <div class="card">
      <div class="form-grid">
        <label>Dokumenttyp</label>
        <select id="vi-type">
          <option value="schein">Fahrzeugschein (ZB1)</option>
          <option value="brief">Fahrzeugbrief (ZB2)</option>
          <option value="tuev">TÜV/HU-Protokoll</option>
          <option value="auto">Automatisch / Sonstiges</option>
        </select>
      </div>
      <label style="margin-top:14px">Foto (Kamera oder Datei)</label>
      <input type="file" id="vi-file" accept="image/*" capture="environment" style="padding:6px">
      <div class="row" style="margin-top:10px">
        <button class="btn primary" id="vi-go" disabled>Analysieren & anlegen</button>
        <span id="vi-hint" class="muted small">Bild auswählen…</span>
      </div>
      <div id="vi-preview" style="margin-top:12px"></div>
    </div>
    <div id="vi-result"></div>`;
  let b64 = null;
  const fileInput = document.getElementById('vi-file');
  const goBtn = document.getElementById('vi-go');
  fileInput.onchange = () => {
    const f = fileInput.files?.[0];
    if (!f) return;
    const rd = new FileReader();
    rd.onload = () => {
      b64 = rd.result; // data-URI
      goBtn.disabled = false;
      document.getElementById('vi-hint').textContent = f.name + ' (' + Math.round(f.size / 1024) + ' KB)';
      document.getElementById('vi-preview').innerHTML = '<img src="' + b64 + '" style="max-width:280px;border-radius:8px;border:1px solid var(--line)">';
    };
    rd.readAsDataURL(f);
  };
  goBtn.onclick = async () => {
    if (!b64) return;
    goBtn.disabled = true; goBtn.textContent = 'KI analysiert…';
    try {
      // Groesse begrenzen: >2 MB herunterskalieren
      const img = new Image();
      img.onload = async () => {
        let out = b64;
        if (b64.length > 2.2 * 1024 * 1024) {
          const c = document.createElement('canvas');
          const scale = Math.min(1, 1600 / Math.max(img.width, img.height));
          c.width = Math.round(img.width * scale); c.height = Math.round(img.height * scale);
          c.getContext('2d').drawImage(img, 0, 0, c.width, c.height);
          out = c.toDataURL('image/jpeg', 0.85);
        }
        const r = await POST('/api/vision/import', { image_b64: out, doc_type: document.getElementById('vi-type').value });
        document.getElementById('vi-result').innerHTML = `
          <div class="card"><h3>Extraktion</h3><pre class="json">${esc(JSON.stringify(r.extraktion, null, 2).slice(0, 2200))}</pre>
          ${r.angelegt ? `<h3>Angelegt</h3><p>Fahrzeug-ID <b>${r.angelegt.vid}</b> ${r.angelegt.vorhanden ? '(existierte bereits — TÜV-Daten ergänzt)' : ''} ${r.angelegt.ownerId ? '· Halter-ID ' + r.angelegt.ownerId : ''} — <a href="#/fahrzeuge/${r.angelegt.vid}">öffnen</a></p>` : '<p class="muted small">Kein Fahrzeug angelegt (keine Fahrzeugdaten erkannt)</p>'}</div>`;
      };
      img.src = b64;
    } catch (e) {
      document.getElementById('vi-result').innerHTML = '<div class="card"><h3>Fehler</h3><p class="mono">' + esc(e.message) + '</p></div>';
    }
    goBtn.disabled = false; goBtn.textContent = 'Analysieren & anlegen';
  };
};

VIEWS['/einstellungen'] = async (view) => {
  view.innerHTML = `
    <h1>Einstellungen</h1>
    <div class="card"><h3>Zugang</h3>
      <p class="small muted">Offener Zugang ohne Login. Die App ist über Cloudflare Access bzw. das LAN geschützt. Optional lässt sich ein UI-Key (<code>X-KFZ-Key</code>) für Skripte hinterlegen.</p>
      <div class="row"><input id="set-key" value="${esc(API_KEY)}" style="max-width:340px" placeholder="UI-Key für Skripte (optional)"><button class="btn primary sm" onclick="localStorage.setItem('kfz_key',document.getElementById('set-key').value);location.reload()">speichern</button></div>
    </div>
    <div class="card"><h3>Datenquellen & Integrationen</h3>
      <p class="small muted">NHTSA vPIC (aktiv) · KBA (kuratiert + Import) · vehiclesdb (Import) · OBDex/Wal33D (Import) · eBay Browse API (Key in kfz.env) · Tavily/Brave/Google CSE (optional) · FabuCar.AI (Anfrage versendet) · openvci (lokal, third_party/fff)</p>
      <p class="small"><a href="/docs/API-INTEGRATIONEN.md">Vollständige API-Integrationen-Übersicht</a> · <a href="/docs/DATENQUELLEN.md">Datenquellen-Nachweis</a></p>
    </div>
    <div class="card"><h3>Dongle</h3>
      <p class="small muted">AUTOGEN WiFi-ELM327: ins Fahrzeug, WLAN „AUTOGEN" verbinden, dann Transport „WiFi" in der Diagnose. Für Deep-Diagnose/Codierung: openvci (J2534/DoIP/UDS) auf rpi8g.</p>
    </div>`;
};

// ---------- Jarvis-Panel ----------
function toggleJarvis(show) {
  const p = document.getElementById('jarvis-panel');
  p.hidden = !show;
  if (show) document.getElementById('jarvis-input').focus();
}
document.getElementById('jarvis-toggle').onclick = () => toggleJarvis(document.getElementById('jarvis-panel').hidden);
document.getElementById('jarvis-form').onsubmit = async (e) => {
  e.preventDefault();
  const inp = document.getElementById('jarvis-input');
  const log = document.getElementById('jarvis-log');
  const text = inp.value.trim();
  if (!text) return;
  inp.value = '';
  log.appendChild(el(`<div class="msg me">Du: ${esc(text)}</div>`));
  log.scrollTop = log.scrollHeight;
  const m = el('<div class="msg jarvis">Jarvis denkt…</div>');
  log.appendChild(m); log.scrollTop = log.scrollHeight;
  try {
    const r = await POST('/api/jarvis/chat', { text });
    m.textContent = 'Jarvis: ' + (r.say || r.text || r.reply || JSON.stringify(r).slice(0, 400));
  } catch (err) { m.textContent = 'Jarvis: Fehler — ' + err.message; }
  log.scrollTop = log.scrollHeight;
};

// ---------- Start (kein Login-Overlay) ----------
route.wsMsg = (m) => { if (m.type === 'live') { /* Live-View registriert sich selbst */ } };

function startApp() {
  wsConnect();
  healthTick();
  render();
}

startApp();
