from __future__ import annotations

import sqlite3

REVIEW_TRACKING_SCHEMA = """
CREATE TABLE IF NOT EXISTS review_sessions (
    id INTEGER PRIMARY KEY,
    day_id INTEGER NOT NULL REFERENCES days(id) ON DELETE CASCADE,
    operator TEXT NOT NULL CHECK (length(trim(operator)) > 0),
    host TEXT,
    started_at TEXT NOT NULL,
    ended_at TEXT NOT NULL,
    active_ms INTEGER NOT NULL DEFAULT 0 CHECK (active_ms >= 0),
    playing_ms INTEGER NOT NULL DEFAULT 0 CHECK (playing_ms >= 0)
);

CREATE INDEX IF NOT EXISTS idx_review_sessions_day
    ON review_sessions(day_id, operator);

CREATE TABLE IF NOT EXISTS day_reviews (
    day_id INTEGER PRIMARY KEY REFERENCES days(id) ON DELETE CASCADE,
    operator TEXT NOT NULL CHECK (length(trim(operator)) > 0),
    completed_at TEXT NOT NULL,
    comment TEXT
);
"""


def migrate_to_v10(connection: sqlite3.Connection) -> None:
    """Ajoute le suivi du temps de dépouillement et les journées traitées."""
    connection.executescript(REVIEW_TRACKING_SCHEMA)
