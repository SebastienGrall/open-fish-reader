from __future__ import annotations

import sqlite3

# Origine de la géométrie d'un rectangle annoté :
# - drawn : tracé à la souris ;
# - counter_detector : zone de la trace du Counter, validée par l'opérateur.
GEOMETRY_ORIGINS = ("drawn", "counter_detector")


def migrate_to_v11(connection: sqlite3.Connection) -> None:
    """Ajoute l'origine de la géométrie des rectangles annotés."""
    columns = {
        row["name"] for row in connection.execute("PRAGMA table_info(annotation_boxes)").fetchall()
    }
    if "geometry_origin" not in columns:
        connection.execute(
            """
            ALTER TABLE annotation_boxes
            ADD COLUMN geometry_origin TEXT NOT NULL DEFAULT 'drawn'
                CHECK (geometry_origin IN ('drawn', 'counter_detector'))
            """
        )
