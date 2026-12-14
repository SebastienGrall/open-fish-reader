from __future__ import annotations

import sqlite3

IMAGE_ZONES_SCHEMA = """
CREATE TABLE IF NOT EXISTS station_image_zones (
    id INTEGER PRIMARY KEY,
    zone_uuid TEXT NOT NULL UNIQUE,
    station_id INTEGER NOT NULL REFERENCES stations(id) ON DELETE RESTRICT,
    kind TEXT NOT NULL CHECK (kind IN ('region_of_interest', 'exclusion')),
    valid_from TEXT NOT NULL,
    valid_to TEXT,
    x REAL NOT NULL CHECK (x >= 0),
    y REAL NOT NULL CHECK (y >= 0),
    width REAL NOT NULL CHECK (width > 0),
    height REAL NOT NULL CHECK (height > 0),
    frame_width INTEGER NOT NULL CHECK (frame_width > 0),
    frame_height INTEGER NOT NULL CHECK (frame_height > 0),
    comment TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CHECK (valid_to IS NULL OR valid_to > valid_from),
    CHECK (x + width <= frame_width AND y + height <= frame_height)
);

CREATE INDEX IF NOT EXISTS idx_station_image_zones_period
    ON station_image_zones(station_id, kind, valid_from, valid_to);
"""


def migrate_to_v12(connection: sqlite3.Connection) -> None:
    """Zone utile de l'image (rognage) et zones d'exclusion de l'analyse."""
    connection.executescript(IMAGE_ZONES_SCHEMA)
