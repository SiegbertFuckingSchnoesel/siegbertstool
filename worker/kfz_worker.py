#!/usr/bin/env python3
"""KFZ-Worker — der 'saustarke Worker': Jobs aus der Zentrale abarbeiten.

Workflows:
  ai-diagnose        DTC + Parameter + Fahrzeugkontext + Recherche -> KI-Diagnose
                     mit Wahrscheinlichkeiten + Begruendung (Workers AI GLM-5.3 via gateway1)
  part-research      Teilenummern/OE-Nummern recherchieren (Websuche, Crossref, Foren)
  price-check        Preisvergleich: eBay Browse API (offiziell) + Shop-Krawl (Autodoc & Co)
  web-research       Foren-/Herstellerdokumenten-Recherche (DDG/Tavily/Brave/CSE)
  service-research   Wartungsintervalle je Fahrzeug recherchieren (findservicehistory & Co)
  enginecode-research  Motorcode-Daten ergaenzen (proxyparts/motorcodes)

Architektur: Der Worker ist bewusst abhaengigkeitsarm (nur stdlib). DB-Zugriff
laeuft UEBER die Zentrale-API (/api/jobs/claim, /api/jobs/:id/result, Wissens-Endpoints) —
kein zweiter MySQL-Client noetig. Auth: X-KFZ-Worker-Key.

Start: systemd kfz-worker.service (rpi8g) — pollt alle 5 s.
"""
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request

ZENTRALE = os.environ.get("KFZ_ZENTRALE", "http://127.0.0.1:5100")
WORKER_KEY = os.environ.get("KFZ_WORKER_KEY", "")
POLL_S = 5
UA = "KFZ-Worker/1.0 (private Werkstatt-Wissensdatenbank)"


def env_file():
    p = os.path.expanduser("~/.config/kfz/kfz.env")
    if os.path.exists(p):
        for line in open(p, encoding="utf-8"):
            m = re.match(r"\s*([A-Z_][A-Z0-9_]*)\s*=\s*(.*)", line)
            if m:
                k, v = m.group(1), m.group(2).strip()
                if k == "KFZ_ZENTRALE": globals()["ZENTRALE"] = v
                elif k == "KFZ_WORKER_KEY": globals()["WORKER_KEY"] = v
                else: os.environ.setdefault(k, v)


def api(method, path, body=None, timeout=120):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        ZENTRALE + path, data=data, method=method,
        headers={"Content-Type": "application/json", "X-KFZ-Worker": WORKER_KEY})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def http_get(url, headers=None, timeout=25):
    req = urllib.request.Request(url, headers={"User-Agent": UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", errors="replace")


# ---------------- Websuche (Provider-Kette) ----------------
def search_tavily(q, n=5):
    key = os.environ.get("TAVILY_API_KEY", "")
    if not key: return None
    body = json.dumps({"query": q, "max_results": n}).encode()
    req = urllib.request.Request(
        "https://api.tavily.com/search", data=body, method="POST",
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + key})
    with urllib.request.urlopen(req, timeout=30) as r:
        d = json.loads(r.read().decode())
        return [{"titel": x.get("title"), "url": x.get("url"), "text": x.get("content", "")[:600]}
                for x in d.get("results", [])]


def search_brave(q, n=5):
    key = os.environ.get("BRAVE_SEARCH_API_KEY", "")
    if not key: return None
    req = urllib.request.Request(
        "https://api.search.brave.com/res/v1/web/search?q=" + urllib.parse.quote(q) + f"&count={n}",
        headers={"Accept": "application/json", "X-Subscription-Token": key})
    with urllib.request.urlopen(req, timeout=30) as r:
        d = json.loads(r.read().decode())
        return [{"titel": x.get("title"), "url": x.get("url"), "text": x.get("description", "")[:400]}
                for x in (d.get("web") or {}).get("results", [])]


def search_google_cse(q, n=5):
    key, cx = os.environ.get("GOOGLE_CSE_KEY", ""), os.environ.get("GOOGLE_CSE_CX", "")
    if not key or not cx: return None
    url = (f"https://www.googleapis.com/customsearch/v1?key={key}&cx={cx}&num={n}&q=" + urllib.parse.quote(q))
    d = json.loads(http_get(url))
    return [{"titel": i.get("title"), "url": i.get("link"), "text": i.get("snippet", "")[:400]}
            for i in d.get("items", [])]


def search_ddg(q, n=6):
    # DDG blockt Rechenzentren-IPs haeufig (202-Challenge); Bing-HTML als robuster Fallback.
    # Bing packt die Ziel-URL als Base64 in den Redirect-Parameter u=a1<base64>.
    html = http_get(
        "https://www.bing.com/search?q=" + urllib.parse.quote(q) + "&count=" + str(n) + "&cc=de",
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126 Safari/537.36",
                 "Accept-Language": "de-DE,de;q=0.8"}, timeout=30)
    out = []
    import base64
    for m in re.finditer(r'<h2[^>]*><a[^>]*href="([^"]+)"[^>]*>(.*?)</a></h2>', html, re.S):
        href = urllib.parse.unquote(m.group(1)).replace("&amp;", "&")
        titel = re.sub("<[^>]+>", "", m.group(2) or "").strip()
        import html as _h
        titel = _h.unescape(titel)
        url = href
        bm = re.search(r"[?&]u=a1([A-Za-z0-9=_-]+)", href)
        if bm:
            b64 = bm.group(1)
            try:
                url = base64.b64decode(b64 + "=" * (-len(b64) % 4)).decode("utf-8", errors="replace")
            except Exception:
                url = href
        if url.startswith("http"):
            out.append({"titel": titel, "url": url, "text": ""})
        if len(out) >= n:
            break
    return out


def websearch(q, n=5):
    for prov in (search_tavily, search_brave, search_google_cse, search_ddg):
        try:
            r = prov(q, n)
            if r: return r, prov.__name__
        except Exception as e:
            print(f"  [search:{prov.__name__}] {e}", file=sys.stderr)
    return [], "keine"


# ---------------- eBay Browse API (offizieller Preisvergleich) ----------------
def ebay_prices(query, n=12):
    cid, cs = os.environ.get("EBAY_CLIENT_ID", ""), os.environ.get("EBAY_CLIENT_SECRET", "")
    if not cid: return None
    basic = __import__("base64").b64encode(f"{cid}:{cs}".encode()).decode()
    req = urllib.request.Request(
        "https://api.ebay.com/identity/v1/oauth2/token", method="POST",
        data="grant_type=client_credentials&scope=https://api.ebay.com/oauth/api_scope".encode(),
        headers={"Authorization": "Basic " + basic,
                 "Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=20) as r:
        tok = json.loads(r.read().decode())["access_token"]
    url = (f"https://api.ebay.com/buy/browse/v1/item_summary/search?q={urllib.parse.quote(query)}"
           f"&limit={n}&filter=buyingOptions:FIXED_PRICE")
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + tok,
                                                "X-EBAY-C-MARKETPLACE-ID": "EBAY_DE"})
    with urllib.request.urlopen(req, timeout=20) as r:
        d = json.loads(r.read().decode())
    return [{"shop": "eBay: " + (i.get("seller") or {}).get("username", ""), "titel": i.get("title"),
             "preis": (i.get("price") or {}).get("value"), "url": i.get("itemWebUrl")}
            for i in d.get("itemSummaries", [])]


# ---------------- KI (Workers AI via Zentrale-Proxy) ----------------
def _extract_json(text, want_key):
    """Robustes JSON aus Modelltext: markdown-fences entfernen, brace-balanced scannen."""
    t = (text or "").strip()
    t = re.sub(r"```(?:json)?\s*", "", t)
    t = t.replace("```", "").strip()
    # 1) kompletter Text?
    try:
        j = json.loads(t)
        if isinstance(j, dict) and (not want_key or want_key in j):
            return j
    except Exception:
        pass
    # 2) brace-balanced Objekte scannen, das mit want_key bevorzugen
    best = None
    for start, c in enumerate(t):
        if c != "{":
            continue
        depth = 0
        for k in range(start, len(t)):
            ch = t[k]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    frag = t[start:k + 1]
                    try:
                        j = json.loads(frag)
                        if isinstance(j, dict) and want_key and want_key in j:
                            return j
                        if best is None and isinstance(j, dict) and j:
                            best = j
                    except Exception:
                        pass
                    break
    return best


def ai(prompt_system, prompt_user, max_tokens=2600):
    """KI-Aufruf: wir benutzen die Zentrale als AI-Proxy, damit der Token nur dort liegt."""
    body = {"messages": [{"role": "system", "content": prompt_system},
                         {"role": "user", "content": prompt_user}],
            "maxTokens": max_tokens}
    req = urllib.request.Request(ZENTRALE + "/api/ai/proxy", data=json.dumps(body).encode(),
                                 method="POST", headers={"Content-Type": "application/json",
                                                         "X-KFZ-Worker": WORKER_KEY})
    with urllib.request.urlopen(req, timeout=300) as r:
        return json.loads(r.read().decode())


# ---------------- Workflows ----------------
def _build_verdict(text):
    """Huelle {'diagnosen': [...]} erzeugen — auch wenn das Modell die Einzelobjekte
    ohne Huelle liefert (Reasoning-Modelle kuerzen gern die Struktur ab)."""
    envelope = _extract_json(text, "diagnosen")
    if isinstance(envelope, dict) and isinstance(envelope.get("diagnosen"), list) and envelope["diagnosen"]:
        envelope["diagnosen"].sort(key=lambda x: -(x.get("wahrscheinlichkeit_pct") or 0))
        return envelope
    t = (text or "").strip().replace("```json", "").replace("```", "")
    diags, seen = [], set()
    for start, c in enumerate(t):
        if c != "{":
            continue
        depth = 0
        for k in range(start, len(t)):
            ch = t[k]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        j = json.loads(t[start:k + 1])
                        if isinstance(j, dict) and "ursache" in j and "wahrscheinlichkeit_pct" in j:
                            key = json.dumps(j, ensure_ascii=False, sort_keys=True)
                            if key not in seen:
                                seen.add(key)
                                diags.append(j)
                    except Exception:
                        pass
                    break
    if diags:
        diags.sort(key=lambda x: -(x.get("wahrscheinlichkeit_pct") or 0))
        v = {"diagnosen": diags}
        if isinstance(envelope, dict):
            for f in ("zusammenfassung", "weitere_pruefungen"):
                if envelope.get(f):
                    v[f] = envelope[f]
        return v
    return {"rohtext": (text or "")[:3000], "fehler": "kein vollstaendiges JSON"}


def wf_ai_diagnose(job):
    p = job.get("payload") or {}
    dtcs = p.get("dtcs") or []
    params = p.get("params") or {}
    vehicle = p.get("vehicle") or {}
    if not dtcs: raise ValueError("keine DTCs uebergeben")
    # 1) Lokale Wissensanreicherung je Code
    wissen = []
    for d in dtcs:
        code = d.get("code") if isinstance(d, dict) else str(d)
        try:
            info = api("GET", f"/api/dtc/{code}")
            wissen.append(info)
        except Exception:
            pass
    # 2) Websuche je Code (Foren/Hesteller-Bulletins)
    recherche = []
    for d in dtcs[:4]:
        code = d.get("code") if isinstance(d, dict) else str(d)
        hits, prov = websearch(f'{code} {vehicle.get("brand","")} {vehicle.get("model","")} Fehler Ursache Behebung Forum')
        recherche.append({"code": code, "quelle": prov, "treffer": hits})
    # 3) KI-Diagnose (Reasoning-Modell: grosszueges Token-Budget, sonst bricht das JSON ab)
    sysprompt = (
        "Du bist KFZ-Diagnose-Ingenieur. Erstelle aus Fehlerspeicher, Live-Parametern, "
        "Fahrzeugdaten und Recherche eine priorisierte Diagnose. NUR JSON mit: "
        '{"diagnosen":[{"ursache":"","wahrscheinlichkeit_pct":0-100,"begruendung":"",'
        '"pruefschritte":[],"teile":[{"name":"","artikelnummer":""}],"risiko":""}],'
        '"zusammenfassung":"", "weitere_pruefungen":[]}. '
        "Wahrscheinlichkeiten muessen plausibel summiert sein (Hauptursache hoechster Wert). "
        "Begruende aus den ECHTEN Daten (Freeze-Frame/Recherche). Keine Halluzination: "
        "was unklar ist, als Pruefschritt formulieren. Gib NUR das finale JSON aus, "
        "KEINE Vorbemerkung, kein weiterer Text danach.")
    user = json.dumps({"fahrzeug": vehicle, "dtcs": dtcs, "parameter": params,
                       "wissensdb": wissen, "recherche": recherche}, ensure_ascii=False)[:28000]
    out = ai(sysprompt, user, max_tokens=8000)
    text = out.get("text", "")
    verdict = _build_verdict(text)
    # 4) Persistenz ueber Zentrale
    api("POST", "/api/diagnoses/store", {
        "vehicleId": p.get("vehicleId"), "jobId": job.get("id"),
        "dtc_json": json.dumps(dtcs), "params_json": json.dumps(params),
        "research_json": json.dumps(recherche), "verdict_json": json.dumps(verdict),
        "model": "workers-ai glm-5.3 (ai/v1)"})
    return {"diagnose": verdict, "recherche": recherche}


def wf_part_research(job):
    p = job.get("payload") or {}
    q = p.get("query") or p.get("part") or ""
    vehicle = p.get("vehicle") or {}
    hits, prov = websearch(f'{q} {vehicle.get("brand","")} {vehicle.get("model","")} Teilenummer OE Nummer Original Ersatzteil', 8)
    xf = api("GET", "/api/parts/crossref?q=" + urllib.parse.quote(q))
    return {"anfrage": q, "suchmaschine": prov, "webtreffer": hits, "crossref": xf.get("parts", [])}


def wf_price_check(job):
    p = job.get("payload") or {}
    q = p.get("query") or p.get("part_number") or ""
    res = {"anfrage": q, "ebay": ebay_prices(q) or "eBay nicht konfiguriert (EBAY_CLIENT_ID/SECRET)"}
    return res


def wf_web_research(job):
    p = job.get("payload") or {}
    q = p.get("query") or ""
    hits, prov = websearch(q, 8)
    for h in hits[:4]:
        try:
            h["seiten_text"] = http_get(h["url"], timeout=15)[:3000]
        except Exception:
            pass
    return {"anfrage": q, "suchmaschine": prov, "treffer": hits}


def wf_service_research(job):
    p = job.get("payload") or {}
    veh = p.get("vehicle") or {}
    q = f'{veh.get("brand","")} {veh.get("model","")} {veh.get("engine_code","")} Wartungsintervalle Intervall Oelmenge Filter'
    hits, prov = websearch(q, 8)
    return {"anfrage": q, "suchmaschine": prov, "treffer": hits,
            "hinweis": "Ergebnisse in knowledge/service/plans.json uebernehmen (kuratiert)."}


def wf_enginecode_research(job):
    p = job.get("payload") or {}
    code = p.get("code") or ""
    hits, prov = websearch(f"Motorcode {code} Hubraum kW Oelmenge Freigabe", 8)
    return {"motorcode": code, "suchmaschine": prov, "treffer": hits}


WORKFLOWS = {
    "ai-diagnose": wf_ai_diagnose,
    "part-research": wf_part_research,
    "price-check": wf_price_check,
    "web-research": wf_web_research,
    "service-research": wf_service_research,
    "enginecode-research": wf_enginecode_research,
}


def main():
    env_file()
    print(f"[kfz-worker] pollt {ZENTRALE} alle {POLL_S}s — Workflows: {', '.join(WORKFLOWS)}")
    while True:
        try:
            r = api("POST", "/api/jobs/claim", {"types": list(WORKFLOWS)})
            job = r.get("job")
            if not job:
                time.sleep(POLL_S); continue
            t = job.get("type"); jid = job.get("id")
            print(f"[job {jid}] {t} start")
            try:
                payload = json.loads(job.get("payload_json") or "{}")
                job["payload"] = payload
                res = WORKFLOWS[t](job)
                api("POST", f"/api/jobs/{jid}/result", {"result": res})
                print(f"[job {jid}] {t} OK")
            except Exception as e:
                api("POST", f"/api/jobs/{jid}/result", {"error": str(e)[:500]})
                print(f"[job {jid}] {t} FEHLER: {e}", file=sys.stderr)
        except KeyboardInterrupt:
            print("bye"); return
        except Exception as e:
            print(f"[poll] {e}", file=sys.stderr)
            time.sleep(POLL_S * 2)


if __name__ == "__main__":
    main()
