from __future__ import annotations

from datetime import datetime
from pathlib import Path

from open_fish_reader.domain.annotation import BoxGeometry
from open_fish_reader.services.annotation_service import (
    AnnotationObjectValue,
    AnnotationService,
)
from open_fish_reader.services.station_orientation_service import StationOrientationService

OBSERVED_AT = datetime.fromisoformat("2026-11-08T00:02:34.000+01:00")


def _fish(direction: int = 1) -> AnnotationObjectValue:
    return AnnotationObjectValue(
        taxon_id=1,
        non_fish_class_id=None,
        migration_direction=direction,
        confidence="certain",
        comment=None,
    )


def _leaf(service: AnnotationService, path: Path) -> AnnotationObjectValue:
    leaf = next(item for item in service.list_non_fish_classes(path) if item.code == "FEU")
    return AnnotationObjectValue(
        taxon_id=None,
        non_fish_class_id=leaf.id,
        migration_direction=-1,
        confidence="certain",
        comment=None,
    )


def _box(x: float = 100.0) -> BoxGeometry:
    return BoxGeometry(
        video_part_id=1, frame_number=3, pts=None, x=x, y=50.0, width=120.0, height=60.0
    )


def _create(service: AnnotationService, path: Path, value: AnnotationObjectValue, x=100.0):
    return service.create_object(
        path,
        station_id=1,
        event_id=1,
        value=value,
        box=_box(x),
        observed_at=OBSERVED_AT,
    )


def test_visual_direction_follows_station_orientation(annotation_database: Path) -> None:
    service = AnnotationService()

    without_orientation = _create(service, annotation_database, _fish(1))
    assert without_orientation.orientation_known is False

    StationOrientationService().create(
        annotation_database,
        1,
        datetime.fromisoformat("2026-01-01T00:00:00+01:00"),
        "right_to_left",
        None,
    )
    with_orientation = _create(service, annotation_database, _fish(-1), x=300.0)
    assert with_orientation.orientation_known is True

    objects = {item.id: item for item in service.list_objects_for_event(annotation_database, 1)}
    assert objects[without_orientation.object_id].visual_direction is None
    assert objects[with_orientation.object_id].visual_direction == "left_to_right"


def test_fish_object_marks_sequence_as_containing_fish(annotation_database: Path) -> None:
    service = AnnotationService()

    leaf = _create(service, annotation_database, _leaf(service, annotation_database))
    annotation = service.get_event_annotation(annotation_database, 1)
    assert annotation.status == "in_progress"
    assert annotation.contains_fish is None

    fish = _create(service, annotation_database, _fish(), x=300.0)
    assert service.get_event_annotation(annotation_database, 1).contains_fish is True

    service.delete_object(annotation_database, fish.object_id)
    assert service.get_event_annotation(annotation_database, 1).contains_fish is None
    assert [item.id for item in service.list_objects_for_event(annotation_database, 1)] == [
        leaf.object_id
    ]


def test_complete_event_without_fish_is_negative(annotation_database: Path) -> None:
    service = AnnotationService()
    service.set_condition(annotation_database, 1, "bubbling", True)

    assert service.complete_event(annotation_database, 1) is False

    annotation = service.get_event_annotation(annotation_database, 1)
    assert annotation.status == "completed"
    assert annotation.contains_fish is False
    assert annotation.condition_codes == ("bubbling",)


def test_complete_event_with_uncertain_presence(annotation_database: Path) -> None:
    service = AnnotationService()
    assert service.complete_event(annotation_database, 1, fish_presence_uncertain=True) is None

    # Ajouter une feuille ne transforme pas l'incertitude en absence de poisson.
    _create(service, annotation_database, _leaf(service, annotation_database))
    assert service.get_event_annotation(annotation_database, 1).contains_fish is None


def test_fish_added_after_completion_updates_sequence(annotation_database: Path) -> None:
    service = AnnotationService()
    service.complete_event(annotation_database, 1)

    _create(service, annotation_database, _fish())

    annotation = service.get_event_annotation(annotation_database, 1)
    assert annotation.status == "completed"
    assert annotation.contains_fish is True


def test_reopen_and_conditions(annotation_database: Path) -> None:
    service = AnnotationService()
    service.set_condition(annotation_database, 1, "bubbling", True)
    service.set_condition(annotation_database, 1, "turbidity", True)
    service.set_condition(annotation_database, 1, "bubbling", False)
    service.complete_event(annotation_database, 1)
    service.reopen_event(annotation_database, 1)

    annotation = service.get_event_annotation(annotation_database, 1)
    assert annotation.status == "in_progress"
    assert annotation.condition_codes == ("turbidity",)
