from __future__ import annotations

from datetime import datetime
from pathlib import Path

from ..database.connection import open_database
from ..database.repositories.station_orientation_repository import (
    StationOrientationRepository,
)
from ..domain.station_orientation import StationOrientation


class StationOrientationService:
    def list_for_station(self, database_path: Path, station_id: int) -> list[StationOrientation]:
        connection = open_database(database_path)
        try:
            return StationOrientationRepository(connection).list_for_station(station_id)
        finally:
            connection.close()

    def create(
        self,
        database_path: Path,
        station_id: int,
        valid_from: datetime,
        upstream_direction: str,
        comment: str | None,
    ) -> int:
        connection = open_database(database_path)
        try:
            with connection:
                return StationOrientationRepository(connection).create(
                    station_id=station_id,
                    valid_from=valid_from,
                    upstream_direction=upstream_direction,
                    comment=comment,
                    now=datetime.now().astimezone(),
                )
        finally:
            connection.close()

    def find_for_timestamp(
        self,
        database_path: Path,
        station_id: int,
        observed_at: datetime,
    ) -> StationOrientation | None:
        connection = open_database(database_path)
        try:
            return StationOrientationRepository(connection).find_for_timestamp(
                station_id, observed_at
            )
        finally:
            connection.close()
