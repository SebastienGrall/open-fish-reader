"""Trace de détection du Counter (``<vidéo>.motion.json``, record_type ``motion_trace``).

Une entrée par image, dans l'ordre exact du MP4 : ``frame_index`` 0 est la
première image décodée de la partie. Chaque zone en mouvement (« blob ») est
une liste de valeurs dont l'ordre est donné par ``blob_fields`` dans l'en-tête,
en pixels de la vidéo. Fichier facultatif : les vidéos d'un Counter antérieur à
1.2.0 n'en ont pas.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

MOTION_TRACE_RECORD_TYPE = "motion_trace"
SUPPORTED_SCHEMA_VERSIONS = {1}
TRACE_SUFFIX = ".motion.json"
# Au-delà, la trace n'est pas chargée (lecture synchrone à l'ouverture d'une partie).
MAX_TRACE_BYTES = 80 * 1024 * 1024
REQUIRED_BLOB_FIELDS = ("x", "y", "width", "height")


class MotionTraceError(Exception):
    """Trace absente de la partie ou illisible."""


@dataclass(frozen=True, slots=True)
class DetectionBlob:
    """Zone en mouvement retenue par le détecteur, en pixels de la vidéo lue."""

    x: float
    y: float
    width: float
    height: float
    area: float | None = None
    # Barycentre de la zone (cx, cy de la trace), sinon centre du rectangle.
    cx: float | None = None
    cy: float | None = None

    @property
    def center(self) -> tuple[float, float]:
        if self.cx is not None and self.cy is not None:
            return self.cx, self.cy
        return self.x + self.width / 2, self.y + self.height / 2

    @property
    def fill_ratio(self) -> float | None:
        """Part du rectangle occupée par la zone (compacité approchée), entre 0 et 1."""
        if self.area is None or self.width <= 0 or self.height <= 0:
            return None
        return min(1.0, self.area / (self.width * self.height))

    def contains(self, x: float, y: float) -> bool:
        return self.x <= x <= self.x + self.width and self.y <= y <= self.y + self.height


@dataclass(frozen=True, slots=True)
class FrameTrace:
    frame_index: int
    blobs: tuple[DetectionBlob, ...] = ()
    blob_count: int | None = None
    max_motion_percent: float | None = None
    triggered_cells: tuple[int, ...] = ()
    global_change_rejected: bool = False


@dataclass(slots=True)
class MotionTrace:
    path: Path
    video_file: str
    frame_width: int
    frame_height: int
    frame_count: int
    trigger_frame_index: int | None
    frames: dict[int, FrameTrace] = field(default_factory=dict)

    def blobs_at(self, frame_index: int) -> tuple[DetectionBlob, ...]:
        frame = self.frames.get(frame_index)
        return frame.blobs if frame else ()

    def blob_at(self, frame_index: int, x: float, y: float) -> DetectionBlob | None:
        """Plus petite zone de l'image qui contient le point (x, y)."""
        candidates = [blob for blob in self.blobs_at(frame_index) if blob.contains(x, y)]
        if not candidates:
            return None
        return min(candidates, key=lambda blob: blob.width * blob.height)

    @property
    def frames_with_blobs(self) -> int:
        return sum(1 for frame in self.frames.values() if frame.blobs)


def trace_path_for(video_path: Path) -> Path:
    """Même nom que la vidéo, comme l'écrit le Counter (``with_suffix``)."""
    return video_path.with_suffix(TRACE_SUFFIX)


def load_motion_trace(
    path: Path,
    video_width: int | None = None,
    video_height: int | None = None,
) -> MotionTrace:
    """Lit une trace ; les coordonnées sont ramenées aux dimensions de la vidéo lue."""
    try:
        size = path.stat().st_size
    except OSError as error:
        raise MotionTraceError(f"Trace de détection introuvable : {path.name}") from error
    if size > MAX_TRACE_BYTES:
        raise MotionTraceError(
            f"Trace de détection trop volumineuse ({size // (1024 * 1024)} Mo) : {path.name}"
        )
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise MotionTraceError(f"Trace de détection illisible : {path.name} ({error})") from error
    return parse_motion_trace(data, path, video_width, video_height)


def parse_motion_trace(
    data: object,
    path: Path,
    video_width: int | None = None,
    video_height: int | None = None,
) -> MotionTrace:
    if not isinstance(data, dict):
        raise MotionTraceError(f"Trace de détection invalide : {path.name}")
    if data.get("record_type") != MOTION_TRACE_RECORD_TYPE:
        raise MotionTraceError(f"{path.name} n'est pas une trace de détection.")
    if data.get("schema_version") not in SUPPORTED_SCHEMA_VERSIONS:
        raise MotionTraceError(
            f"Version de trace non prise en charge : {data.get('schema_version')!r}"
        )
    try:
        trace_width = int(data["frame_width"])
        trace_height = int(data["frame_height"])
        fields = [str(name) for name in data["blob_fields"]]
        raw_frames = data["frames"]
    except (KeyError, TypeError, ValueError) as error:
        raise MotionTraceError(f"En-tête de trace incomplet : {path.name}") from error
    if trace_width <= 0 or trace_height <= 0 or not isinstance(raw_frames, list):
        raise MotionTraceError(f"En-tête de trace incomplet : {path.name}")
    missing = [name for name in REQUIRED_BLOB_FIELDS if name not in fields]
    if missing:
        raise MotionTraceError(f"Champs de zone absents de la trace : {', '.join(missing)}")

    width = video_width or trace_width
    height = video_height or trace_height
    scale_x = width / trace_width
    scale_y = height / trace_height
    positions = {name: fields.index(name) for name in fields}

    frames: dict[int, FrameTrace] = {}
    for entry in raw_frames:
        if not isinstance(entry, dict) or "frame_index" not in entry:
            continue
        frame_index = int(entry["frame_index"])
        raw_blobs = entry.get("blobs") or []
        if len(entry) <= 2 and not raw_blobs:
            continue  # image sans trace : seulement les deux index
        blobs = []
        for raw in raw_blobs:
            blob = _parse_blob(raw, positions, scale_x, scale_y, width, height)
            if blob is not None:
                blobs.append(blob)
        frames[frame_index] = FrameTrace(
            frame_index=frame_index,
            blobs=tuple(blobs),
            blob_count=_optional_int(entry.get("blob_count")),
            max_motion_percent=_optional_float(entry.get("max_motion_percent")),
            triggered_cells=tuple(int(cell) for cell in entry.get("triggered_cells") or ()),
            global_change_rejected=bool(entry.get("global_change_rejected", False)),
        )

    return MotionTrace(
        path=path,
        video_file=str(data.get("video_file") or ""),
        frame_width=width,
        frame_height=height,
        frame_count=_optional_int(data.get("frame_count")) or len(raw_frames),
        trigger_frame_index=_optional_int(data.get("trigger_frame_index")),
        frames=frames,
    )


def _parse_blob(
    raw: object,
    positions: dict[str, int],
    scale_x: float,
    scale_y: float,
    width: int,
    height: int,
) -> DetectionBlob | None:
    if not isinstance(raw, list | tuple):
        return None
    try:
        x = float(raw[positions["x"]]) * scale_x
        y = float(raw[positions["y"]]) * scale_y
        blob_width = float(raw[positions["width"]]) * scale_x
        blob_height = float(raw[positions["height"]]) * scale_y
        area = float(raw[positions["area"]]) * scale_x * scale_y if "area" in positions else None
        cx = float(raw[positions["cx"]]) * scale_x if "cx" in positions else None
        cy = float(raw[positions["cy"]]) * scale_y if "cy" in positions else None
    except (IndexError, TypeError, ValueError):
        return None
    # Ramené dans l'image (les contraintes des rectangles annotés l'exigent).
    x = min(max(0.0, x), float(width))
    y = min(max(0.0, y), float(height))
    blob_width = min(blob_width, width - x)
    blob_height = min(blob_height, height - y)
    if blob_width <= 0 or blob_height <= 0:
        return None
    return DetectionBlob(x, y, blob_width, blob_height, area, cx, cy)


def _optional_int(value: object) -> int | None:
    try:
        return None if value is None else int(value)
    except (TypeError, ValueError):
        return None


def _optional_float(value: object) -> float | None:
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None
