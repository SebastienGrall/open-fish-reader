from __future__ import annotations

import sqlite3
from datetime import datetime
from uuid import uuid4

from ...domain.image_zone import (
    IMAGE_ZONE_KINDS,
    REGION_OF_INTEREST,
    ImageZone,
    ImageZoneValue,
)


def _timestamp(value: datetime) -> str:
    return value.isoformat(timespec="milliseconds")


class ImageZoneRepository:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection

    def list_for_station(self, station_id: int, kind: str | None = None) -> list[ImageZone]:
        query = "SELECT * FROM station_image_zones WHERE station_id = ?"
        parameters: tuple = (station_id,)
        if kind is not None:
            query += " AND kind = ?"
            parameters += (kind,)
        rows = self.connection.execute(f"{query} ORDER BY valid_from DESC, id DESC", parameters)
        return [self._from_row(row) for row in rows.fetchall()]

    def create(self, station_id: int, value: ImageZoneValue, now: datetime) -> int:
        self._validate(station_id, value, zone_id=None)
        timestamp = _timestamp(now)
        cursor = self.connection.execute(
            """
            INSERT INTO station_image_zones (
                zone_uuid, station_id, kind, valid_from, valid_to, x, y, width, height,
                frame_width, frame_height, comment, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(uuid4()),
                station_id,
                value.kind,
                _timestamp(value.valid_from),
                _timestamp(value.valid_to) if value.valid_to else None,
                value.x,
                value.y,
                value.width,
                value.height,
                value.frame_width,
                value.frame_height,
                value.comment or None,
                timestamp,
                timestamp,
            ),
        )
        return int(cursor.lastrowid)

    def update(self, zone_id: int, value: ImageZoneValue, now: datetime) -> None:
        row = self.connection.execute(
            "SELECT station_id, kind FROM station_image_zones WHERE id = ?", (zone_id,)
        ).fetchone()
        if row is None:
            raise ValueError("Zone introuvable.")
        if row["kind"] != value.kind:
            raise ValueError("Le type d'une zone ne peut pas changer.")
        self._validate(int(row["station_id"]), value, zone_id=zone_id)
        self.connection.execute(
            """
            UPDATE station_image_zones
            SET valid_from = ?, valid_to = ?, x = ?, y = ?, width = ?, height = ?,
                frame_width = ?, frame_height = ?, comment = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                _timestamp(value.valid_from),
                _timestamp(value.valid_to) if value.valid_to else None,
                value.x,
                value.y,
                value.width,
                value.height,
                value.frame_width,
                value.frame_height,
                value.comment or None,
                _timestamp(now),
                zone_id,
            ),
        )

    def delete(self, zone_id: int) -> None:
        self.connection.execute("DELETE FROM station_image_zones WHERE id = ?", (zone_id,))

    def _validate(self, station_id: int, value: ImageZoneValue, zone_id: int | None) -> None:
        if value.kind not in IMAGE_ZONE_KINDS:
            raise ValueError(f"Type de zone inconnu : {value.kind}")
        if value.valid_to is not None and value.valid_to <= value.valid_from:
            raise ValueError("La date de fin doit être postérieure à la date de début.")
        if value.frame_width <= 0 or value.frame_height <= 0:
            raise ValueError("Les dimensions de l'image sont invalides.")
        if value.width <= 0 or value.height <= 0 or value.x < 0 or value.y < 0:
            raise ValueError("Le rectangle de la zone est vide.")
        if value.x + value.width > value.frame_width or value.y + value.height > value.frame_height:
            raise ValueError("La zone dépasse de l'image.")
        if value.kind != REGION_OF_INTEREST:
            return
        # Une seule zone utile à la fois : les périodes ne se chevauchent pas.
        for other in self.list_for_station(station_id, REGION_OF_INTEREST):
            if other.id == zone_id:
                continue
            starts_before_other_ends = other.valid_to is None or value.valid_from < other.valid_to
            ends_after_other_starts = value.valid_to is None or other.valid_from < value.valid_to
            if starts_before_other_ends and ends_after_other_starts:
                raise ValueError(
                    "Cette période chevauche une autre zone utile "
                    f"(à partir du {other.valid_from:%d/%m/%Y}) : fermez-la d'abord "
                    "par une date de fin."
                )

    @staticmethod
    def _from_row(row: sqlite3.Row) -> ImageZone:
        return ImageZone(
            id=int(row["id"]),
            zone_uuid=str(row["zone_uuid"]),
            station_id=int(row["station_id"]),
            kind=str(row["kind"]),
            valid_from=datetime.fromisoformat(row["valid_from"]),
            valid_to=datetime.fromisoformat(row["valid_to"]) if row["valid_to"] else None,
            x=float(row["x"]),
            y=float(row["y"]),
            width=float(row["width"]),
            height=float(row["height"]),
            frame_width=int(row["frame_width"]),
            frame_height=int(row["frame_height"]),
            comment=row["comment"],
        )
