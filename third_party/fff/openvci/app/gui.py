"""FuckingFastFranco GUI – Live-OBD-Daten + 3D-Kennfeld-Frisierer.

Lokaler Webserver (stdlib, keine Abhängigkeiten), Browser auf
http://127.0.0.1:8181 öffnen:

    openvci gui --sim                                 # mit Simulator
    openvci gui --backend tcp://192.168.0.10:35000    # echter Adapter
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .. import WORKER_NAME
from ..backend import DEFAULT_URL, VciError
from ..backend.elm327 import connect
from ..kennfeld.advisor import Advisor, Analyzer
from ..kennfeld.manager import KennfeldManager
from ..proto import obd2
from ..proto.uds import UdsClient
from ..util import log, setup_logging

HISTORY = 240  # Punkte je Live-Kanal

#: Live-PIDs: (pid, Anzeigename, kurz)
WANTED_PIDS = [
    (0x0C, "Drehzahl", "rpm"),
    (0x0D, "Geschwindigkeit", "km/h"),
    (0x05, "Kühlmittel", "°C"),
    (0x04, "Motorlast", "%"),
    (0x11, "Drosselklappe", "%"),
    (0x10, "Luftmasse (MAF)", "g/s"),
    (0x0F, "Ansaugluft", "°C"),
    (0x5C, "Öltemperatur", "°C"),
    (0x46, "Außentemperatur", "°C"),
]


class LivePoller(threading.Thread):
    """Hält die Verbindung zum Adapter und befüllt die Live-Daten."""

    def __init__(self, backend_url: str) -> None:
        super().__init__(daemon=True, name=f"{WORKER_NAME}-poller")
        self.backend_url = backend_url
        self.elm = None
        self.status = "verbinde …"
        self.firmware = "?"
        self.voltage = ""
        self.vin = ""
        self.dtc_count = None
        self.hist = {pid: deque(maxlen=HISTORY) for pid, _, _ in WANTED_PIDS}
        self.latest: dict = {}
        self.dead_pids: set = set()
        self.lock = threading.Lock()
        self.stop_flag = threading.Event()

    # ------------------------------------------------------------ loop

    def run(self) -> None:
        cycle = 0
        while not self.stop_flag.is_set():
            try:
                if self.elm is None:
                    self._connect()
                self._poll_cycle(cycle)
                cycle += 1
            except VciError as e:
                self.status = f"offline: {e}"
                self.elm = None
                self.stop_flag.wait(2.0)
            except Exception as e:  # nie sterben
                self.status = f"Fehler: {e}"
                self.elm = None
                self.stop_flag.wait(2.0)

    def _connect(self) -> None:
        self.status = "verbinde …"
        self.elm = connect(self.backend_url)
        self.firmware = self.elm.version
        self.status = "online"

    def _poll_cycle(self, cycle: int) -> None:
        elm = self.elm
        self.status = "online"
        for pid, name, unit in WANTED_PIDS:
            if pid in self.dead_pids:
                continue
            try:
                value = obd2.read_pid(elm, pid)
            except VciError:
                raise
            except Exception:
                value = None
            if value is None:
                if len(self.hist[pid]) == 0 and cycle > 2:
                    self.dead_pids.add(pid)  # nicht unterstützt
                continue
            with self.lock:
                self.hist[pid].append(round(float(value), 1))
                self.latest[pid] = float(value)
        if cycle % 15 == 3:
            try:
                self.voltage = elm.voltage()
            except Exception:
                pass
        if cycle % 20 == 7:
            try:
                self.vin = obd2.read_vin(elm) or ""
                self.dtc_count = len(obd2.read_dtcs(elm))
            except Exception:
                pass

    # ------------------------------------------------------------ access

    def snapshot(self) -> dict:
        with self.lock:
            pids = []
            for pid, name, unit in WANTED_PIDS:
                if pid in self.dead_pids and pid not in self.latest:
                    continue
                pids.append({
                    "pid": f"{pid:02X}",
                    "name": name,
                    "unit": unit,
                    "value": self.latest.get(pid),
                    "history": list(self.hist[pid]),
                })
            return {
                "worker": WORKER_NAME,
                "status": self.status,
                "firmware": self.firmware,
                "voltage": self.voltage,
                "vin": self.vin,
                "dtcCount": self.dtc_count,
                "backend": self.backend_url,
                "pids": pids,
            }


class GuiState:
    """Alles, was die API braucht: Poller + Kennfeld-Zugriff."""

    def __init__(self, poller: LivePoller) -> None:
        self.poller = poller
        self._elm = None
        self.lock = threading.Lock()

    def elm(self):
        if self._elm is None:
            if self.poller.elm is None:
                self.poller._connect()
            self._elm = self.poller.elm
        return self._elm

    def manager(self) -> KennfeldManager:
        return KennfeldManager(UdsClient(self.elm(), 0x7E0, 0x7E8))

    # -------------------------------------------------------- kennfeld api

    def map_list(self) -> list:
        with self.lock:
            mgr = self.manager()
            out = []
            for did in mgr.list_maps():
                meta = KennfeldManager.META.get(did, {})
                out.append({"did": f"{did:04X}", "name": meta.get("name", "?"),
                            "type": meta.get("type", "?"),
                            "unit": meta.get("unit", "")})
            return out

    def map_get(self, did: int) -> dict:
        with self.lock:
            mgr = self.manager()
            kf = mgr.read(did)
            an = Analyzer()
            return {"map": kf.to_json_dict(),
                    "metrics": an.metrics(kf),
                    "narrative": an.narrative(kf),
                    "crc": f"0x{mgr.checksum():04X}"}

    def tune(self, did: int, goal: str, strength: float, write: bool) -> dict:
        with self.lock:
            mgr = self.manager()
            kf = mgr.read(did)
            frisur = Advisor().suggest(kf, goal, strength)
            result = {
                "map": frisur.kf.to_json_dict(),
                "changedCells": frisur.changed_cells,
                "risikoPct": frisur.risiko_pct,
                "beschreibung": frisur.beschreibung,
                "kurzel": frisur.kurzel,
                "written": False,
            }
            if write:
                mgr.write(frisur.kf)
                verify = mgr.read(did)
                # byteweise vergleichen: u16-Rundung macht Float-Diffs künstlich
                result["written"] = verify.to_bytes() == frisur.kf.to_bytes()
                result["crc"] = f"0x{mgr.checksum():04X}"
            return result

    def autotune(self, profile: str, strength, write: bool) -> dict:
        """AutoTune über alle Kennfelder (deterministisch -> Vorschau und
        Schreiben liefern dasselbe Ergebnis)."""
        with self.lock:
            from ..kennfeld.autotune import autotune as _autotune
            mgr = self.manager()
            result = _autotune(mgr.all_maps(), profile=profile,
                                strength=strength)
            out = {
                "profile": result.profile,
                "strength": result.strength,
                "powerPct": round(result.power_pct, 2),
                "economyPct": round(result.economy_pct, 2),
                "smoothGain": round(result.smooth_gain, 3),
                "riskPct": round(result.risk_pct, 1),
                "score": round(result.score, 1),
                "maps": [{"did": f"{m.did:04X}", "name": m.name,
                          "type": m.typ, "changedCells": m.changed_cells,
                          "risk": round(m.risk, 1), "ops": m.ops}
                         for m in result.maps],
                "written": None,
            }
            if write:
                tuned = [m.tuned for m in result.maps if m.changed_cells > 0]
                oks = mgr.write_all(tuned)
                out["written"] = all(oks)
                out["perMapOk"] = oks
                out["crc"] = f"0x{mgr.checksum():04X}"
            return out


# ------------------------------------------------------------------ HTML

HTML = r"""<!DOCTYPE html>
<html lang="de">
<head>
<meta charset="utf-8">
<title>FuckingFastFranco</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
  :root{
    --bg:#0b0f14; --panel:#131a22; --panel2:#0f141b; --line:#243240;
    --txt:#dbe6f1; --dim:#7a8ba0; --acc:#ff7a1a; --acc2:#ffb26b;
    --ok:#39d98a; --warn:#ffcf4d; --err:#ff5c5c; --blue:#4da3ff;
  }
  *{box-sizing:border-box;margin:0;padding:0}
  body{background:var(--bg);color:var(--txt);
    font:14px/1.45 "Segoe UI",system-ui,-apple-system,sans-serif;}
  header{display:flex;align-items:center;gap:16px;padding:10px 18px;
    border-bottom:1px solid var(--line);background:var(--panel2);
    position:sticky;top:0;z-index:5;flex-wrap:wrap}
  .logo{font-weight:800;font-size:18px;letter-spacing:.5px}
  .logo b{color:var(--acc)}
  .led{width:11px;height:11px;border-radius:50%;background:var(--err);
    box-shadow:0 0 8px var(--err);display:inline-block;margin-right:6px}
  .led.on{background:var(--ok);box-shadow:0 0 8px var(--ok)}
  .stat{color:var(--dim);font-size:12.5px}
  .stat b{color:var(--txt);font-weight:600}
  .stat span{margin-right:14px}
  main{max-width:1400px;margin:0 auto;padding:18px}
  nav{display:flex;gap:8px;margin-bottom:16px}
  nav button{background:var(--panel);border:1px solid var(--line);
    color:var(--dim);padding:8px 18px;border-radius:9px;cursor:pointer;
    font-size:14px;font-weight:600}
  nav button.act{color:var(--acc);border-color:var(--acc);
    background:#1a1510}
  .hidden{display:none!important}
  .grid{display:grid;gap:14px;
    grid-template-columns:repeat(auto-fill,minmax(215px,1fr))}
  .card{background:var(--panel);border:1px solid var(--line);
    border-radius:13px;padding:12px 14px}
  .card .t{color:var(--dim);font-size:12px;text-transform:uppercase;
    letter-spacing:.08em}
  .card .v{font-size:34px;font-weight:750;font-variant-numeric:tabular-nums}
  .card .v small{font-size:15px;color:var(--dim);font-weight:600}
  .card canvas{width:100%;height:44px;margin-top:6px}
  .kp-grid{display:grid;grid-template-columns:1.55fr 1fr;gap:16px}
  @media(max-width:1100px){.kp-grid{grid-template-columns:1fr}}
  .panel{background:var(--panel);border:1px solid var(--line);
    border-radius:13px;padding:16px}
  .panel h2{font-size:16px;margin-bottom:10px}
  .panel h2 i{color:var(--acc);font-style:normal}
  #cv3d{width:100%;height:470px;background:var(--panel2);border-radius:10px;
    border:1px solid var(--line);cursor:grab;touch-action:none}
  .row{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin:10px 0}
  select,input[type=range]{accent-color:var(--acc)}
  select{background:var(--panel2);color:var(--txt);border:1px solid var(--line);
    border-radius:8px;padding:7px 10px;font-size:14px;min-width:190px}
  button.p{background:linear-gradient(135deg,#ff8a2a,#ff6a00);
    border:none;color:#180b00;font-weight:700;padding:9px 16px;
    border-radius:9px;cursor:pointer;font-size:14px}
  button.p:disabled{opacity:.4;cursor:not-allowed}
  button.sec{background:var(--panel2);color:var(--txt);
    border:1px solid var(--line);padding:8px 14px;border-radius:9px;
    cursor:pointer;font-size:13.5px}
  .chip{display:inline-block;padding:3px 10px;border-radius:99px;font-size:12px;
    font-weight:700;margin:0 6px 6px 0;border:1px solid var(--line)}
  .chip.sel{background:var(--acc);color:#180b00;border-color:var(--acc)}
  .met{display:grid;grid-template-columns:auto 1fr;gap:3px 12px;
    font-size:13px;margin:8px 0}
  .met dt{color:var(--dim)}
  .met dd{text-align:right;font-variant-numeric:tabular-nums}
  pre.an{white-space:pre-wrap;font-size:12.8px;color:var(--dim);
    background:var(--panel2);border:1px solid var(--line);border-radius:9px;
    padding:10px;max-height:220px;overflow:auto}
  .risiko{height:9px;background:var(--panel2);border-radius:9px;
    overflow:hidden;border:1px solid var(--line)}
  .risiko i{display:block;height:100%;background:linear-gradient(90deg,
    var(--ok),var(--warn),var(--err))}
  .note{font-size:12.5px;color:var(--dim)}
  .warnbox{border:1px solid #6a4b00;background:#1d1703;color:var(--warn);
    border-radius:9px;padding:8px 12px;font-size:12.5px;margin:10px 0}
  footer{color:var(--dim);font-size:12px;text-align:center;padding:26px 0 10px}
  .legend{display:flex;align-items:center;gap:8px;font-size:12px;
    color:var(--dim);margin-top:6px}
  .legend .bar{flex:0 0 160px;height:10px;border-radius:6px;
    background:linear-gradient(90deg,hsl(220,85%,55%),hsl(160,85%,50%),
      hsl(80,85%,50%),hsl(0,85%,55%))}
</style>
</head>
<body>
<header>
  <div class="logo">Fucking<b>Fast</b>Franco</div>
  <div class="stat"><span class="led" id="led"></span><b id="status">verbinde …</b></div>
  <div class="stat"><span>Adapter <b id="fw">?</b></span><span>Batterie <b id="bat">?</b></span></div>
  <div class="stat"><span>VIN <b id="vin">–</b></span><span>DTCs <b id="dtc">?</b></span></div>
  <div class="stat" style="margin-left:auto"><span id="backend"></span></div>
</header>
<main>
 <nav>
  <button id="tabLive" class="act">Dashboard</button>
  <button id="tabKf">Kennfeld-Frisierer</button>
 </nav>

 <section id="live">
  <div class="grid" id="cards"></div>
 </section>

 <section id="kf" class="hidden">
  <div class="kp-grid">
   <div class="panel">
     <h2><i>▤</i> Kennfeld <select id="mapsel"></select>
         <button class="sec" id="reloadMaps" style="margin-left:8px">↻</button></h2>
     <canvas id="cv3d"></canvas>
     <div class="legend"><span id="legMin">–</span>
       <div class="bar"></div><span id="legMax">–</span>
       <span id="legUnit" style="margin-left:10px"></span></div>
     <div class="row">
       <span class="note">ziehen = drehen · Rad = zoom · Doppelklick = Ansicht zurücksetzen</span>
     </div>
   </div>
   <div class="panel">
     <h2><i>✂</i> Frisur</h2>
     <div id="goals">
       <span class="chip sel" data-g="smooth">Glätten</span>
       <span class="chip" data-g="power">Mehr Power</span>
       <span class="chip" data-g="economy">Sparen</span>
       <span class="chip" data-g="shift_peak">Peak verschieben</span>
     </div>
     <div class="row">
       <span class="note">Stärke</span>
       <input type="range" id="strength" min="0" max="100" value="50">
       <b id="strengthVal" style="min-width:38px">50 %</b>
     </div>
     <div class="row">
       <button class="p" id="preview">Vorschau</button>
       <button class="p" id="write" disabled>Auf Steuergerät schreiben</button>
       <button class="sec" id="discard" disabled>Verwerfen</button>
     </div>
     <dl class="met" id="tuneMet"></dl>
     <div class="risiko"><i id="risikoBar" style="width:0%"></i></div>
     <div class="note" id="risikoTxt"></div>
     <div class="warnbox">⚠ Schreibzugriffe wirken direkt aufs Steuergerät.
       Nur am Prüfstand / offenen Betrieb. Fehlerspeicher &amp; Klopfsensorik
       im Blick behalten.</div>
     <h2 style="margin-top:14px"><i>⚡</i> AutoTune (alle Kennfelder)</h2>
     <div class="row">
       <select id="autoprofile">
         <option value="balanced">Ausgewogen (Leistung ∙ Verbrauch ∙ Lauf)</option>
         <option value="eco">Öko (Verbrauch vorrangig)</option>
         <option value="power">Leistung (vorrangig)</option>
       </select>
     </div>
     <div class="row">
       <button class="p" id="autotune">⚡ AutoTune-Vorschau</button>
       <button class="p" id="autowrite" disabled>Alle Kennfelder schreiben</button>
     </div>
     <pre class="an" id="autosummary" style="max-height:260px">–</pre>
     <div class="note">AutoTune optimiert alle Kennfelder gemeinsam:
       Teillast-Zündwinkel (Wirkungsgrad), Ladedruck im Mittellastband
       (Drehmoment, hart geklemmt), Einspritzmenge oben (Verbrauch),
       Glättung (Lauf). Schutz-Kennfelder (Drehmomentbegrenzer) bleiben
       unberührt.</div>
     <h2 style="margin-top:14px"><i>🔍</i> Analyse</h2>
     <dl class="met" id="metrics"></dl>
     <pre class="an" id="narrative">–</pre>
     <div class="note" id="crc"></div>
   </div>
  </div>
 </section>
 <footer>FuckingFastFranco · openvci Worker · J2534/DoIP/ELM327 ·
   Nutzung auf eigene Gefahr</footer>
</main>

<script>
"use strict";
const $ = id => document.getElementById(id);

/* ============================ Tab-Umschaltung ============================ */
$("tabLive").onclick = () => { $("live").className=""; $("kf").className="hidden";
  $("tabLive").classList.add("act"); $("tabKf").classList.remove("act"); };
$("tabKf").onclick = () => { $("live").className="hidden"; $("kf").className="";
  $("tabKf").classList.add("act"); $("tabLive").classList.remove("act");
  loadMapList(); };

/* ============================ Live-Dashboard ============================= */
const RANGES = {"0C":[0,7000],"0D":[0,250],"05":[0,120],"04":[0,100],
  "11":[0,100],"10":[0,180],"0F":[-20,90],"5C":[0,160],"46":[-30,60]};
let cards = {};

function buildCards(pids){
  const g = $("cards");
  for(const p of pids){
    if(cards[p.pid]) continue;
    const c = document.createElement("div");
    c.className = "card";
    c.innerHTML = `<div class="t">${p.name}</div>
      <div class="v"><span>–</span> <small>${p.unit}</small></div>
      <canvas width="300" height="44"></canvas>`;
    g.appendChild(c);
    cards[p.pid] = {el:c, val:c.querySelector(".v span"),
      cv:c.querySelector("canvas")};
  }
}
function drawSpark(cv, hist, lo, hi){
  const ctx = cv.getContext("2d");
  const w=cv.width, h=cv.height;
  ctx.clearRect(0,0,w,h);
  if(!hist || hist.length<2) return;
  const mn = Math.min(...hist), mx = Math.max(...hist);
  const span = (mx-mn)||1;
  ctx.beginPath();
  hist.forEach((v,i)=>{
    const x = i/(hist.length-1)*w;
    const y = h-4 - (v-mn)/span*(h-8);
    i?ctx.lineTo(x,y):ctx.moveTo(x,y);
  });
  ctx.strokeStyle="#ff7a1a"; ctx.lineWidth=1.6; ctx.stroke();
  ctx.lineTo(w,h); ctx.lineTo(0,h); ctx.closePath();
  const gr = ctx.createLinearGradient(0,0,0,h);
  gr.addColorStop(0,"rgba(255,122,26,.28)"); gr.addColorStop(1,"rgba(255,122,26,0)");
  ctx.fillStyle=gr; ctx.fill();
}
async function pollLive(){
  try{
    const r = await fetch("/api/state.json"); const s = await r.json();
    $("led").className = "led" + (s.status==="online"?" on":"");
    $("status").textContent = s.status;
    $("fw").textContent = s.firmware;
    $("bat").textContent = s.voltage || "?";
    $("vin").textContent = s.vin || "–";
    $("dtc").textContent = s.dtcCount==null?"?":s.dtcCount;
    $("backend").textContent = s.backend;
    buildCards(s.pids);
    for(const p of s.pids){
      const c = cards[p.pid]; if(!c) continue;
      c.val.textContent = p.value==null?"–":Math.round(p.value*10)/10;
      const [lo,hi] = RANGES[p.pid]||[0,100];
      drawSpark(c.cv, p.history, lo, hi);
    }
  }catch(e){ $("status").textContent = "GUI-Verbindung verloren"; }
}
setInterval(pollLive, 450); pollLive();

/* ============================ 3D-Kennfeld =============================== */
let M = null;          // aktuelles Original-Kennfeld
let PREVIEW = null;    // Frisur-Vorschau oder null
let yaw = -0.7, pitch = 0.45, zoom = 1.0;
const cv = $("cv3d"), ctx = cv.getContext("2d");

function normMap(m){
  const nx = m.x_axis.length, ny = (m.y_axis&&m.y_axis.length)||1;
  const flat = []; for(const r of m.z) for(const v of r) flat.push(v);
  const vmin = Math.min(...flat), vmax = Math.max(...flat);
  return {nx, ny, vmin, vmax, span:(vmax-vmin)||1, m};
}
function valueColor(t){  // 0..1 -> blau->grün->gelb->rot
  const h = 220 - 220*t;
  return `hsl(${h},85%,${45+10*Math.sin(Math.PI*t)}%)`;
}
function project(x,y,z){
  const cy=Math.cos(yaw), sy=Math.sin(yaw), cp=Math.cos(pitch), sp=Math.sin(pitch);
  const x1 = x*cy + z*sy, z1 = -x*sy + z*cy;
  const y2 = y*cp - z1*sp, z2 = y*sp + z1*cp;
  const W = cv.width, H = cv.height, s = Math.min(W,H)*0.34*zoom;
  return [W/2 + x1*s, H/2 - y2*s + H*0.06, z2];
}
function render3d(){
  const data = PREVIEW || M; if(!data) return;
  const N = normMap(data);
  requestAnimationFrame(()=>{
    const W=cv.width=cv.clientWidth*devicePixelRatio;
    const H=cv.height=cv.clientHeight*devicePixelRatio;
    ctx.clearRect(0,0,W,H);
    const {nx,ny,vmin,span}=N, m=data;
    const pt=(i,j)=>{
      const v = m.z[j][i];
      const x=(nx>1? i/(nx-1):0.5 - 0.5)*1.7 - 0.85;
      const y=(ny>1? j/(ny-1):0)*1.7 - 0.85;
      const z=((v-vmin)/span - 0.5)*0.9;
      return [x,y,z,v];
    };
    const faces=[];
    if(ny>=2){
      for(let j=0;j<ny-1;j++) for(let i=0;i<nx-1;i++){
        const a=pt(i,j),b=pt(i+1,j),c=pt(i+1,j+1),d=pt(i,j+1);
        faces.push([a,b,c,d]);
      }
    } else {
      // 1D: Band von der Grundlinie bis zum Wert, alles bei y=-0.85
      for(let i=0;i<nx-1;i++){
        const a=pt(i,0),b=pt(i+1,0);
        faces.push(
          [[a[0],-0.85,-0.5,a[3]],[b[0],-0.85,-0.5,b[3]],
           [b[0],-0.85,b[2],b[3]],[a[0],-0.85,a[2],a[3]]]);
      }
    }
    // projizieren + nach Tiefe sortieren (Maleralgorithmus)
    const P = faces.map(f=>({
      pts:f.map(p=>project(p[0],p[1],p[2])),
      t:(f.reduce((s,p)=>s+(p[3]-vmin),0)/span)/f.length
    })).sort((A,B)=>B.pts[0][2]-A.pts[0][2]);
    // Boden-Gitter
    ctx.strokeStyle="rgba(90,110,140,.35)"; ctx.lineWidth=1;
    const base=[project(-0.85,-0.85,-0.5),project(0.85,-0.85,-0.5),
                project(0.85,0.85,-0.5),project(-0.85,0.85,-0.5)];
    ctx.beginPath(); base.concat([base[0]]).forEach((p,i)=>
      i?ctx.lineTo(p[0],p[1]):ctx.moveTo(p[0],p[1])); ctx.stroke();
    for(const F of P){
      ctx.beginPath();
      F.pts.forEach((p,i)=> i?ctx.lineTo(p[0],p[1]):ctx.moveTo(p[0],p[1]));
      ctx.closePath();
      ctx.fillStyle = PREVIEW? valueColorPreview(F.t) : valueColor(F.t);
      ctx.fill();
      ctx.strokeStyle="rgba(0,0,0,.22)"; ctx.stroke();
    }
    // Achsenbeschriftung
    ctx.fillStyle="#8fa3ba"; ctx.font=`${13*devicePixelRatio}px sans-serif`;
    const lx=project(0.95,-0.95,-0.5), ly=project(-0.95,0.95,-0.5),
          lz=project(-0.95,-0.95,0.45);
    ctx.fillText(`${m.x_label} [${m.x_unit}] →`, lx[0]+6, lx[1]);
    ctx.fillText(`${m.y_label} [${m.y_unit}]`, ly[0]-60, ly[1]);
    ctx.fillText(`${m.name} [${m.unit}]`, lz[0], lz[1]-8);
  });
}
function valueColorPreview(t){
  const c = valueColor(t);
  return c.replace(')', `,${0.35+0.65*t})`).replace('hsl(','hsla(');
}
let drag=null;
cv.onmousedown=e=>{drag={x:e.clientX,y:e.clientY};cv.style.cursor="grabbing";};
window.addEventListener("mousemove",e=>{
  if(!drag) return;
  yaw += (e.clientX-drag.x)*0.008;
  pitch = Math.max(-1.4,Math.min(1.4, pitch+(e.clientY-drag.y)*0.008));
  drag={x:e.clientX,y:e.clientY}; render3d();
});
window.addEventListener("mouseup",()=>{drag=null;cv.style.cursor="grab";});
cv.addEventListener("wheel",e=>{e.preventDefault();
  zoom=Math.max(0.4,Math.min(3, zoom*(e.deltaY<0?1.1:0.9))); render3d();},{passive:false});
cv.ondblclick=()=>{yaw=-0.7;pitch=0.45;zoom=1;render3d();};
window.addEventListener("resize",render3d);

/* ============================ Kennfeld-API =============================== */
async function loadMapList(){
  try{
    const r = await fetch("/api/kennfeld/list.json");
    const maps = await r.json();
    const sel = $("mapsel"); sel.innerHTML="";
    for(const m of maps){
      const o=document.createElement("option");
      o.value=m.did; o.textContent=`${m.name} (${m.did}) [${m.type}]`;
      sel.appendChild(o);
    }
    if(maps.length) await loadMap();
  }catch(e){ $("narrative").textContent="Kein Kalibrierbereich erreichbar: "+e; }
}
async function loadMap(){
  const did = $("mapsel").value; if(!did) return;
  const r = await fetch("/api/kennfeld/get.json?did="+did);
  const j = await r.json();
  M = j.map; PREVIEW = null;
  $("write").disabled = true; $("discard").disabled = true;
  const flat = M.z.flat();
  $("legMin").textContent = Math.min(...flat) + " " + M.unit + " (min)";
  $("legMax").textContent = "max: " + Math.max(...flat) + " " + M.unit;
  $("legUnit").textContent = `${M.name} · ${M.did}`;
  showMetrics(j.metrics, j.narrative, j.crc);
  render3d();
}
function showMetrics(met, narrative, crc){
  $("metrics").innerHTML = `
    <dt>Wertebereich</dt><dd>${met.bereich[0]} … ${met.bereich[1]} ${M.unit}</dd>
    <dt>Punkte</dt><dd>${met.punkte}</dd>
    <dt>Glattheit</dt><dd>${Math.round(met.glattheit*100)} %</dd>
    <dt>Peak bei</dt><dd>X=${met.peak_position[0]}${M.y_axis.length?", Y="+met.peak_position[1]:""}</dd>
    <dt>Plausibel</dt><dd>${met.plausibel?"ja":"NEIN"}</dd>
    <dt>Risiko-Typ</dt><dd>${met.risiko}</dd>`;
  $("narrative").textContent = narrative || "–";
  if(crc) $("crc").textContent = "CRC des Kalibrierbereichs: " + crc;
}
$("reloadMaps").onclick = loadMapList;
$("mapsel").onchange = loadMap;

/* ============================ Frisierer ================================== */
let GOAL = "smooth";
document.querySelectorAll("#goals .chip").forEach(ch=>{
  ch.onclick = ()=>{
    document.querySelectorAll("#goals .chip").forEach(c=>c.classList.remove("sel"));
    ch.classList.add("sel"); GOAL = ch.dataset.g;
  };
});
$("strength").oninput = e=>{
  $("strengthVal").textContent = e.target.value + " %";
};
function tuneMet(j){
  $("tuneMet").innerHTML = `
    <dt>Frisur</dt><dd>${j.kurzel}</dd>
    <dt>Geänderte Zellen</dt><dd>${j.changedCells}</dd>
    <dt>Beschreibung</dt><dd style="text-align:left">${j.beschreibung}</dd>`;
  const rp = j.risikoPct||0;
  $("risikoBar").style.width = Math.min(100,rp)+"%";
  $("risikoTxt").textContent = `Risiko-Bewertung: ${Math.round(rp)} % – ` +
    (rp<20?"unkritisch":rp<50?"mit Vorsicht":"nur mit Messung am Prüfstand!");
}
async function preview(){
  if(!M) return;
  const strength = $("strength").value/100;
  const r = await fetch("/api/kennfeld/tune.json", {method:"POST",
    headers:{"Content-Type":"application/json"},
    body: JSON.stringify({did:M.did, goal:GOAL, strength, write:false})});
  const j = await r.json();
  if(j.err){ alert("Fehler: "+j.err); return; }
  PREVIEW = j.map; tuneMet(j);
  $("write").disabled = false; $("discard").disabled = false;
  render3d();
}
$("preview").onclick = preview;
$("discard").onclick = ()=>{ PREVIEW=null; $("write").disabled=true;
  $("discard").disabled=true; render3d(); };
$("write").onclick = async ()=>{
  if(!PREVIEW || !M) return;
  if(!confirm(`Frisur "${GOAL}" wirklich auf das Steuergerät schreiben?\n`
    + `Kennfeld: ${M.name} (${M.did})\n`)) return;
  const strength = $("strength").value/100;
  const r = await fetch("/api/kennfeld/tune.json", {method:"POST",
    headers:{"Content-Type":"application/json"},
    body: JSON.stringify({did:M.did, goal:GOAL, strength, write:true})});
  const j = await r.json();
  if(j.err){ alert("Schreiben fehlgeschlagen: "+j.err); return; }
  if(!j.written){ alert("⚠ Verifikation fehlgeschlagen – Abweichung nach dem Schreiben!"); }
  tuneMet(j);
  PREVIEW=null; await loadMap();
};

/* ============================ AutoTune (alle Kennfelder) ================ */
let AUTO = null;   // letzte AutoTune-Vorschau
$("autotune").onclick = async ()=>{
  const profile = $("autoprofile").value;
  const r = await fetch("/api/kennfeld/autotune.json", {method:"POST",
    headers:{"Content-Type":"application/json"},
    body: JSON.stringify({profile, write:false})});
  const j = await r.json();
  if(j.err){ alert("AutoTune fehlgeschlagen: "+j.err); return; }
  AUTO = j;
  const lines = [`Profil '${j.profile}' · Stärke ${j.strength} · Score ${j.score}`,
    `Leistung +${j.powerPct}% · Verbrauch −${j.economyPct}% · `
    + `Laufruhe +${Math.round(j.smoothGain*100)} Pkt · Risiko ${j.riskPct}%`,
    ""];
  for(const m of j.maps){
    lines.push(`${m.changedCells? "✎ " : "🔒 "}${m.name} [${m.type}] `
      + (m.changedCells ? `${m.changedCells} Zellen, Risiko ${m.risk}%`
                       : "Schutz/unverändert"));
    for(const op of m.ops) lines.push("    · " + op);
  }
  $("autosummary").textContent = lines.join("\n");
  $("autowrite").disabled = false;
  // 3D-Vorschau: gewähltes Kennfeld, falls Teil der Optimierung
  const sel = $("mapsel").value;
  const hit = j.maps.find(m => m.did === sel);
  if(hit && hit.changedCells){
    try{
      const rr = await fetch("/api/kennfeld/get.json?did="+sel);
      const base = (await rr.json()).map;
      // get liefert Original; AutoTune-Ergebnis = base + ops des Servers …
      // → wir zeigen stattdessen das Original mit Hinweis; Schreiben macht
      //   der 'Alle schreiben'-Weg mit Server-Verifikation.
      M = base; render3d();
      $("autosummary").textContent += "\n\n(3D zeigt Original – nach dem "
        + "Schreiben lädt die Karte neu.)";
    }catch(e){}
  }
};
$("autowrite").onclick = async ()=>{
  if(!AUTO) return;
  if(!confirm(`AutoTune '${AUTO.profile}' auf ALLE Kennfelder schreiben?\n`
    + `Risiko ${AUTO.riskPct} % – wirklich jetzt?`)) return;
  const r = await fetch("/api/kennfeld/autotune.json", {method:"POST",
    headers:{"Content-Type":"application/json"},
    body: JSON.stringify({profile:AUTO.profile, write:true})});
  const j = await r.json();
  if(j.err){ alert("AutoTune-Schreiben fehlgeschlagen: "+j.err); return; }
  const okAll = j.written && (j.perMapOk||[]).every(Boolean);
  $("autosummary").textContent += `\n\n${okAll?"✔":"⚠"} geschrieben `
    + (okAll ? "– alle Kennfelder byteweise verifiziert" : "– VERIFIKATION FEHLGESCHLAGEN")
    + `\nCRC jetzt: ${j.crc}`;
  if(okAll){ AUTO=null; $("autowrite").disabled=true; await loadMap(); }
};
</script>
</body>
</html>
"""

# ------------------------------------------------------------------ HTTP


def make_handler(state: GuiState) -> type:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  # stiller Server
            pass

        def _send(self, code: int, body: bytes,
                  ctype: str = "application/json; charset=utf-8") -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            url = urlparse(self.path)
            qs = parse_qs(url.query)
            try:
                if url.path == "/":
                    self._send(200, HTML.encode("utf-8"),
                               "text/html; charset=utf-8")
                elif url.path == "/api/state.json":
                    self._send(200, json.dumps(
                        state.poller.snapshot()).encode())
                elif url.path == "/api/kennfeld/list.json":
                    self._send(200, json.dumps(state.map_list()).encode())
                elif url.path == "/api/kennfeld/get.json":
                    did = int(qs.get("did", ["0"])[0], 16)
                    self._send(200, json.dumps(state.map_get(did)).encode())
                else:
                    self._send(404, b'{"err":"notfound"}')
            except Exception as e:
                self._send(500, json.dumps({"err": str(e)}).encode())

        def do_POST(self) -> None:  # noqa: N802
            url = urlparse(self.path)
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
                if url.path == "/api/kennfeld/tune.json":
                    did = int(str(body.get("did", "0")), 16)
                    goal = body.get("goal", "smooth")
                    strength = float(body.get("strength", 0.5))
                    write = bool(body.get("write", False))
                    self._send(200, json.dumps(
                        state.tune(did, goal, strength, write)).encode())
                elif url.path == "/api/kennfeld/autotune.json":
                    profile = body.get("profile", "balanced")
                    strength = body.get("strength")
                    strength = float(strength) if strength is not None else None
                    write = bool(body.get("write", False))
                    self._send(200, json.dumps(
                        state.autotune(profile, strength, write)).encode())
                else:
                    self._send(404, b'{"err":"notfound"}')
            except Exception as e:
                self._send(500, json.dumps({"err": str(e)}).encode())

    return Handler


def main(argv=None) -> int:
    args_parser = argparse.ArgumentParser(
        description=f"{WORKER_NAME} GUI – Live-OBD & 3D-Kennfeld-Frisierer")
    args_parser.add_argument("--backend", default=DEFAULT_URL)
    args_parser.add_argument("--sim", action="store_true",
                             help="eingebauten Simulator nutzen")
    args_parser.add_argument("--sim-port", type=int, default=35000)
    args_parser.add_argument("--port", type=int, default=8181)
    args_parser.add_argument("--host", default="127.0.0.1")
    args_parser.add_argument("--verbose", "-v", action="store_true")
    a = args_parser.parse_args(argv)
    setup_logging(verbose=a.verbose)

    backend = a.backend
    if a.sim or backend == "sim://":
        from ..backend.simulator import start_simulator
        start_simulator("127.0.0.1", a.sim_port)
        backend = f"sim://127.0.0.1:{a.sim_port}"
        time.sleep(0.3)

    poller = LivePoller(backend)
    poller.start()
    state = GuiState(poller)

    server = ThreadingHTTPServer((a.host, a.port), make_handler(state))
    url = f"http://{a.host}:{a.port}"
    print()
    print(f"  {WORKER_NAME} GUI läuft:   {url}")
    print(f"  Backend:                {backend}")
    print(f"  Browser öffnen und los. Strg+C beendet.")
    print()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nbeendet.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
