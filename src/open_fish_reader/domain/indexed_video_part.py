from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


@dataclass(frozen=True, slots=True)
class IndexedVideoPart:
    id: int
    event_id: int
    source_event_id: str
    part_number: int
    video_path: Path
    video_start_time: datetime
    video_end_time: datetime
    frame_count: int
    recording_fps: float
    frame_width: int
    frame_height: int
    review_status: str = "unread"
    observation_count: int = 0
    error_message: str | None = None
    last_viewed_frame: int | None = None
    # Annotation de l'événement parent (None : séquence non annotée).
    annotation_status: str | None = None
    annotation_contains_fish: bool | None = None
