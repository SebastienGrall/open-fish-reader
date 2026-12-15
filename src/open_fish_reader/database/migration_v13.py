from __future__ import annotations

import sqlite3

# Vitre encrassée : condition de la séquence et classe d'objet non-poisson.
# Format : (code, libellé, ordre d'affichage)
ANNOTATION_CONDITION_SEED_V13: tuple[tuple[str, str, int], ...] = (
    ("fouling", "Salissures sur la vitre", 40),
)
NON_FISH_CLASS_SEED_V13: tuple[tuple[str, str, int], ...] = (
    ("SALI", "Salissure (vitre)", 55),  # avant « Autre objet » (60)
)


def migrate_to_v13(connection: sqlite3.Connection) -> None:
    """Ajoute les salissures de la vitre aux listes de l'annotation."""
    connection.executemany(
        """
        INSERT OR IGNORE INTO annotation_conditions (code, label, display_order)
        VALUES (?, ?, ?)
        """,
        ANNOTATION_CONDITION_SEED_V13,
    )
    connection.executemany(
        """
        INSERT OR IGNORE INTO annotation_non_fish_classes (code, label, display_order)
        VALUES (?, ?, ?)
        """,
        NON_FISH_CLASS_SEED_V13,
    )
