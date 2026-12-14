from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

ANNOTATION_STATUSES = ("in_progress", "completed")
ANNOTATION_CONFIDENCES = ("certain", "probable", "uncertain")
ANNOTATION_SOURCES = ("manual", "model")


@dataclass(frozen=True, slots=True)
class NonFishClass:
    id: int
    code: str
    label: str
    display_order: int
    is_active: bool


@dataclass(frozen=True, slots=True)
class AnnotationCondition:
    code: str
    label: str
    display_order: int


@dataclass(frozen=True, slots=True)
class EventAnnotation:
    """Annotation d'une séquence complète (événement Open Fish Counter)."""

    event_id: int
    status: str
    contains_fish: bool | None
    condition_codes: tuple[str, ...]
    comment: str | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class BoxGeometry:
    """Rectangle à enregistrer, en pixels de l'image d'origine."""

    video_part_id: int
    frame_number: int
    pts: int | None
    x: float
    y: float
    width: float
    height: float
    # drawn (tracé) ou counter_detector (zone du détecteur validée).
    geometry_origin: str = "drawn"


@dataclass(frozen=True, slots=True)
class AnnotationBox:
    id: int
    object_id: int
    video_part_id: int
    frame_number: int
    pts: int | None
    x: float
    y: float
    width: float
    height: float
    frame_width: int
    frame_height: int
    source: str
    geometry_origin: str = "drawn"


@dataclass(frozen=True, slots=True)
class AnnotationObject:
    """Objet annoté : un taxon OU une classe non-poisson."""

    id: int
    object_uuid: str
    event_id: int
    taxon_id: int | None
    non_fish_class_id: int | None
    visual_direction: str | None
    migration_direction: int
    confidence: str
    passage_id: int | None
    source: str
    model_version: str | None
    score: float | None
    comment: str | None
    created_at: datetime
    updated_at: datetime
    boxes: tuple[AnnotationBox, ...] = ()

    @property
    def is_fish(self) -> bool:
        return self.taxon_id is not None
