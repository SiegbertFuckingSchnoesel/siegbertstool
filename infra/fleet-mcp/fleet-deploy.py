#!/usr/bin/env python3
"""fleet-deploy.py — laedt infra/fleet-mcp/worker.js als Worker `bgbrthr-fleet`
(Multipart-PUT), aktiviert workers.dev und setzt die Secrets FLEET_KEY (frisch
generiert) und JARVIS_UI_KEY (aus ~/jarvis-voice/jarvis_ui_key.txt).
Laeuft auf rpi8g; Secrets erscheinen nie im Log.

Danach: Portal-Registrierung mit fleet-portal-register.sh (liest FLEET_KEY aus Datei).
"""
import json, os, secrets, string, sys, urllib.request, urllib.error

TOKEN_FILE = os.path.expanduser("~/jarvis-voice/cloudflare_token.txt")
JARVIS_KEY_FILE = os.path.expanduser("~/jarvis-voice/jarvis_ui_key.txt")
FLEET_KEY_FILE = os.path.expanduser("~/jarvis-voice/fleet_ui_key.txt")
ACCOUNT = "06da7ab3e0cc162de6063482383bf928"
SCRIPT = "bgbrthr-fleet"
HERE = os.path.dirname(os.path.abspath(__file__))
CODE_FILE = os.path.join(HERE, "worker.js")

tok = open(TOKEN_FILE).read().strip()
code = open(CODE_FILE, encoding="utf-8").read()

# FLEET_KEY einmalig erzeugen und 0600 ablegen
def gen_key():
    alpha = string.ascii_letters + string.digits
    return "fk_" + "".join(secrets.choice(alpha) for _ in range(40))

if os.path.exists(FLEET_KEY_FILE):
    fleet_key = open(FLEET_KEY_FILE).read().strip()
else:
    fleet_key = gen_key()
    fd = os.open(FLEET_KEY_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.write(fd, fleet_key.encode()); os.close(fd)

def put_secret(name, value):
    body = json.dumps({"name": name, "text": value, "type": "secret_text"}).encode()
    req = urllib.request.Request(
        f"https://api.cloudflare.com/client/v4/accounts/{ACCOUNT}/workers/scripts/{SCRIPT}/secrets",
        data=body,
        headers={"Authorization": "Bearer " + tok, "Content-Type": "application/json"},
        method="PUT")
    with urllib.request.urlopen(req, timeout=60) as r:
        d = json.load(r)
    print(f"Secret {name}:", "OK" if d.get("success") else "FEHLER")

metadata = {
    "main_module": "worker.js",
    "compatibility_date": "2026-11-01",
    "bindings": [],
    "annotations": {"workers/tag": "fleet-" + os.environ.get("FLEET_TAG", "manual"),
                    "workers/message": "fleet-deploy.py (bgbrthr-Fleet-MCP)"},
}

boundary = "----bgbrthrfleet" + str(len(code))
parts = []
parts.append("--" + boundary + "\r\n"
             'Content-Disposition: form-data; name="metadata"\r\n'
             "Content-Type: application/json\r\n\r\n"
             + json.dumps(metadata) + "\r\n")
parts.append("--" + boundary + "\r\n"
             'Content-Disposition: form-data; name="worker.js"; filename="worker.js"\r\n'
             "Content-Type: application/javascript+module\r\n\r\n"
             + code + "\r\n")
parts.append("--" + boundary + "--\r\n")
body = "".join(parts).encode("utf-8")

req = urllib.request.Request(
    f"https://api.cloudflare.com/client/v4/accounts/{ACCOUNT}/workers/scripts/{SCRIPT}",
    data=body,
    headers={"Authorization": "Bearer " + tok,
             "Content-Type": "multipart/form-data; boundary=" + boundary},
    method="PUT")
try:
    with urllib.request.urlopen(req, timeout=120) as r:
        data = json.load(r)
    print("Upload:", "OK" if data.get("success") else "FEHLER",
          "| Version:", str((data.get("result") or {}).get("id"))[:24])
    if not data.get("success"):
        print(json.dumps(data.get("errors"))[:600]); sys.exit(1)
except urllib.error.HTTPError as e:
    print("HTTP", e.code, e.read(400).decode(errors="replace")); sys.exit(1)

# workers.dev-Subdomain aktivieren
req = urllib.request.Request(
    f"https://api.cloudflare.com/client/v4/accounts/{ACCOUNT}/workers/scripts/{SCRIPT}/subdomain",
    data=json.dumps({"enabled": True}).encode(),
    headers={"Authorization": "Bearer " + tok, "Content-Type": "application/json"},
    method="POST")
try:
    with urllib.request.urlopen(req, timeout=60) as r:
        d = json.load(r)
    print("workers.dev:", "OK" if d.get("success") else "FEHLER")
except urllib.error.HTTPError as e:
    print("workers.dev HTTP", e.code, e.read(200).decode(errors="replace"))

# Secrets setzen
put_secret("FLEET_KEY", fleet_key)
if os.path.exists(JARVIS_KEY_FILE):
    put_secret("JARVIS_UI_KEY", open(JARVIS_KEY_FILE).read().strip())
else:
    print("WARNUNG: jarvis_ui_key.txt fehlt — JARVIS_UI_KEY nicht gesetzt")

print("FLEET_KEY liegt in:", FLEET_KEY_FILE, "(chmod 600, nicht committen)")
