"""Rejeu de la détection à partir des traces ``.motion.json`` du Counter.

Les zones enregistrées par le Counter ont déjà passé ses filtres : le rejeu ne
peut que les durcir (taille, compacité, forme, zones exclues, persistance). Une
séquence est conservée si, sur l'une de ses parties, au moins une zone retenue
est présente pendant ``min_consecutive_frames`` images de suite.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import StrEnum

from ..video.motion_trace import DetectionBlob, MotionTrace


@dataclass(frozen=True, slots=True)
class ImageRect:
    """Rectangle en pixels de la vidéo."""

    x: float
    y: float
    width: float
    height: float

    def contains(self, x: float, y: float) -> bool:
        return self.x <= x <= self.x + self.width and self.y <= y <= self.y + self.height


@dataclass(frozen=True, slots=True)
class ReplaySettings:
    """Critères d'une zone retenue (0 ou None : critère désactivé)."""

    min_area: float = 0  # pixels en mouvement
    max_area: float | None = None
    min_width: float = 0
    min_height: float = 0
    min_fill_ratio: float = 0.0  # surface ÷ rectangle, entre 0 et 1
    max_elongation: float | None = None  # grand côté ÷ petit côté
    min_consecutive_frames: int = 1
    exclusion_zones: tuple[ImageRect, ...] = ()
    region_of_interest: ImageRect | None = None

    def __post_init__(self) -> None:
        if self.min_consecutive_frames < 1:
            raise ValueError("Il faut au moins une image.")
        if not 0 <= self.min_fill_ratio <= 1:
            raise ValueError("La compacité doit être comprise entre 0 et 1.")
        if self.max_area is not None and self.max_area < self.min_area:
            raise ValueError("La surface maximale est inférieure à la surface minimale.")
        if self.max_elongation is not None and self.max_elongation < 1:
            raise ValueError("L'allongement maximal doit être au moins 1.")

    def rejection_reason(self, blob: DetectionBlob) -> str | None:
        """Raison du rejet de la zone, ou None si elle est retenue."""
        area = blob.area if blob.area is not None else blob.width * blob.height
        if area < self.min_area:
            return "surface"
        if self.max_area is not None and area > self.max_area:
            return "surface"
        if blob.width < self.min_width or blob.height < self.min_height:
            return "dimensions"
        if self.min_fill_ratio > 0:
            fill = blob.fill_ratio
            if fill is not None and fill < self.min_fill_ratio:
                return "compacité"
        if self.max_elongation is not None:
            elongation = max(blob.width, blob.height) / max(1e-9, min(blob.width, blob.height))
            if elongation > self.max_elongation:
                return "forme"
        x, y = blob.center
        if self.region_of_interest is not None and not self.region_of_interest.contains(x, y):
            return "hors zone utile"
        if any(zone.contains(x, y) for zone in self.exclusion_zones):
            return "zone exclue"
        return None

    def keeps(self, blob: DetectionBlob) -> bool:
        return self.rejection_reason(blob) is None


class FishKnowledge(StrEnum):
    """Ce que l'on sait déjà de la séquence, pour mesurer les pertes."""

    FISH = "fish"  # passage saisi ou annotation avec poisson
    NO_FISH = "no_fish"  # lue sans observation ou annotée sans poisson
    UNKNOWN = "unknown"  # pas encore dépouillée


class ReplayOutcome(StrEnum):
    KEPT = "kept"
    DISCARDED = "discarded"
    NO_TRACE = "no_trace"


@dataclass(frozen=True, slots=True)
class PartReplay:
    longest_run: int
    frames_with_kept_blob: int
    kept_blobs: int
    original_blobs: int
    rejections: dict[str, int] = field(default_factory=dict)


def replay_trace(trace: MotionTrace, settings: ReplaySettings) -> PartReplay:
    longest = 0
    current = 0
    previous_index: int | None = None
    frames_with_kept = 0
    kept_blobs = 0
    original_blobs = 0
    rejections: dict[str, int] = {}
    for frame_index in sorted(trace.frames):
        blobs = trace.frames[frame_index].blobs
        original_blobs += len(blobs)
        kept = 0
        for blob in blobs:
            reason = settings.rejection_reason(blob)
            if reason is None:
                kept += 1
            else:
                rejections[reason] = rejections.get(reason, 0) + 1
        kept_blobs += kept
        if kept:
            frames_with_kept += 1
            consecutive = previous_index is not None and frame_index == previous_index + 1
            current = current + 1 if consecutive and current else 1
            previous_index = frame_index
        else:
            current = 0
            previous_index = None
        longest = max(longest, current)
    return PartReplay(longest, frames_with_kept, kept_blobs, original_blobs, rejections)


@dataclass(frozen=True, slots=True)
class SequenceReplay:
    """Résultat d'une séquence (événement du Counter)."""

    event_id: int
    source_event_id: str
    day_date: str
    start_time: str
    outcome: ReplayOutcome
    knowledge: FishKnowledge
    part_count: int
    parts_with_trace: int
    longest_run: int = 0
    kept_blobs: int = 0
    original_blobs: int = 0
    rejections: dict[str, int] = field(default_factory=dict)


def replay_sequence(
    *,
    event_id: int,
    source_event_id: str,
    day_date: str,
    start_time: str,
    traces: list[MotionTrace | None],
    knowledge: FishKnowledge,
    settings: ReplaySettings,
) -> SequenceReplay:
    available = [trace for trace in traces if trace is not None]
    if not available:
        return SequenceReplay(
            event_id,
            source_event_id,
            day_date,
            start_time,
            ReplayOutcome.NO_TRACE,
            knowledge,
            len(traces),
            0,
        )
    parts = [replay_trace(trace, settings) for trace in available]
    longest = max(part.longest_run for part in parts)
    rejections: dict[str, int] = {}
    for part in parts:
        for reason, count in part.rejections.items():
            rejections[reason] = rejections.get(reason, 0) + count
    kept = longest >= settings.min_consecutive_frames
    return SequenceReplay(
        event_id=event_id,
        source_event_id=source_event_id,
        day_date=day_date,
        start_time=start_time,
        outcome=ReplayOutcome.KEPT if kept else ReplayOutcome.DISCARDED,
        knowledge=knowledge,
        part_count=len(traces),
        parts_with_trace=len(available),
        longest_run=longest,
        kept_blobs=sum(part.kept_blobs for part in parts),
        original_blobs=sum(part.original_blobs for part in parts),
        rejections=rejections,
    )


@dataclass(frozen=True, slots=True)
class ReplaySummary:
    total: int
    analysed: int
    kept: int
    discarded: int
    no_trace: int
    fish_analysed: int
    fish_lost: int
    no_fish_analysed: int
    no_fish_discarded: int
    unknown_discarded: int

    @property
    def discarded_percent(self) -> float:
        return 100 * self.discarded / self.analysed if self.analysed else 0.0

    @property
    def fish_lost_percent(self) -> float:
        return 100 * self.fish_lost / self.fish_analysed if self.fish_analysed else 0.0


def summarize(results: Iterable[SequenceReplay]) -> ReplaySummary:
    results = list(results)
    analysed = [item for item in results if item.outcome is not ReplayOutcome.NO_TRACE]
    discarded = [item for item in analysed if item.outcome is ReplayOutcome.DISCARDED]

    def count(items: list[SequenceReplay], knowledge: FishKnowledge) -> int:
        return sum(1 for item in items if item.knowledge is knowledge)

    return ReplaySummary(
        total=len(results),
        analysed=len(analysed),
        kept=len(analysed) - len(discarded),
        discarded=len(discarded),
        no_trace=len(results) - len(analysed),
        fish_analysed=count(analysed, FishKnowledge.FISH),
        fish_lost=count(discarded, FishKnowledge.FISH),
        no_fish_analysed=count(analysed, FishKnowledge.NO_FISH),
        no_fish_discarded=count(discarded, FishKnowledge.NO_FISH),
        unknown_discarded=count(discarded, FishKnowledge.UNKNOWN),
    )
