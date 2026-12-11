from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from ..database.connection import open_database
from ..database.repositories.annotation_repository import AnnotationRepository
from ..database.repositories.station_orientation_repository import (
    StationOrientationRepository,
)
from ..domain.annotation import (
    AnnotationCondition,
    AnnotationObject,
    BoxGeometry,
    EventAnnotation,
    NonFishClass,
)


@dataclass(frozen=True, slots=True)
class AnnotationObjectValue:
    """Valeurs saisies par l'opérateur pour un objet."""

    taxon_id: int | None
    non_fish_class_id: int | None
    migration_direction: int
    confidence: str
    comment: str | None


@dataclass(frozen=True, slots=True)
class AnnotationSaveResult:
    object_id: int
    orientation_known: bool


class AnnotationService:
    """Règles métier de l'annotation, une connexion SQLite par opération.

    Règles sur la séquence :
    - toute modification d'objet crée l'annotation de séquence si besoin ;
    - "contient un poisson" suit la présence d'objets poissons, sauf si
      l'opérateur a terminé la séquence en présence incertaine (NULL) et
      qu'aucun poisson n'est annoté ;
    - le sens visuel est déduit de l'orientation de la station valide à
      l'horodatage de l'image, s'il en existe une.
    """

    def list_non_fish_classes(self, database_path: Path) -> list[NonFishClass]:
        return self._read(database_path, lambda repository: repository.list_non_fish_classes())

    def list_conditions(self, database_path: Path) -> list[AnnotationCondition]:
        return self._read(database_path, lambda repository: repository.list_conditions())

    def get_event_annotation(self, database_path: Path, event_id: int) -> EventAnnotation | None:
        return self._read(
            database_path, lambda repository: repository.get_event_annotation(event_id)
        )

    def list_objects_for_event(self, database_path: Path, event_id: int) -> list[AnnotationObject]:
        return self._read(
            database_path, lambda repository: repository.list_objects_for_event(event_id)
        )

    def list_objects_for_video_part(
        self, database_path: Path, video_part_id: int
    ) -> list[AnnotationObject]:
        return self._read(
            database_path,
            lambda repository: repository.list_objects_for_video_part(video_part_id),
        )

    def create_object(
        self,
        database_path: Path,
        *,
        station_id: int,
        event_id: int,
        value: AnnotationObjectValue,
        box: BoxGeometry,
        observed_at: datetime,
    ) -> AnnotationSaveResult:
        connection = open_database(database_path)
        try:
            now = datetime.now().astimezone()
            with connection:
                visual_direction = self._visual_direction(
                    connection, station_id, observed_at, value.migration_direction
                )
                repository = AnnotationRepository(connection)
                object_id = repository.create_object(
                    event_id=event_id,
                    taxon_id=value.taxon_id,
                    non_fish_class_id=value.non_fish_class_id,
                    migration_direction=value.migration_direction,
                    visual_direction=visual_direction,
                    confidence=value.confidence,
                    comment=value.comment,
                    box=box,
                    now=now,
                )
                self._refresh_event(repository, event_id, now)
            return AnnotationSaveResult(object_id, visual_direction is not None)
        finally:
            connection.close()

    def update_object(
        self,
        database_path: Path,
        *,
        station_id: int,
        object_id: int,
        value: AnnotationObjectValue,
        observed_at: datetime,
    ) -> AnnotationSaveResult:
        connection = open_database(database_path)
        try:
            now = datetime.now().astimezone()
            with connection:
                repository = AnnotationRepository(connection)
                existing = repository.get_object(object_id)
                if existing is None:
                    raise ValueError("L'objet annoté est introuvable.")
                visual_direction = self._visual_direction(
                    connection, station_id, observed_at, value.migration_direction
                )
                repository.update_object(
                    object_id=object_id,
                    taxon_id=value.taxon_id,
                    non_fish_class_id=value.non_fish_class_id,
                    migration_direction=value.migration_direction,
                    visual_direction=visual_direction,
                    confidence=value.confidence,
                    comment=value.comment,
                    now=now,
                )
                self._refresh_event(repository, existing.event_id, now)
            return AnnotationSaveResult(object_id, visual_direction is not None)
        finally:
            connection.close()

    def delete_object(self, database_path: Path, object_id: int) -> None:
        connection = open_database(database_path)
        try:
            now = datetime.now().astimezone()
            with connection:
                repository = AnnotationRepository(connection)
                existing = repository.get_object(object_id)
                if existing is None:
                    raise ValueError("L'objet annoté est introuvable.")
                repository.delete_object(object_id)
                self._refresh_event(repository, existing.event_id, now)
        finally:
            connection.close()

    def set_condition(
        self, database_path: Path, event_id: int, condition_code: str, enabled: bool
    ) -> None:
        def operation(repository: AnnotationRepository, now: datetime) -> None:
            current = repository.get_event_annotation(event_id)
            codes = set(current.condition_codes) if current else set()
            if enabled:
                codes.add(condition_code)
            else:
                codes.discard(condition_code)
            repository.save_event_annotation(
                event_id=event_id,
                status=current.status if current else "in_progress",
                contains_fish=(
                    current.contains_fish
                    if current
                    else self._has_fish(repository, event_id) or None
                ),
                condition_codes=codes,
                comment=current.comment if current else None,
                now=now,
            )

        self._write(database_path, operation)

    def complete_event(
        self, database_path: Path, event_id: int, *, fish_presence_uncertain: bool = False
    ) -> bool | None:
        """Termine la séquence. Renvoie la valeur "contient un poisson" retenue.

        Sans poisson annoté, la séquence est négative, sauf si l'opérateur
        indique une présence incertaine (poisson trop flou pour être entouré).
        """
        result: list[bool | None] = []

        def operation(repository: AnnotationRepository, now: datetime) -> None:
            has_fish = self._has_fish(repository, event_id)
            if has_fish:
                contains_fish: bool | None = True
            elif fish_presence_uncertain:
                contains_fish = None
            else:
                contains_fish = False
            current = repository.get_event_annotation(event_id)
            repository.save_event_annotation(
                event_id=event_id,
                status="completed",
                contains_fish=contains_fish,
                condition_codes=current.condition_codes if current else (),
                comment=current.comment if current else None,
                now=now,
            )
            result.append(contains_fish)

        self._write(database_path, operation)
        return result[0]

    def reopen_event(self, database_path: Path, event_id: int) -> None:
        def operation(repository: AnnotationRepository, now: datetime) -> None:
            current = repository.get_event_annotation(event_id)
            if current is None:
                return
            repository.save_event_annotation(
                event_id=event_id,
                status="in_progress",
                contains_fish=current.contains_fish,
                condition_codes=current.condition_codes,
                comment=current.comment,
                now=now,
            )

        self._write(database_path, operation)

    # ------------------------------------------------------------------

    @staticmethod
    def _visual_direction(
        connection: sqlite3.Connection,
        station_id: int,
        observed_at: datetime,
        migration_direction: int,
    ) -> str | None:
        orientation = StationOrientationRepository(connection).find_for_timestamp(
            station_id, observed_at
        )
        if orientation is None:
            return None
        return orientation.visual_direction_for(migration_direction)

    @staticmethod
    def _has_fish(repository: AnnotationRepository, event_id: int) -> bool:
        return any(item.is_fish for item in repository.list_objects_for_event(event_id))

    def _refresh_event(
        self, repository: AnnotationRepository, event_id: int, now: datetime
    ) -> None:
        has_fish = self._has_fish(repository, event_id)
        current = repository.get_event_annotation(event_id)
        if current is None:
            status = "in_progress"
            contains_fish: bool | None = True if has_fish else None
        elif current.status == "completed":
            status = "completed"
            # Une présence incertaine sans poisson entouré reste incertaine.
            if has_fish:
                contains_fish = True
            elif current.contains_fish is None:
                contains_fish = None
            else:
                contains_fish = False
        else:
            status = "in_progress"
            contains_fish = True if has_fish else None
        repository.save_event_annotation(
            event_id=event_id,
            status=status,
            contains_fish=contains_fish,
            condition_codes=current.condition_codes if current else (),
            comment=current.comment if current else None,
            now=now,
        )

    @staticmethod
    def _read(database_path: Path, operation):
        connection = open_database(database_path)
        try:
            return operation(AnnotationRepository(connection))
        finally:
            connection.close()

    @staticmethod
    def _write(database_path: Path, operation) -> None:
        connection = open_database(database_path)
        try:
            now = datetime.now().astimezone()
            with connection:
                operation(AnnotationRepository(connection), now)
        finally:
            connection.close()
