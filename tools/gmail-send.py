#!/usr/bin/env python3
"""KFZ — Gmail-Versand (CLI). Google-Plugin-Teil 1: einfacher Sender.

Credentials: ~/.config/kfz/gmail.json (chmod 600, NIE committen):
  { "user": "user@example.com",
    "app_password": "xxxx xxxx xxxx xxxx" }

Versand ueber smtp.gmail.com:587 STARTTLS mit Google-App-Passwort.
Nutzung:
  gmail-send.py --to user@example.com --subject "..." --body-file mail.txt [--cc ...] [--bcc ...]
  gmail-send.py --status      # Login-Test ohne Versand
"""
import argparse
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


def load_creds():
    if not os.path.exists(CRED_PATH):
        sys.exit("FEHLER: %s fehlt (chmod 600, Format siehe Kopf)" % CRED_PATH)
    st = os.stat(CRED_PATH)
    if st.st_mode & 0o077:
        sys.exit("FEHLER: %s zu offen (chmod 600 noetig)" % CRED_PATH)
    with open(CRED_PATH, encoding="utf-8") as f:
        d = json.load(f)
    if not d.get("user") or not d.get("app_password"):
        sys.exit("FEHLER: user/app_password fehlen in %s" % CRED_PATH)
    # Google-App-Passaesse: Leerzeichen optional
    d["app_password"] = d["app_password"].replace(" ", "")
    return d


def connect(creds):
    ctx = ssl.create_default_context()
    s = smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=25)
    s.ehlo()
    s.starttls(context=ctx)
    s.ehlo()
    s.login(creds["user"], creds["app_password"])
    return s


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--to", required=False)
    ap.add_argument("--cc", default="")
    ap.add_argument("--bcc", default="")
    ap.add_argument("--reply-to", default="")
    ap.add_argument("--subject", default="")
    ap.add_argument("--body", default=None, help="Text; wenn nicht gesetzt, wird stdin gelesen")
    ap.add_argument("--body-file", default=None)
    ap.add_argument("--status", action="store_true", help="Nur Login-Test")
    a = ap.parse_args()

    creds = load_creds()
    if a.status:
        s = connect(creds)
        s.quit()
        print("LOGIN-OK %s" % creds["user"])
        return

    if not a.to:
        sys.exit("FEHLER: --to erforderlich")
    body = a.body
    if body is None and a.body_file:
        with open(a.body_file, encoding="utf-8") as f:
            body = f.read()
    if body is None:
        body = sys.stdin.read()

    msg = EmailMessage()
    msg["From"] = creds["user"]
    msg["To"] = a.to
    if a.cc:
        msg["Cc"] = a.cc
    if a.reply_to:
        msg["Reply-To"] = a.reply_to
    msg["Subject"] = a.subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain="schmapfel.app")
    msg.set_content(body)

    s = connect(creds)
    s.send_message(msg)
    s.quit()
    print("SENT an %s | Betreff: %s" % (a.to, a.subject))


if __name__ == "__main__":
    main()
