from __future__ import annotations

import sqlite3


def migrate_to_v15(connection: sqlite3.Connection) -> None:
    """Ajoute la précision de la mesure (mm) aux relations taille / pixel (ligne
    PRE de ts_taillevideo_tav dans STACOMI). Les bases neuves l'ont déjà
    (``catalog_schema``). Version publiée : ne plus modifier (la valeur par
    défaut de 1 mm est posée par la v16)."""
    columns = {row[1] for row in connection.execute("PRAGMA table_info(size_calibrations)")}
    if columns and "precision_mm" not in columns:
        connection.execute(
            """
            ALTER TABLE size_calibrations ADD COLUMN precision_mm REAL
                CHECK (precision_mm IS NULL OR precision_mm > 0)
            """
        )
