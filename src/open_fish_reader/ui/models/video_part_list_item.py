from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from pathlib import Path

from ...domain.indexed_video_part import IndexedVideoPart


class VideoPartStatus(StrEnum):
    UNREAD = "unread"
    IN_PROGRESS = "in_progress"
    READ = "read"
    OBSERVED = "observed"
    REVIEW = "review"
    ERROR = "error"


class AnnotationState(StrEnum):
    """État d'annotation de l'événement parent d'une partie."""

    NONE = "none"
    IN_PROGRESS = "in_progress"
    WITH_FISH = "with_fish"
    WITHOUT_FISH = "without_fish"
    UNCERTAIN = "uncertain"

    @property
    def is_completed(self) -> bool:
        return self in (
            AnnotationState.WITH_FISH,
            AnnotationState.WITHOUT_FISH,
            AnnotationState.UNCERTAIN,
        )


class AnalysisState(StrEnum):
    """Résultat de la dernière analyse (rejeu de la détection) de l'événement."""

    NOT_RUN = "not_run"
    KEPT = "kept"
    DISCARDED = "discarded"
    NO_TRACE = "no_trace"


def annotation_state_from(status: str | None, contains_fish: bool | None) -> AnnotationState:
    if status is None:
        return AnnotationState.NONE
    if status != "completed":
        return AnnotationState.IN_PROGRESS
    if contains_fish is True:
        return AnnotationState.WITH_FISH
    if contains_fish is False:
        return AnnotationState.WITHOUT_FISH
    return AnnotationState.UNCERTAIN


def parse_video_part_status(
    value: str,
) -> VideoPartStatus:
    try:
        return VideoPartStatus(value)
    except ValueError:
        return VideoPartStatus.UNREAD


@dataclass(frozen=True, slots=True)
class VideoPartListItem:
    video_part_id: int
    event_id: int
    source_event_id: str
    part_number: int
    video_path: Path
    video_start_time: datetime
    duration_ms: int
    frame_count: int
    status: VideoPartStatus = VideoPartStatus.UNREAD
    observation_count: int = 0
    error_message: str | None = None
    annotation_state: AnnotationState = AnnotationState.NONE
    analysis_state: AnalysisState = AnalysisState.NOT_RUN

    @classmethod
    def from_indexed_part(
        cls,
        part: IndexedVideoPart,
    ) -> VideoPartListItem:
        duration_ms = max(
            0,
            round((part.video_end_time - part.video_start_time).total_seconds() * 1000),
        )

        if not part.video_path.is_file():
            status = VideoPartStatus.ERROR
            error_message = part.error_message or "Fichier vidéo introuvable"
        else:
            status = parse_video_part_status(part.review_status)
            error_message = part.error_message

        # Toute observation validée est prioritaire
        # sur les statuts de simple lecture.
        if part.observation_count > 0 and status is not VideoPartStatus.ERROR:
            status = VideoPartStatus.OBSERVED

        return cls(
            video_part_id=part.id,
            event_id=part.event_id,
            source_event_id=part.source_event_id,
            part_number=part.part_number,
            video_path=part.video_path,
            video_start_time=part.video_start_time,
            duration_ms=duration_ms,
            frame_count=part.frame_count,
            status=status,
            observation_count=(part.observation_count),
            error_message=error_message,
            annotation_state=annotation_state_from(
                part.annotation_status, part.annotation_contains_fish
            ),
        )


@dataclass(frozen=True, slots=True)
class DayReviewProgress:
    """Avancement du dépouillement : durée des séquences lues / durée de la journée."""

    reviewed_ms: int
    total_ms: int
    reviewed_count: int
    total_count: int
    unavailable_count: int

    @property
    def percent(self) -> float:
        return 100.0 * self.reviewed_ms / self.total_ms if self.total_ms > 0 else 0.0


REVIEWED_STATUSES = (VideoPartStatus.READ, VideoPartStatus.OBSERVED)


def day_review_progress(items: list[VideoPartListItem]) -> DayReviewProgress:
    """Les fichiers introuvables ou illisibles ne comptent pas : ils ne peuvent être lus."""
    available = [item for item in items if item.status is not VideoPartStatus.ERROR]
    reviewed = [item for item in available if item.status in REVIEWED_STATUSES]
    return DayReviewProgress(
        reviewed_ms=sum(item.duration_ms for item in reviewed),
        total_ms=sum(item.duration_ms for item in available),
        reviewed_count=len(reviewed),
        total_count=len(available),
        unavailable_count=len(items) - len(available),
    )
