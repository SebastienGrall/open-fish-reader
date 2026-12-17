from __future__ import annotations

import sqlite3

# Périodes d'arrêt ou de dysfonctionnement des dispositifs, saisies pendant le
# dépouillement (ex. nettoyage de la vitre vu dans la vidéo), et leur export
# vers la table t_periodefonctdispositif_per de STACOMI.
# stop_type = code tar_code de STACOMI : 2 arrêt ponctuel, 3 arrêt pour
# maintenance, 4 dysfonctionnement, 5 non connu. ended_at NULL : en cours.
DEVICE_PERIOD_SCHEMA = """
CREATE TABLE IF NOT EXISTS device_periods (
    id INTEGER PRIMARY KEY,
    period_uuid TEXT NOT NULL UNIQUE,
    station_id INTEGER NOT NULL REFERENCES stations(id) ON DELETE RESTRICT,
    stop_type TEXT NOT NULL CHECK (stop_type IN ('2', '3', '4', '5')),
    started_at TEXT NOT NULL,
    ended_at TEXT,
    on_crossing_device INTEGER NOT NULL DEFAULT 0 CHECK (on_crossing_device IN (0, 1)),
    on_counting_device INTEGER NOT NULL DEFAULT 1 CHECK (on_counting_device IN (0, 1)),
    comment TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CHECK (ended_at IS NULL OR ended_at > started_at),
    CHECK (on_crossing_device = 1 OR on_counting_device = 1)
);
CREATE INDEX IF NOT EXISTS idx_device_periods_station_time
    ON device_periods(station_id, started_at);

CREATE TABLE IF NOT EXISTS device_period_exports (
    id INTEGER PRIMARY KEY,
    period_uuid TEXT NOT NULL,
    database_label TEXT NOT NULL,
    dis_identifiant INTEGER NOT NULL,
    exported_values TEXT NOT NULL,
    exported_at TEXT NOT NULL,
    change_kind TEXT CHECK (change_kind IS NULL OR change_kind IN ('modified', 'deleted')),
    changed_at TEXT,
    UNIQUE(period_uuid, database_label, dis_identifiant)
);
CREATE INDEX IF NOT EXISTS idx_device_period_exports_period
    ON device_period_exports(period_uuid);
"""


def migrate_to_v16(connection: sqlite3.Connection) -> None:
    """Ajoute les périodes de fonctionnement des dispositifs, et donne 1 mm de
    précision aux relations taille / pixel qui n'en ont pas."""
    connection.executescript(DEVICE_PERIOD_SCHEMA)
    columns = {row[1] for row in connection.execute("PRAGMA table_info(size_calibrations)")}
    if "precision_mm" in columns:
        connection.execute(
            "UPDATE size_calibrations SET precision_mm = 1 WHERE precision_mm IS NULL"
        )
