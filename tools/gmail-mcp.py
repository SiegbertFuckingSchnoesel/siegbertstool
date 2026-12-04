#!/usr/bin/env python3
"""KFZ — Gmail-MCP-Server (stdio, JSON-RPC 2.0, MCP-Spec 2024-11-05).

Google-Plugin-Teil 2: registrierfaehiger MCP-Server, damit jeder Agent der
Infrastruktur (Telefon, Pi, Portal) Mails ueber das Google-Konto senden kann.

Credentials (nie im Repo): ~/.config/kfz/gmail.json (chmod 600)
  { "user": "user@example.com", "app_password": "xxxx xxxx xxxx xxxx" }

Tools:
  gmail_status() -> Login-Test ohne Versand
  gmail_send(to, subject, body, cc?, bcc?, reply_to?) -> Versand

Aufruf durch die Bridge (mcp-proxy) oder direkt:
  python3 gmail-mcp.py      (stdio-MCP)
"""
import json
import os
import smtplib
import ssl
import sys
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

CRED_PATH = os.path.expanduser("~/.config/kfz/gmail.json")
SMTP_HOST = "smtp.gmail.com"
SMTP_PORT = 587

PROTOCOL = "2024-11-05"
TOOLS = [
    {
        "name": "gmail_status",
        "description": "Prueft Gmail-SMTP-Login (App-Passwort) ohne Versand. Liefert LOGIN-OK oder Fehler.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "gmail_send",
        "description": "Sendet eine E-Mail ueber das konfigurierte Google-Konto (smtp.gmail.com:587 STARTTLS).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "to": {"type": "string", "description": "Empfaenger (mehrere mit Komma)"},
                "subject": {"type": "string"},
                "body": {"type": "string", "description": "Klartext der Nachricht"},
                "cc": {"type": "string"},
                "bcc": {"type": "string"},
                "reply_to": {"type": "string"},
            },
            "required": ["to", "subject", "body"],
        },
    },
]


def load_creds():
    if not os.path.exists(CRED_PATH):
        raise RuntimeError("gmail.json fehlt (%s)" % CRED_PATH)
    st = os.stat(CRED_PATH)
    if st.st_mode & 0o077:
        raise RuntimeError("gmail.json zu offen — chmod 600 noetig")
    d = json.load(open(CRED_PATH, encoding="utf-8"))
    d["app_password"] = d.get("app_password", "").replace(" ", "")
    if not d.get("user") or not d["app_password"]:
        raise RuntimeError("gmail.json unvollstaendig")
    return d


def smtp_connect(creds):
    ctx = ssl.create_default_context()
    s = smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=25)
    s.ehlo()
    s.starttls(context=ctx)
    s.ehlo()
    s.login(creds["user"], creds["app_password"])
    return s


def tool_status(_args):
    try:
        c = load_creds()
        s = smtp_connect(c)
        s.quit()
        return "LOGIN-OK %s" % c["user"]
    except Exception as e:  # noqa: BLE001
        return "LOGIN-FEHLER: %s" % e


def tool_send(args):
    try:
        c = load_creds()
        msg = EmailMessage()
        msg["From"] = c["user"]
        msg["To"] = args["to"]
        if args.get("cc"):
            msg["Cc"] = args["cc"]
        if args.get("bcc"):
            msg["Bcc"] = args["bcc"]
        if args.get("reply_to"):
            msg["Reply-To"] = args["reply_to"]
        msg["Subject"] = args["subject"]
        msg["Date"] = formatdate(localtime=True)
        msg["Message-ID"] = make_msgid(domain="schmapfel.app")
        msg.set_content(args["body"])
        s = smtp_connect(c)
        s.send_message(msg)
        s.quit()
        return "SENT an %s | Betreff: %s" % (args["to"], args["subject"])
    except Exception as e:  # noqa: BLE001
        return "SEND-FEHLER: %s" % e


def rpc_result(rid, result):
    return {"jsonrpc": "2.0", "id": rid, "result": result}


def rpc_error(rid, code, message):
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}}


def main():
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue
        rid = req.get("id")
        m = req.get("method")
        if m == "initialize":
            res = rpc_result(rid, {
                "protocolVersion": PROTOCOL,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "kfz-gmail", "version": "1.0.0"},
            })
        elif m == "notifications/initialized" or rid is None:
            continue
        elif m == "tools/list":
            res = rpc_result(rid, {"tools": TOOLS})
        elif m == "tools/call":
            name = req.get("params", {}).get("name")
            args = req.get("params", {}).get("arguments", {})
            if name == "gmail_status":
                res = rpc_result(rid, {"content": [{"type": "text", "text": tool_status(args)}]})
            elif name == "gmail_send":
                res = rpc_result(rid, {"content": [{"type": "text", "text": tool_send(args)}]})
            else:
                res = rpc_error(rid, -32601, "Unbekanntes Tool: %s" % name)
        else:
            res = rpc_error(rid, -32601, "Unbekannte Methode: %s" % m)
        out.write(json.dumps(res) + "\n")
        out.flush()


if __name__ == "__main__":
    main()
