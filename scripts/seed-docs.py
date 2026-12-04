#!/usr/bin/env python3
"""KFZ — seed-docs.py: Markdown-Wissen (knowledge/repair, service, REVERSE-ENGINEERING ...)
in die Volltextsuche (knowledge_docs) importieren. Idempotent per (category,title)."""
import os
import re
import sys

import pymysql

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
KNOW = os.path.join(ROOT, "knowledge")


def env():
    d = {}
    p = os.path.expanduser("~/.config/kfz/kfz.env")
    if os.path.exists(p):
        for line in open(p, encoding="utf-8"):
            m = re.match(r"\s*([A-Z_][A-Z0-9_]*)\s*=\s*(.*)", line)
            if m:
                d[m.group(1)] = m.group(2).strip()
    return d


def main():
    e = env()
    conn = pymysql.connect(host=e.get("KFZ_DB_HOST", "127.0.0.1"), port=int(e.get("KFZ_DB_PORT", "33007")),
                            user=e.get("KFZ_DB_USER", "kfz_app"), password=e.get("KFZ_DB_PASS", ""),
                            database=e.get("KFZ_DB_NAME", "kfz"), charset="utf8mb4")
    cur = conn.cursor()
    n = 0
    for base, _, files in os.walk(KNOW):
        for f in files:
            if not f.endswith(".md"):
                continue
            path = os.path.join(base, f)
            rel = os.path.relpath(path, KNOW)
            cat = rel.split(os.sep)[0]
            title = f[:-3]
            content = open(path, encoding="utf-8").read()
            cur.execute(
                "INSERT INTO knowledge_docs (category, title, content, source, tags) VALUES (%s,%s,%s,%s,%s)",
                (cat, title, content, "knowledge/" + rel, cat))
            n += 1
    conn.commit()
    conn.close()
    print(f"seed-docs: {n} Markdown-Dokumente in knowledge_docs importiert")


if __name__ == "__main__":
    main()
