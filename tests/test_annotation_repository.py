from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path

import pytest

from open_fish_reader.core.constants import DATABASE_SCHEMA_VERSION
from open_fish_reader.database.connection import open_database
from open_fish_reader.database.migration_v9 import (
    ANNOTATION_CONDITION_SEED,
    NON_FISH_CLASS_SEED,
    migrate_to_v9,
)
from open_fish_reader.database.migration_v13 import (
    ANNOTATION_CONDITION_SEED_V13,
    NON_FISH_CLASS_SEED_V13,
)
from open_fish_reader.database.repositories.annotation_repository import AnnotationRepository
from open_fish_reader.domain.annotation import BoxGeometry

NOW = datetime.fromisoformat("2026-12-11T10:00:00.000+01:00")


@pytest.fixture
def connection(annotation_database: Path):
    connection = open_database(annotation_database)
    yield connection
    connection.close()


def _box(**changes) -> BoxGeometry:
    values = {
        "video_part_id": 1,
        "frame_number": 5,
        "pts": 2560,
        "x": 100.0,
        "y": 50.0,
        "width": 200.0,
        "height": 80.0,
    }
    values.update(changes)
    return BoxGeometry(**values)


def _create_fish(repository: AnnotationRepository, **changes) -> int:
    values = {
        "event_id": 1,
        "taxon_id": 1,
        "non_fish_class_id": None,
        "migration_direction": 1,
        "visual_direction": "left_to_right",
        "confidence": "certain",
        "comment": None,
        "box": _box(),
        "now": NOW,
    }
    values.update(changes)
    return repository.create_object(**values)


def test_fresh_database_contains_annotation_schema(connection: sqlite3.Connection) -> None:
    version = connection.execute(
        "SELECT database_schema_version FROM database_metadata WHERE id = 1"
    ).fetchone()[0]
    assert version == DATABASE_SCHEMA_VERSION == 16

    repository = AnnotationRepository(connection)
    # Listes livrées en v9, complétées en v13 (salissures), dans l'ordre d'affichage.
    non_fish = sorted(NON_FISH_CLASS_SEED + NON_FISH_CLASS_SEED_V13, key=lambda item: item[2])
    conditions = sorted(
        ANNOTATION_CONDITION_SEED + ANNOTATION_CONDITION_SEED_V13, key=lambda item: item[2]
    )
    assert [item.code for item in repository.list_non_fish_classes()] == [
        code for code, _, _ in non_fish
    ]
    assert [item.code for item in repository.list_conditions()] == [
        code for code, _, _ in conditions
    ]
    assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert connection.execute("PRAGMA foreign_key_check").fetchall() == []


def test_migration_v9_is_idempotent(connection: sqlite3.Connection) -> None:
    migrate_to_v9(connection)
    count = connection.execute("SELECT COUNT(*) FROM annotation_non_fish_classes").fetchone()[0]
    assert count == len(NON_FISH_CLASS_SEED) + len(NON_FISH_CLASS_SEED_V13)


def test_event_annotation_replaces_conditions(connection: sqlite3.Connection) -> None:
    repository = AnnotationRepository(connection)
    repository.save_event_annotation(
        event_id=1,
        status="completed",
        contains_fish=False,
        condition_codes=["bubbling", "light_change"],
        comment="bullage seul",
        now=NOW,
    )
    repository.save_event_annotation(
        event_id=1,
        status="completed",
        contains_fish=True,
        condition_codes=["bubbling"],
        comment=None,
        now=NOW,
    )

    annotation = repository.get_event_annotation(1)
    assert annotation is not None
    assert annotation.contains_fish is True
    assert annotation.condition_codes == ("bubbling",)
    assert annotation.comment is None
    assert repository.get_event_annotation(2) is None


def test_event_annotation_rejects_unknown_condition(connection: sqlite3.Connection) -> None:
    with pytest.raises(ValueError, match="Condition inconnue"):
        AnnotationRepository(connection).save_event_annotation(
            event_id=1,
            status="completed",
            contains_fish=None,
            condition_codes=["fog"],
            comment=None,
            now=NOW,
        )


def test_create_and_list_objects(connection: sqlite3.Connection) -> None:
    repository = AnnotationRepository(connection)
    fish_id = _create_fish(repository)
    leaf_class = next(item for item in repository.list_non_fish_classes() if item.code == "FEU")
    repository.create_object(
        event_id=1,
        taxon_id=None,
        non_fish_class_id=leaf_class.id,
        migration_direction=-1,
        visual_direction="right_to_left",
        confidence="probable",
        comment=None,
        box=_box(x=400.0),
        now=NOW,
    )

    objects = repository.list_objects_for_event(1)
    assert [item.is_fish for item in objects] == [True, False]
    fish = objects[0]
    assert fish.id == fish_id
    assert len(fish.boxes) == 1
    assert fish.boxes[0].pts == 2560
    assert (fish.boxes[0].frame_width, fish.boxes[0].frame_height) == (640, 540)
    assert len(repository.list_objects_for_video_part(1)) == 2
    assert repository.list_objects_for_video_part(2) == []


@pytest.mark.parametrize(
    ("taxon_id", "non_fish_class_id"),
    [(None, None), (1, 1)],
)
def test_object_requires_exactly_one_class(
    connection: sqlite3.Connection,
    taxon_id: int | None,
    non_fish_class_id: int | None,
) -> None:
    with pytest.raises(ValueError, match="soit un taxon"):
        _create_fish(
            AnnotationRepository(connection),
            taxon_id=taxon_id,
            non_fish_class_id=non_fish_class_id,
        )


@pytest.mark.parametrize(
    ("box", "message"),
    [
        (_box(x=500.0), "limites"),
        (_box(width=0.0), "positives"),
        (_box(video_part_id=2), "son événement"),
        (_box(video_part_id=99), "introuvable"),
    ],
)
def test_invalid_box_is_rejected(
    connection: sqlite3.Connection,
    box: BoxGeometry,
    message: str,
) -> None:
    with pytest.raises(ValueError, match=message):
        _create_fish(AnnotationRepository(connection), box=box)


def test_update_object_and_box(connection: sqlite3.Connection) -> None:
    repository = AnnotationRepository(connection)
    object_id = _create_fish(repository)
    box_id = repository.get_object(object_id).boxes[0].id

    repository.update_object(
        object_id=object_id,
        taxon_id=None,
        non_fish_class_id=1,
        migration_direction=0,
        visual_direction="none",
        confidence="uncertain",
        comment="finalement une bulle",
        now=NOW,
    )
    repository.update_box(box_id, _box(x=10.0, frame_number=7), NOW)

    updated = repository.get_object(object_id)
    assert updated.is_fish is False
    assert updated.confidence == "uncertain"
    assert (updated.boxes[0].x, updated.boxes[0].frame_number) == (10.0, 7)


def test_delete_object_removes_boxes(connection: sqlite3.Connection) -> None:
    repository = AnnotationRepository(connection)
    object_id = _create_fish(repository)
    repository.delete_object(object_id)
    assert repository.get_object(object_id) is None
    assert connection.execute("SELECT COUNT(*) FROM annotation_boxes").fetchone()[0] == 0


def test_annotated_event_cannot_be_deleted(connection: sqlite3.Connection) -> None:
    _create_fish(AnnotationRepository(connection))
    connection.commit()
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute("DELETE FROM video_parts WHERE event_id = 1")


def test_migration_v13_adds_fouling_to_existing_database(connection: sqlite3.Connection) -> None:
    from open_fish_reader.database.migration_v13 import migrate_to_v13

    connection.execute("DELETE FROM annotation_conditions WHERE code = 'fouling'")
    connection.execute("DELETE FROM annotation_non_fish_classes WHERE code = 'SALI'")
    migrate_to_v13(connection)
    migrate_to_v13(connection)  # idempotente
    labels = {item.code: item.label for item in AnnotationRepository(connection).list_conditions()}
    assert labels["fouling"] == "Salissures sur la vitre"
    classes = [item.code for item in AnnotationRepository(connection).list_non_fish_classes()]
    assert classes[-2:] == ["SALI", "AUT"]
