#!/bin/bash
# db-dedup-nas0.sh — KFZ-Datenhygiene auf nas0 (root via Unix-Socket, wie db-provision-nas0.sh)
# Laeuft als user auf nas0. sudo-rs: Passwort pro Aufruf via stdin (-S), kein `sudo -v`.
#
#   bash scripts/db-dedup-nas0.sh
#
# 1) vehicles_db: DISTINCT-Rebuild (Create-Rename-Swap, identisch zum Schema in nas/schema.sql)
# 2) knowledge_docs: Dedup je (category,title) ueber materialisierte Keep-Liste (kein O(n^2)-Join).
#    Duplikate sind reine Re-Import-Kopien (2026-11-30 verifiziert: 0 Gruppen mit >1 Quelle/Inhalt),
#    daher keep=MIN(id) aequivalent zu keep=MAX(id).
# Vor jedem Lauf: Snapshots bak_<datum>_*. Zurueckbleiben koennen sie nach Sichtpruefung geloescht werden.
set -u
SOCK=/nas/pi-coder/databases/bgbrthr-mariadb/run/mysql.sock
STAMP=$(date +%Y%m%d)
mysqlq() { cat ~/.sudopw | sudo -S -p "" mysql -S "$SOCK" -uroot kfz "$@"; }

echo "== Snapshots =="
mysqlq -e "CREATE TABLE IF NOT EXISTS bak_${STAMP}_vehicles_db AS SELECT * FROM vehicles_db;
CREATE TABLE IF NOT EXISTS bak_${STAMP}_knowledge_docs AS SELECT * FROM knowledge_docs;" \
  || echo "Warnung: Snapshot fehlgeschlagen (vorhanden?)"

echo "== vehicles_db DISTINCT-Rebuild =="
if mysqlq -e "CREATE TABLE vehicles_db_d AS SELECT DISTINCT kind,make_slug,make_name,model_slug,model_name,body_types,countries,popularity,lifecycle,year_start,year_end FROM vehicles_db;"; then
  mysqlq -e "RENAME TABLE vehicles_db TO vehicles_db_alt, vehicles_db_d TO vehicles_db; DROP TABLE vehicles_db_alt;"
  echo "vehicles_db: OK"
else
  echo "vehicles_db: Rebuild nicht moeglich (Leftover vehicles_db_d pruefen oder schon erledigt)"
fi

echo "== knowledge_docs Keep-Liste =="
mysqlq -e "DROP TABLE IF EXISTS kd_keep; CREATE TABLE kd_keep AS SELECT MIN(id) AS keep_id FROM knowledge_docs GROUP BY category, title;"
mysqlq -e "ALTER TABLE kd_keep ADD PRIMARY KEY (keep_id);"

echo "== Chunk-Loeschung =="
for i in $(seq 1 20); do
  R=$(mysqlq -N -e "DELETE FROM knowledge_docs WHERE id NOT IN (SELECT keep_id FROM kd_keep) LIMIT 20000; SELECT ROW_COUNT();")
  echo "Chunk $i: $R entfernt"
  [ "$R" = "0" ] && break
  sleep 2
done
mysqlq -e "DROP TABLE kd_keep;"

echo "== Ergebnis =="
mysqlq -e "ANALYZE TABLE knowledge_docs; ANALYZE TABLE vehicles_db;"
mysqlq -N -e "SELECT (SELECT COUNT(*) FROM knowledge_docs) wissen, (SELECT COUNT(*) FROM vehicles_db) modelle, (SELECT COUNT(*) FROM kba_typen) kba;
SELECT COUNT(*) FROM (SELECT category,title FROM knowledge_docs GROUP BY category,title HAVING COUNT(*)>1) x;"
