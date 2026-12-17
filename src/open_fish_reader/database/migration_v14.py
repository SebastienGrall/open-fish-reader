from __future__ import annotations

import sqlite3

# Passages exportés vers une base STACOMI (contrôle des migrations).
# Le lien au passage se fait par son uuid (pas de clé étrangère) : la ligne est
# gardée quand le passage est supprimé, pour signaler la suppression à reporter
# dans la base STACOMI.
STACOMI_EXPORT_SCHEMA = """
CREATE TABLE IF NOT EXISTS stacomi_exports (
    id INTEGER PRIMARY KEY,
    passage_uuid TEXT NOT NULL,
    database_label TEXT NOT NULL,
    dc_identifiant INTEGER NOT NULL,
    ope_identifiant INTEGER NOT NULL,
    lot_identifiant INTEGER NOT NULL,
    sub_lot_identifiant INTEGER,
    exported_values TEXT NOT NULL,
    exported_at TEXT NOT NULL,
    change_kind TEXT CHECK (change_kind IS NULL OR change_kind IN ('modified', 'deleted')),
    changed_at TEXT,
    UNIQUE(passage_uuid, database_label)
);
CREATE INDEX IF NOT EXISTS idx_stacomi_exports_passage
    ON stacomi_exports(passage_uuid);
CREATE INDEX IF NOT EXISTS idx_stacomi_exports_change
    ON stacomi_exports(change_kind);
"""


def migrate_to_v14(connection: sqlite3.Connection) -> None:
    """Ajoute le suivi des exports vers une base STACOMI."""
    connection.executescript(STACOMI_EXPORT_SCHEMA)
