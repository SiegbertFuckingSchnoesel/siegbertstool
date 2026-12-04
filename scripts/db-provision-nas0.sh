#!/bin/bash
# KFZ — DB-Provisionierung auf nas0 (einmalig; laeuft als user auf nas0 mit sudo)
# Erstellt: Datenbank `kfz`, CRUD-User `kfz_app` (kein DDL), traegt das Passwort
# additiv in credentials.json ein (Backup .bak-kfz) und spielt nas/schema.sql ein.
# Passwort wird NIE ausgegeben.
set -euo pipefail
SOCK=/nas/pi-coder/databases/bgbrthr-mariadb/run/mysql.sock
CRED=/nas/pi-coder/databases/bgbrthr-mariadb/credentials.json
SUDOPW=$(cat ~/.sudopw)
qm() { echo "$SUDOPW" | sudo -S -p "" mysql -S "$SOCK" -uroot "$@" 2>/dev/null; }

echo "== Passwort generieren + credentials.json ergaenzen (additiv) =="
python3 - <<'PYEOF'
import json, secrets, shutil, string
p = "/nas/pi-coder/databases/bgbrthr-mariadb/credentials.json"
try:
    d = json.load(open(p))
except FileNotFoundError:
    d = {}
if "kfz_app" not in d:
    alpha = string.ascii_letters + string.digits
    d["kfz_app"] = {"password": "k" + "".join(secrets.choice(alpha) for _ in range(31)), "note": "KFZ-Zentrale CRUD-User (nur kfz-DB)"}
    shutil.copy(p, p + ".bak-kfz")  # additive Sicherung, nichts wird ueberschrieben
    json.dump(d, open(p, "w"), indent=2, ensure_ascii=False)
    print("credentials.json: kfz_app hinzugefuegt (Backup .bak-kfz angelegt)")
else:
    print("credentials.json: kfz_app vorhanden")
PYEOF

echo "== Datenbank + User anlegen =="
qm -e "CREATE DATABASE IF NOT EXISTS kfz CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
PW=$(python3 -c "import json; print(json.load(open('$CRED'))['kfz_app']['password'])")
qm -e "CREATE USER IF NOT EXISTS 'kfz_app'@'%' IDENTIFIED BY '$PW'"
qm -e "ALTER USER 'kfz_app'@'%' IDENTIFIED BY '$PW'" 2>/dev/null || true
qm -e "GRANT SELECT, INSERT, UPDATE, DELETE ON kfz.* TO 'kfz_app'@'%'"
qm -e "FLUSH PRIVILEGES"
echo "kfz + kfz_app: OK"

echo "== Schema einspielen =="
echo "$SUDOPW" | sudo -S -p "" mysql -S "$SOCK" -uroot kfz < "$(dirname "$0")/../nas/schema.sql"
echo "Schema: OK"
qm -e "SELECT COUNT(*) AS tabellen FROM information_schema.tables WHERE table_schema='kfz'"
