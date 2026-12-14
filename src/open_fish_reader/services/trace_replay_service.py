from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from ..analysis.trace_replay import (
    FishKnowledge,
    ImageRect,
    ReplaySettings,
    ReplaySummary,
    SequenceReplay,
    replay_sequence,
    summarize,
)
from ..database.connection import open_database
from ..domain.image_zone import ImageZone, zones_at
from ..domain.indexed_video_part import IndexedVideoPart
from ..video.motion_trace import MotionTrace, MotionTraceError, load_motion_trace, trace_path_for
from .playback_queue_service import PlaybackQueueService

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[int, int, str], None]
CancelCallback = Callable[[], bool]


class TraceReplayCancelledError(Exception):
    """Analyse interrompue par l'utilisateur."""


@dataclass(frozen=True, slots=True)
class ReplayRun:
    settings: ReplaySettings
    day_dates: tuple[str, ...]
    results: tuple[SequenceReplay, ...]
    unreadable_traces: int = 0
    use_region: bool = False
    use_exclusions: bool = False

    @property
    def summary(self) -> ReplaySummary:
        return summarize(self.results)

    def outcome_by_event(self) -> dict[int, str]:
        return {item.event_id: item.outcome.value for item in self.results}


def fish_knowledge(parts: list[IndexedVideoPart]) -> FishKnowledge:
    """Ce que le dépouillement et l'annotation disent déjà de la séquence."""
    if any(part.observation_count > 0 for part in parts):
        return FishKnowledge.FISH
    annotation = parts[0].annotation_status if parts else None
    contains_fish = parts[0].annotation_contains_fish if parts else None
    if annotation == "completed" and contains_fish is True:
        return FishKnowledge.FISH
    if annotation == "completed" and contains_fish is False:
        return FishKnowledge.NO_FISH
    if parts and all(part.review_status == "read" for part in parts):
        return FishKnowledge.NO_FISH
    return FishKnowledge.UNKNOWN


def sequence_settings(
    settings: ReplaySettings,
    part: IndexedVideoPart,
    zones: list[ImageZone],
    use_region: bool,
    use_exclusions: bool,
) -> ReplaySettings:
    """Critères complétés des zones de l'image en vigueur au début de la séquence."""
    if not zones or not (use_region or use_exclusions):
        return settings
    region, exclusions = zones_at(zones, part.video_start_time)

    def rect(zone: ImageZone) -> ImageRect:
        return ImageRect(*zone.scaled_to(part.frame_width, part.frame_height))

    return replace(
        settings,
        region_of_interest=(
            rect(region) if use_region and region is not None else settings.region_of_interest
        ),
        exclusion_zones=(
            settings.exclusion_zones + tuple(rect(zone) for zone in exclusions)
            if use_exclusions
            else settings.exclusion_zones
        ),
    )


class TraceReplayService:
    def __init__(self) -> None:
        self._queue = PlaybackQueueService()

    def indexed_days(self, database_path: Path) -> list[str]:
        connection = open_database(database_path)
        try:
            rows = connection.execute("SELECT day_date FROM days ORDER BY day_date").fetchall()
            return [str(row["day_date"]) for row in rows]
        finally:
            connection.close()

    def run(
        self,
        database_path: Path,
        station_folder: Path,
        day_dates: list[str],
        settings: ReplaySettings,
        progress: ProgressCallback | None = None,
        is_cancelled: CancelCallback | None = None,
        event_ids: set[int] | None = None,
        zones: Sequence[ImageZone] = (),
        use_region: bool = False,
        use_exclusions: bool = False,
    ) -> ReplayRun:
        """Rejoue les séquences des journées (ou seulement ``event_ids``).

        La zone utile et les zones d'exclusion appliquées à une séquence sont
        celles en vigueur à son début, ramenées aux dimensions de sa vidéo.
        """
        progress = progress or (lambda *_args: None)
        is_cancelled = is_cancelled or (lambda: False)

        sequences: list[tuple[str, list[IndexedVideoPart]]] = []
        for day_date in day_dates:
            by_event: dict[int, list[IndexedVideoPart]] = {}
            for part in self._queue.load_day(database_path, station_folder, day_date):
                if event_ids is not None and part.event_id not in event_ids:
                    continue
                by_event.setdefault(part.event_id, []).append(part)
            sequences += [(day_date, parts) for parts in by_event.values()]

        results: list[SequenceReplay] = []
        unreadable = 0
        total = len(sequences)
        for index, (day_date, parts) in enumerate(sequences):
            if is_cancelled():
                raise TraceReplayCancelledError
            progress(index, total, f"{day_date} · {parts[0].source_event_id}")
            traces: list[MotionTrace | None] = []
            for part in parts:
                trace, readable = self._load(part)
                unreadable += 0 if readable else 1
                traces.append(trace)
            results.append(
                replay_sequence(
                    event_id=parts[0].event_id,
                    source_event_id=parts[0].source_event_id,
                    day_date=day_date,
                    start_time=parts[0].video_start_time.isoformat(timespec="seconds"),
                    traces=traces,
                    knowledge=fish_knowledge(parts),
                    settings=sequence_settings(
                        settings, parts[0], list(zones), use_region, use_exclusions
                    ),
                )
            )
        progress(total, total, "Bilan")
        return ReplayRun(
            settings,
            tuple(day_dates),
            tuple(results),
            unreadable,
            use_region,
            use_exclusions,
        )

    @staticmethod
    def _load(part: IndexedVideoPart) -> tuple[MotionTrace | None, bool]:
        path = trace_path_for(part.video_path)
        if not path.is_file():
            return None, True
        try:
            return load_motion_trace(path, part.frame_width, part.frame_height), True
        except MotionTraceError as error:
            logger.warning("Trace ignorée pendant l'analyse : %s", error)
            return None, False
