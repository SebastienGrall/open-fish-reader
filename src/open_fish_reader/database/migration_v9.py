from __future__ import annotations

import sqlite3

# Classes d'objets non-poissons livrées par défaut.
# Format : (code, libellé, ordre d'affichage)
NON_FISH_CLASS_SEED: tuple[tuple[str, str, int], ...] = (
    ("BUL", "Bulles", 10),
    ("FEU", "Feuilles", 20),
    ("BRA", "Branches", 30),
    ("DEB", "Débris", 40),
    ("REF", "Reflet / ombre", 50),
    ("AUT", "Autre objet", 60),
)

# Conditions d'une séquence.
# Format : (code, libellé, ordre d'affichage)
ANNOTATION_CONDITION_SEED: tuple[tuple[str, str, int], ...] = (
    ("bubbling", "Bullage", 10),
    ("light_change", "Variation de luminosité", 20),
    ("turbidity", "Turbidité", 30),
)

ANNOTATION_SCHEMA = """
CREATE TABLE IF NOT EXISTS station_orientations (
    id INTEGER PRIMARY KEY,
    station_id INTEGER NOT NULL REFERENCES stations(id) ON DELETE RESTRICT,
    valid_from TEXT NOT NULL,
    valid_to TEXT,
    upstream_direction TEXT NOT NULL
        CHECK (upstream_direction IN ('left_to_right', 'right_to_left')),
    comment TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CHECK (valid_to IS NULL OR valid_to > valid_from)
);

CREATE INDEX IF NOT EXISTS idx_station_orientations_period
    ON station_orientations(station_id, valid_from, valid_to);

CREATE TABLE IF NOT EXISTS annotation_non_fish_classes (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE CHECK (length(code) BETWEEN 1 AND 10),
    label TEXT NOT NULL,
    display_order INTEGER NOT NULL DEFAULT 0,
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1))
);

CREATE TABLE IF NOT EXISTS annotation_conditions (
    code TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    display_order INTEGER NOT NULL DEFAULT 0,
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1))
);

CREATE TABLE IF NOT EXISTS event_annotations (
    event_id INTEGER PRIMARY KEY REFERENCES events(id) ON DELETE RESTRICT,
    status TEXT NOT NULL DEFAULT 'in_progress'
        CHECK (status IN ('in_progress', 'completed')),
    contains_fish INTEGER CHECK (contains_fish IS NULL OR contains_fish IN (0, 1)),
    comment TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS event_annotation_conditions (
    event_id INTEGER NOT NULL
        REFERENCES event_annotations(event_id) ON DELETE CASCADE,
    condition_code TEXT NOT NULL
        REFERENCES annotation_conditions(code) ON DELETE RESTRICT,
    PRIMARY KEY (event_id, condition_code)
);

CREATE TABLE IF NOT EXISTS annotation_objects (
    id INTEGER PRIMARY KEY,
    object_uuid TEXT NOT NULL UNIQUE,
    event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE RESTRICT,
    taxon_id INTEGER REFERENCES taxa(id) ON DELETE RESTRICT,
    non_fish_class_id INTEGER
        REFERENCES annotation_non_fish_classes(id) ON DELETE RESTRICT,
    visual_direction TEXT
        CHECK (
            visual_direction IS NULL
            OR visual_direction IN ('left_to_right', 'right_to_left', 'none')
        ),
    migration_direction INTEGER NOT NULL DEFAULT 0
        CHECK (migration_direction IN (-1, 0, 1)),
    confidence TEXT NOT NULL DEFAULT 'certain'
        CHECK (confidence IN ('certain', 'probable', 'uncertain')),
    passage_id INTEGER REFERENCES passages(id) ON DELETE SET NULL,
    source TEXT NOT NULL DEFAULT 'manual' CHECK (source IN ('manual', 'model')),
    model_version TEXT,
    score REAL CHECK (score IS NULL OR score BETWEEN 0 AND 1),
    comment TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CHECK ((taxon_id IS NULL) <> (non_fish_class_id IS NULL))
);

CREATE INDEX IF NOT EXISTS idx_annotation_objects_event
    ON annotation_objects(event_id);

CREATE TABLE IF NOT EXISTS annotation_boxes (
    id INTEGER PRIMARY KEY,
    object_id INTEGER NOT NULL
        REFERENCES annotation_objects(id) ON DELETE CASCADE,
    video_part_id INTEGER NOT NULL REFERENCES video_parts(id) ON DELETE RESTRICT,
    frame_number INTEGER NOT NULL CHECK (frame_number >= 0),
    pts INTEGER,
    x REAL NOT NULL CHECK (x >= 0),
    y REAL NOT NULL CHECK (y >= 0),
    width REAL NOT NULL CHECK (width > 0),
    height REAL NOT NULL CHECK (height > 0),
    frame_width INTEGER NOT NULL CHECK (frame_width > 0),
    frame_height INTEGER NOT NULL CHECK (frame_height > 0),
    source TEXT NOT NULL DEFAULT 'manual' CHECK (source IN ('manual', 'model')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CHECK (x + width <= frame_width AND y + height <= frame_height),
    UNIQUE (object_id, video_part_id, frame_number)
);

CREATE INDEX IF NOT EXISTS idx_annotation_boxes_frame
    ON annotation_boxes(video_part_id, frame_number);
"""


def migrate_to_v9(connection: sqlite3.Connection) -> None:
    """Ajoute l'orientation des stations et le module d'annotation."""
    connection.executescript(ANNOTATION_SCHEMA)
    connection.executemany(
        """
        INSERT OR IGNORE INTO annotation_non_fish_classes (code, label, display_order)
        VALUES (?, ?, ?)
        """,
        NON_FISH_CLASS_SEED,
    )
    connection.executemany(
        """
        INSERT OR IGNORE INTO annotation_conditions (code, label, display_order)
        VALUES (?, ?, ?)
        """,
        ANNOTATION_CONDITION_SEED,
    )
