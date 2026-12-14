from __future__ import annotations

from datetime import datetime
from pathlib import Path

from ..database.connection import open_database
from ..database.repositories.image_zone_repository import ImageZoneRepository
from ..domain.image_zone import ImageZone, ImageZoneValue


class ImageZoneService:
    """Zone utile (rognage) et zones d'exclusion de l'analyse, par station."""

    def _run(self, database_path: Path, action, write: bool = False):
        connection = open_database(database_path)
        try:
            if write:
                with connection:
                    return action(ImageZoneRepository(connection))
            return action(ImageZoneRepository(connection))
        finally:
            connection.close()

    def list_for_station(
        self, database_path: Path, station_id: int, kind: str | None = None
    ) -> list[ImageZone]:
        return self._run(database_path, lambda repo: repo.list_for_station(station_id, kind))

    def create(self, database_path: Path, station_id: int, value: ImageZoneValue) -> int:
        now = datetime.now().astimezone()
        return self._run(database_path, lambda repo: repo.create(station_id, value, now), True)

    def update(self, database_path: Path, zone_id: int, value: ImageZoneValue) -> None:
        now = datetime.now().astimezone()
        self._run(database_path, lambda repo: repo.update(zone_id, value, now), True)

    def delete(self, database_path: Path, zone_id: int) -> None:
        self._run(database_path, lambda repo: repo.delete(zone_id), True)
