-- KFZ — MariaDB-Schema (NAS: bgbrthr-project-mariadb, Datenbank `kfz`)
-- Provisionierung: siehe scripts/db-provision-nas0.sh
-- CRUD-User: kfz_app (kein DDL — Schema aendert nur Root ueber diesen File)

CREATE TABLE IF NOT EXISTS vehicles (
  id INT AUTO_INCREMENT PRIMARY KEY,
  vin VARCHAR(17) NULL,
  hsn VARCHAR(4) NULL,
  tsn VARCHAR(4) NULL,
  brand VARCHAR(64) NOT NULL DEFAULT '',
  model VARCHAR(64) NOT NULL DEFAULT '',
  variant VARCHAR(128) NOT NULL DEFAULT '',
  engine_code VARCHAR(24) NULL,
  fuel VARCHAR(24) NULL,
  power_kw SMALLINT UNSIGNED NULL,
  displacement_cm3 INT UNSIGNED NULL,
  gearbox VARCHAR(64) NULL,
  body VARCHAR(24) NULL,
  year_first_reg DATE NULL,
  color VARCHAR(32) NULL,
  license_plate VARCHAR(16) NULL,
  km_current INT UNSIGNED NOT NULL DEFAULT 0,
  status ENUM('aktiv','ruht','verkauft','verschrottet') NOT NULL DEFAULT 'aktiv',
  notes TEXT,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uk_vin (vin),
  KEY idx_hsn_tsn (hsn, tsn),
  KEY idx_brand (brand),
  KEY idx_engine (engine_code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS owners (
  id INT AUTO_INCREMENT PRIMARY KEY,
  name VARCHAR(128) NOT NULL,
  relation VARCHAR(64) NULL,
  contact VARCHAR(255) NULL,
  notes TEXT,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS vehicle_owners (
  id INT AUTO_INCREMENT PRIMARY KEY,
  vehicle_id INT NOT NULL,
  owner_id INT NOT NULL,
  valid_from DATE NULL,
  valid_until DATE NULL,
  KEY idx_v (vehicle_id),
  KEY idx_o (owner_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS odometer_log (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  vehicle_id INT NOT NULL,
  km INT UNSIGNED NOT NULL,
  ts TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  source VARCHAR(32) NOT NULL DEFAULT 'manuell',
  KEY idx_v_ts (vehicle_id, ts)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS dtc_events (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  vehicle_id INT NOT NULL,
  session_id BIGINT NULL,
  ts TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  km INT UNSIGNED NULL,
  ecu VARCHAR(48) NOT NULL DEFAULT 'EGS/OBD',
  code VARCHAR(8) NOT NULL,
  status VARCHAR(24) NOT NULL DEFAULT 'aktiv',
  description TEXT,
  freeze_json MEDIUMTEXT,
  cleared_at TIMESTAMP NULL,
  KEY idx_v_ts (vehicle_id, ts),
  KEY idx_code (code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS work_log (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  vehicle_id INT NOT NULL,
  ts TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  km INT UNSIGNED NULL,
  type ENUM('wartung','reparatur','diagnose','codierung','tuning','einbau','sonstiges') NOT NULL DEFAULT 'sonstiges',
  title VARCHAR(255) NOT NULL,
  description MEDIUMTEXT,
  parts_json MEDIUMTEXT,
  cost_eur DECIMAL(10,2) NULL,
  labor_min INT NULL,
  performed_by VARCHAR(64) NULL,
  KEY idx_v_ts (vehicle_id, ts)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS service_rules (
  id INT AUTO_INCREMENT PRIMARY KEY,
  vehicle_id INT NOT NULL,
  task VARCHAR(128) NOT NULL,
  interval_km INT UNSIGNED NULL,
  interval_months INT UNSIGNED NULL,
  last_km INT UNSIGNED NULL,
  last_date DATE NULL,
  notes TEXT,
  KEY idx_v (vehicle_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS obd_sessions (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  vehicle_id INT NULL,
  ts_start TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  ts_end TIMESTAMP NULL,
  transport VARCHAR(24) NOT NULL DEFAULT 'demo',
  protocol VARCHAR(24) NULL,
  ecus_json TEXT,
  dtc_count INT NOT NULL DEFAULT 0,
  notes TEXT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS live_sessions (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  vehicle_id INT NULL,
  obd_session_id BIGINT NULL,
  ts_start TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  ts_end TIMESTAMP NULL,
  pids_json TEXT,
  sample_rate INT NOT NULL DEFAULT 2,
  label VARCHAR(64) NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Hochvolumen-Tabelle: Worker raeumt aelter als X Tage auf (Retention in Einstellungen)
CREATE TABLE IF NOT EXISTS live_samples (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  live_session_id BIGINT NOT NULL,
  ts TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  pid VARCHAR(8) NOT NULL,
  val DOUBLE NOT NULL,
  KEY idx_s_ts (live_session_id, ts),
  KEY idx_pid (pid)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS actuator_log (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  vehicle_id INT NULL,
  ts TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  ecu VARCHAR(48) NOT NULL,
  actuator VARCHAR(64) NOT NULL,
  command VARCHAR(16) NOT NULL,
  value VARCHAR(32) NULL,
  result VARCHAR(32) NOT NULL,
  confirmed_by VARCHAR(64) NULL,
  session_id BIGINT NULL,
  KEY idx_v_ts (vehicle_id, ts)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS coding_backups (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  vehicle_id INT NULL,
  ecu VARCHAR(48) NOT NULL,
  ts TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  label VARCHAR(128) NULL,
  data MEDIUMBLOB,
  checksum CHAR(64) NULL,
  size_bytes INT UNSIGNED NULL,
  KEY idx_v (vehicle_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS coding_log (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  vehicle_id INT NULL,
  ts TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  ecu VARCHAR(48) NOT NULL,
  operation VARCHAR(24) NOT NULL,
  key_name VARCHAR(128) NULL,
  before_value VARCHAR(255) NULL,
  after_value VARCHAR(255) NULL,
  backup_id BIGINT NULL,
  ok TINYINT(1) NOT NULL DEFAULT 0,
  detail MEDIUMTEXT,
  KEY idx_v_ts (vehicle_id, ts)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS kennfeld_maps (
  id INT AUTO_INCREMENT PRIMARY KEY,
  vehicle_id INT NULL,
  ecu VARCHAR(48) NOT NULL,
  map_id VARCHAR(64) NOT NULL,
  name VARCHAR(128) NOT NULL,
  axis_json MEDIUMTEXT,
  data_json MEDIUMBLOB,
  version INT NOT NULL DEFAULT 1,
  source VARCHAR(24) NOT NULL DEFAULT 'backup',
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY idx_v_map (vehicle_id, map_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS kennfeld_presets (
  id INT AUTO_INCREMENT PRIMARY KEY,
  vehicle_id INT NULL,
  preset VARCHAR(24) NOT NULL,
  map_id VARCHAR(64) NULL,
  params_json MEDIUMTEXT,
  guard_json MEDIUMTEXT,
  score_json MEDIUMTEXT,
  status ENUM('entwurf','aktiv','zurueckgesetzt','verworfen') NOT NULL DEFAULT 'entwurf',
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  applied_at TIMESTAMP NULL,
  KEY idx_v (vehicle_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS kennfeld_eval (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  preset_id BIGINT NOT NULL,
  ts TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  metric VARCHAR(48) NOT NULL,
  value DOUBLE NOT NULL,
  verdict VARCHAR(16) NOT NULL,
  note TEXT,
  KEY idx_p_ts (preset_id, ts)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS parts (
  id INT AUTO_INCREMENT PRIMARY KEY,
  vehicle_id INT NULL,
  part_number VARCHAR(48) NOT NULL,
  oem_number VARCHAR(48) NULL,
  name VARCHAR(255) NOT NULL,
  manufacturer VARCHAR(64) NULL,
  category VARCHAR(64) NULL,
  notes TEXT,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY idx_pn (part_number),
  KEY idx_v (vehicle_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS part_prices (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  part_id INT NOT NULL,
  shop VARCHAR(64) NOT NULL,
  price DECIMAL(10,2) NOT NULL,
  currency CHAR(3) NOT NULL DEFAULT 'EUR',
  url VARCHAR(512) NULL,
  availability VARCHAR(64) NULL,
  ts TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY idx_p_ts (part_id, ts)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS jobs (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  type VARCHAR(48) NOT NULL,
  payload_json MEDIUMTEXT,
  status ENUM('queued','running','done','failed') NOT NULL DEFAULT 'queued',
  priority TINYINT NOT NULL DEFAULT 5,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  started_at TIMESTAMP NULL,
  finished_at TIMESTAMP NULL,
  result_json MEDIUMTEXT,
  error TEXT,
  KEY idx_status (status),
  KEY idx_type (type)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS diagnoses (
  id INT AUTO_INCREMENT PRIMARY KEY,
  vehicle_id INT NULL,
  job_id BIGINT NULL,
  dtc_json MEDIUMTEXT,
  params_json MEDIUMTEXT,
  context_json MEDIUMTEXT,
  research_json MEDIUMTEXT,
  verdict_json MEDIUMTEXT,
  reasoning MEDIUMTEXT,
  model VARCHAR(64) NULL,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY idx_v (vehicle_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS knowledge_docs (
  id INT AUTO_INCREMENT PRIMARY KEY,
  category VARCHAR(48) NOT NULL,
  title VARCHAR(255) NOT NULL,
  content MEDIUMTEXT NOT NULL,
  source VARCHAR(255) NULL,
  tags VARCHAR(255) NULL,
  ts TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY idx_cat (category),
  FULLTEXT KEY ft_title (title),
  FULLTEXT KEY ft_content (content)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS settings (
  k VARCHAR(64) PRIMARY KEY,
  v MEDIUMTEXT,
  ts TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---- Import-Tabellen (offene Datensaetze, scripts/import-data.py) ----
CREATE TABLE IF NOT EXISTS vehicles_db (
  kind text, make_slug text, make_name text, model_slug text, model_name text,
  body_types text, countries text, popularity smallint, lifecycle text,
  year_start text, year_end text
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS kba_typen (
  hsn varchar(8), tsn varchar(12), hersteller text, handelsname text,
  bestand text, zeile text
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---- Wikidata-Modelljahre (add-copyright-sources.py --wikidata, CC0) ----
CREATE TABLE IF NOT EXISTS wikidata_models (
  qid varchar(64), label text, manufacturer text, inception text, discontinued text,
  mass_kg text, length_mm text, width_mm text, height_mm text, license varchar(12)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---- Diagnose-Paket (scripts/build_diag_pack.py; DBC-Matrizen aus opendbc, MIT) ----
CREATE TABLE IF NOT EXISTS can_messages (
  brand text, bus text, source_file text, can_id_hex varchar(12), can_id int unsigned,
  message text, dlc text, sender text
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS can_signals (
  brand text, bus text, source_file text, can_id_hex varchar(12), signal_name text,
  start_bit text, length_bits text, byte_order varchar(16), sign varchar(4),
  factor text, offset_value text, min text, max text, unit text, role varchar(24), receivers text
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---- ODX-Extraktion (build_diag_pack.py mit odxtools; PDX unter diag_pack/odx) ----
CREATE TABLE IF NOT EXISTS odx_ecus (
  source_pdx text, container text, ecu text, layer_type text,
  recv_id_hex varchar(12), recv_id text, send_id_hex varchar(12), send_id text,
  func_req_id_hex varchar(12), func_req_id text, state_charts text
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS odx_services (
  source_pdx text, ecu text, service text, semantic text, addressing varchar(16),
  sid_hex varchar(8), sid text, n_req_params text, n_pos_resp text, n_neg_resp text
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS odx_dids (
  source_pdx text, ecu text, service text, direction varchar(8),
  did_hex varchar(12), did text, param text
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS odx_routines (
  source_pdx text, ecu text, service text, routine_id_hex varchar(12),
  routine_id text, semantic text
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS odx_security (
  source_pdx text, ecu text, service text, level text, role varchar(8), semantic text
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS odx_conflicts (
  source_pdx text, ecu text, art text, diag_id_hex varchar(12), diag_id text,
  dbc_brand text, dbc_bus text, dbc_msg_id_hex varchar(12),
  dbc_msg_name text, dbc_source_file text
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---- SIS (geführte Fehlersuche nach ESI[tronic]/mega macs-Vorbild) ----
CREATE TABLE IF NOT EXISTS sis_procedures (
  id INT AUTO_INCREMENT PRIMARY KEY,
  vehicle_id INT NULL,
  vehicle_desc VARCHAR(255) NULL,
  system VARCHAR(64) NULL,           -- Motor | Getriebe | ABS | ...
  ecu VARCHAR(48) NULL,
  einstieg VARCHAR(32) NOT NULL,     -- dtc | symptom | wartung
  einstieg_text VARCHAR(500) NULL,   -- z. B. P0171 oder "ruckelt kalt"
  quelle VARCHAR(24) NOT NULL DEFAULT 'ki',  -- ki | kuratiert | esi-vorbild | megamac-vorbild | stakis-vorbild
  status VARCHAR(16) NOT NULL DEFAULT 'offen', -- offen | abgeschlossen | abgebrochen
  ergebnis TEXT NULL,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  finished_at TIMESTAMP NULL,
  KEY idx_v (vehicle_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS sis_steps (
  id INT AUTO_INCREMENT PRIMARY KEY,
  procedure_id INT NOT NULL,
  nr INT NOT NULL,
  text MEDIUMTEXT NOT NULL,          -- Pruefschritt-Anweisung
  messpunkt VARCHAR(255) NULL,       -- Wo messen/pruefen
  sollwert VARCHAR(255) NULL,        -- Sollwert/Bereich
  pruefmittel VARCHAR(128) NULL,     -- Multimeter | CLAMP | Manometer | Diagnosegeraet | Sichtpruefung
  entscheidung_json MEDIUMTEXT NULL, -- [{bedingung:'sollwert_erfuellt', weiter:5, sonst:6}] / {ergebnis:'...'}
  istwert VARCHAR(255) NULL,
  entscheidung VARCHAR(32) NULL,     -- ok | abweichend | offen
  ts_done TIMESTAMP NULL,
  KEY idx_p (procedure_id, nr)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
