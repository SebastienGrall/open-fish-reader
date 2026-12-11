from __future__ import annotations

import sqlite3
from datetime import datetime

from ...domain.station_orientation import UPSTREAM_DIRECTIONS, StationOrientation


class StationOrientationRepository:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection

    def list_for_station(self, station_id: int) -> list[StationOrientation]:
        rows = self.connection.execute(
            """
            SELECT * FROM station_orientations
            WHERE station_id = ?
            ORDER BY valid_from DESC, id DESC
            """,
            (station_id,),
        ).fetchall()
        return [self._from_row(row) for row in rows]

    def create(
        self,
        *,
        station_id: int,
        valid_from: datetime,
        upstream_direction: str,
        comment: str | None,
        now: datetime,
    ) -> int:
        """Ajoute une orientation et clôt la période ouverte précédente."""
        if upstream_direction not in UPSTREAM_DIRECTIONS:
            raise ValueError(f"Sens de montaison inconnu : {upstream_direction}")

        valid_from_iso = valid_from.isoformat(timespec="milliseconds")
        timestamp = now.isoformat(timespec="milliseconds")

        newer = self.connection.execute(
            """
            SELECT 1 FROM station_orientations
            WHERE station_id = ? AND valid_from >= ?
            LIMIT 1
            """,
            (station_id, valid_from_iso),
        ).fetchone()
        if newer is not None:
            raise ValueError(
                "La nouvelle orientation doit commencer après toutes les orientations existantes."
            )

        self.connection.execute(
            """
            UPDATE station_orientations
            SET valid_to = ?, updated_at = ?
            WHERE station_id = ? AND valid_to IS NULL
            """,
            (valid_from_iso, timestamp, station_id),
        )
        cursor = self.connection.execute(
            """
            INSERT INTO station_orientations (
                station_id, valid_from, valid_to, upstream_direction,
                comment, created_at, updated_at
            ) VALUES (?, ?, NULL, ?, ?, ?, ?)
            """,
            (station_id, valid_from_iso, upstream_direction, comment, timestamp, timestamp),
        )
        return int(cursor.lastrowid)

    def find_for_timestamp(
        self,
        station_id: int,
        observed_at: datetime,
    ) -> StationOrientation | None:
        timestamp = observed_at.isoformat(timespec="milliseconds")
        row = self.connection.execute(
            """
            SELECT * FROM station_orientations
            WHERE station_id = ?
              AND valid_from <= ?
              AND (valid_to IS NULL OR valid_to > ?)
            ORDER BY valid_from DESC
            LIMIT 1
            """,
            (station_id, timestamp, timestamp),
        ).fetchone()
        return self._from_row(row) if row is not None else None

    @staticmethod
    def _from_row(row: sqlite3.Row) -> StationOrientation:
        return StationOrientation(
            id=int(row["id"]),
            station_id=int(row["station_id"]),
            valid_from=datetime.fromisoformat(row["valid_from"]),
            valid_to=(datetime.fromisoformat(row["valid_to"]) if row["valid_to"] else None),
            upstream_direction=str(row["upstream_direction"]),
            comment=(str(row["comment"]) if row["comment"] is not None else None),
        )
