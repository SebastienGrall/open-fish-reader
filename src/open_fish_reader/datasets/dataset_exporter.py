from __future__ import annotations

import logging
import platform
import shutil
import sqlite3
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from uuid import uuid4

import av
from PySide6.QtGui import QImage

from ..database.connection import open_database
from ..version import APP_VERSION
from .dataset_format import (
    IMAGES_FOLDER,
    OBJECT_COLUMNS,
    OBJECTS_FILE,
    SEQUENCE_COLUMNS,
    SEQUENCES_FILE,
    VIDEO_PART_COLUMNS,
    VIDEO_PARTS_FILE,
    VIDEOS_FOLDER,
    write_csv,
    write_manifest,
)
from .frame_extractor import FrameTarget, extract_frames

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[int, int, str], None]
CancelCallback = Callable[[], bool]


class DatasetExportCancelledError(Exception):
    """L'export a été annulé par l'utilisateur."""


@dataclass(frozen=True, slots=True)
class DatasetExportOptions:
    destination_parent: Path
    completed_only: bool = True
    include_images: bool = True
    include_videos: bool = True
    annotator: str | None = None


@dataclass(slots=True)
class DatasetExportResult:
    output_folder: Path
    sequence_count: int = 0
    object_count: int = 0
    image_count: int = 0
    video_count: int = 0
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class DatasetExportPreview:
    completed_count: int
    in_progress_count: int
    object_count: int


class DatasetExporter:
    """Exporte les annotations d'une base de station vers un dossier autonome."""

    def preview(self, database_path: Path) -> DatasetExportPreview:
        connection = open_database(database_path)
        try:
            rows = connection.execute(
                "SELECT status, COUNT(*) AS n FROM event_annotations GROUP BY status"
            ).fetchall()
            counts = {str(row["status"]): int(row["n"]) for row in rows}
            objects = connection.execute("SELECT COUNT(*) FROM annotation_objects").fetchone()[0]
        finally:
            connection.close()
        return DatasetExportPreview(
            completed_count=counts.get("completed", 0),
            in_progress_count=counts.get("in_progress", 0),
            object_count=int(objects),
        )

    def export(
        self,
        database_path: Path,
        options: DatasetExportOptions,
        progress: ProgressCallback = lambda _current, _total, _label: None,
        is_cancelled: CancelCallback = lambda: False,
    ) -> DatasetExportResult:
        connection = open_database(database_path)
        try:
            station = connection.execute(
                "SELECT station_name, station_slug, source_folder FROM stations LIMIT 1"
            ).fetchone()
            if station is None:
                raise ValueError("La base ne contient aucune station.")
            sequences = self._load_sequences(connection, options.completed_only)
            event_ids = [int(row["event_id"]) for row in sequences]
            parts = self._load_parts(connection, event_ids)
            objects = self._load_objects(connection, event_ids)
        finally:
            connection.close()

        station_name = str(station["station_name"])
        station_slug = str(station["station_slug"])
        source_folder = Path(str(station["source_folder"]))
        exported_at = datetime.now().astimezone()
        export_id = str(uuid4())
        host = platform.node() or "poste"

        options.destination_parent.mkdir(parents=True, exist_ok=True)
        folder_name = f"ofr_dataset_{station_slug}_{_safe(host)}_{exported_at:%Y%m%d_%H%M%S}"
        final_folder = options.destination_parent / folder_name
        if final_folder.exists():
            raise FileExistsError(f"Le dossier existe déjà : {final_folder}")
        # Écriture dans un dossier temporaire : un export interrompu ne laisse
        # jamais un jeu de données incomplet qui ressemblerait à un vrai.
        work_folder = options.destination_parent / f".{folder_name}.partial"
        if work_folder.exists():
            shutil.rmtree(work_folder)
        work_folder.mkdir()

        result = DatasetExportResult(output_folder=final_folder)
        try:
            parts_by_event: dict[int, list[sqlite3.Row]] = defaultdict(list)
            for part in parts:
                parts_by_event[int(part["event_id"])].append(part)

            total_steps = len(parts) + 1
            step = 0

            image_paths: dict[tuple[int, int], str] = {}
            boxes_by_part: dict[int, list[sqlite3.Row]] = defaultdict(list)
            for item in objects:
                boxes_by_part[int(item["video_part_id"])].append(item)

            video_paths: dict[int, str] = {}
            for part in parts:
                if is_cancelled():
                    raise DatasetExportCancelledError
                step += 1
                progress(step, total_steps, str(part["video_file_name"]))
                video_file = source_folder / str(part["video_relative_path"])
                part_id = int(part["id"])

                if not video_file.is_file():
                    result.warnings.append(f"Vidéo introuvable : {video_file}")
                    continue

                if options.include_videos:
                    relative = f"{VIDEOS_FOLDER}/{station_slug}/{part['video_file_name']}"
                    target = work_folder / relative
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(video_file, target)
                    video_paths[part_id] = relative
                    result.video_count += 1

                if options.include_images and boxes_by_part.get(part_id):
                    self._export_images(
                        work_folder,
                        station_slug,
                        video_file,
                        part,
                        boxes_by_part[part_id],
                        image_paths,
                        result,
                    )

            progress(total_steps, total_steps, "Écriture des tables")
            result.sequence_count = write_csv(
                work_folder / SEQUENCES_FILE,
                SEQUENCE_COLUMNS,
                (
                    {
                        "station_name": station_name,
                        "station_slug": station_slug,
                        "source_event_id": row["source_event_id"],
                        "day": row["day_date"],
                        "event_start_time": row["event_start_time"],
                        "status": row["status"],
                        "contains_fish": (
                            None if row["contains_fish"] is None else bool(row["contains_fish"])
                        ),
                        "conditions": row["conditions"] or "",
                        "comment": row["comment"],
                        "annotation_created_at": row["created_at"],
                        "annotation_updated_at": row["updated_at"],
                        "export_id": export_id,
                    }
                    for row in sequences
                ),
            )
            source_ids = {int(row["event_id"]): str(row["source_event_id"]) for row in sequences}
            write_csv(
                work_folder / VIDEO_PARTS_FILE,
                VIDEO_PART_COLUMNS,
                (
                    {
                        "station_name": station_name,
                        "source_event_id": source_ids[int(part["event_id"])],
                        "part_number": part["part_number"],
                        "video_file_name": part["video_file_name"],
                        "video_path": video_paths.get(int(part["id"]), ""),
                        "video_start_time": part["video_start_time"],
                        "video_end_time": part["video_end_time"],
                        "frame_count": part["declared_frame_count"],
                        "fps": part["declared_fps"],
                        "frame_width": part["frame_width"],
                        "frame_height": part["frame_height"],
                    }
                    for part in parts
                ),
            )
            result.object_count = write_csv(
                work_folder / OBJECTS_FILE,
                OBJECT_COLUMNS,
                (self._object_row(item, station_name, source_ids, image_paths) for item in objects),
            )
            write_manifest(
                work_folder,
                {
                    "kind": "export",
                    "export_id": export_id,
                    "exported_at": exported_at.isoformat(timespec="seconds"),
                    "app_version": APP_VERSION,
                    "host": host,
                    "annotator": options.annotator,
                    "stations": [{"station_name": station_name, "station_slug": station_slug}],
                    "options": {
                        "completed_only": options.completed_only,
                        "include_images": options.include_images,
                        "include_videos": options.include_videos,
                    },
                    "counts": {
                        "sequences": result.sequence_count,
                        "objects": result.object_count,
                        "images": result.image_count,
                        "videos": result.video_count,
                    },
                    "sources": [
                        {"export_id": export_id, "host": host, "annotator": options.annotator}
                    ],
                    "warnings": result.warnings,
                },
            )
            work_folder.rename(final_folder)
        except BaseException:
            shutil.rmtree(work_folder, ignore_errors=True)
            raise

        logger.info(
            "Jeu de données exporté : %s | séquences=%s objets=%s images=%s vidéos=%s",
            final_folder,
            result.sequence_count,
            result.object_count,
            result.image_count,
            result.video_count,
        )
        return result

    # ------------------------------------------------------------------

    @staticmethod
    def _load_sequences(connection: sqlite3.Connection, completed_only: bool) -> list[sqlite3.Row]:
        return connection.execute(
            f"""
            SELECT
                event_annotations.*,
                events.source_event_id,
                events.event_start_time,
                days.day_date,
                (
                    SELECT group_concat(condition_code, '|')
                    FROM (
                        SELECT condition_code FROM event_annotation_conditions
                        WHERE event_annotation_conditions.event_id = event_annotations.event_id
                        ORDER BY condition_code
                    )
                ) AS conditions
            FROM event_annotations
            JOIN events ON events.id = event_annotations.event_id
            JOIN days ON days.id = events.day_id
            {"WHERE event_annotations.status = 'completed'" if completed_only else ""}
            ORDER BY events.event_start_time, events.id
            """
        ).fetchall()

    @staticmethod
    def _load_parts(connection: sqlite3.Connection, event_ids: list[int]) -> list[sqlite3.Row]:
        if not event_ids:
            return []
        placeholders = ", ".join("?" for _ in event_ids)
        return connection.execute(
            f"""
            SELECT * FROM video_parts
            WHERE event_id IN ({placeholders})
            ORDER BY event_id, part_number
            """,
            tuple(event_ids),
        ).fetchall()

    @staticmethod
    def _load_objects(connection: sqlite3.Connection, event_ids: list[int]) -> list[sqlite3.Row]:
        if not event_ids:
            return []
        placeholders = ", ".join("?" for _ in event_ids)
        return connection.execute(
            f"""
            SELECT
                annotation_objects.*,
                annotation_objects.updated_at AS object_updated_at,
                annotation_boxes.video_part_id,
                annotation_boxes.frame_number,
                annotation_boxes.pts,
                annotation_boxes.x,
                annotation_boxes.y,
                annotation_boxes.width,
                annotation_boxes.height,
                annotation_boxes.frame_width,
                annotation_boxes.frame_height,
                annotation_boxes.geometry_origin,
                video_parts.part_number,
                video_parts.video_file_name,
                taxa.tax_code,
                taxa.common_name,
                taxa.sandre_code,
                taxa.scientific_name,
                annotation_non_fish_classes.code AS non_fish_code,
                annotation_non_fish_classes.label AS non_fish_label
            FROM annotation_objects
            JOIN annotation_boxes ON annotation_boxes.object_id = annotation_objects.id
            JOIN video_parts ON video_parts.id = annotation_boxes.video_part_id
            LEFT JOIN taxa ON taxa.id = annotation_objects.taxon_id
            LEFT JOIN annotation_non_fish_classes
                ON annotation_non_fish_classes.id = annotation_objects.non_fish_class_id
            WHERE annotation_objects.event_id IN ({placeholders})
            ORDER BY annotation_objects.event_id, annotation_objects.id
            """,
            tuple(event_ids),
        ).fetchall()

    @staticmethod
    def _export_images(
        work_folder: Path,
        station_slug: str,
        video_file: Path,
        part: sqlite3.Row,
        boxes: list[sqlite3.Row],
        image_paths: dict[tuple[int, int], str],
        result: DatasetExportResult,
    ) -> None:
        targets = {
            FrameTarget(
                int(box["frame_number"]), int(box["pts"]) if box["pts"] is not None else None
            )
            for box in boxes
        }
        try:
            frames = extract_frames(video_file, sorted(targets, key=lambda t: t.frame_number))
        except (av.error.FFmpegError, OSError, ValueError) as error:
            result.warnings.append(f"Décodage impossible de {video_file.name} : {error}")
            return

        part_id = int(part["id"])
        for target in targets:
            array = frames.get(target)
            if array is None:
                result.warnings.append(
                    f"Image {target.frame_number + 1} introuvable dans {video_file.name}"
                )
                continue
            relative = (
                f"{IMAGES_FOLDER}/{station_slug}/"
                f"{Path(str(part['video_file_name'])).stem}_f{target.frame_number:05d}.png"
            )
            path = work_folder / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            height, width, _channels = array.shape
            image = QImage(array.data, width, height, array.strides[0], QImage.Format.Format_RGB888)
            if not image.save(str(path), "PNG"):
                result.warnings.append(f"Écriture impossible : {path}")
                continue
            image_paths[(part_id, target.frame_number)] = relative
            result.image_count += 1

    @staticmethod
    def _object_row(
        item: sqlite3.Row,
        station_name: str,
        source_ids: dict[int, str],
        image_paths: dict[tuple[int, int], str],
    ) -> dict[str, object]:
        is_fish = item["taxon_id"] is not None
        x, y = float(item["x"]), float(item["y"])
        width, height = float(item["width"]), float(item["height"])
        frame_width, frame_height = int(item["frame_width"]), int(item["frame_height"])
        return {
            "object_uuid": item["object_uuid"],
            "station_name": station_name,
            "source_event_id": source_ids[int(item["event_id"])],
            "category": "fish" if is_fish else "non_fish",
            "class_code": item["tax_code"] if is_fish else item["non_fish_code"],
            "class_label": item["common_name"] if is_fish else item["non_fish_label"],
            "taxon_sandre_code": item["sandre_code"] if is_fish else None,
            "taxon_scientific_name": item["scientific_name"] if is_fish else None,
            "migration_direction": item["migration_direction"],
            "visual_direction": item["visual_direction"],
            "confidence": item["confidence"],
            "source": item["source"],
            "geometry_origin": item["geometry_origin"],
            "model_version": item["model_version"],
            "score": item["score"],
            "comment": item["comment"],
            "part_number": item["part_number"],
            "video_file_name": item["video_file_name"],
            "frame_number": item["frame_number"],
            "pts": item["pts"],
            "x": round(x, 2),
            "y": round(y, 2),
            "width": round(width, 2),
            "height": round(height, 2),
            "frame_width": frame_width,
            "frame_height": frame_height,
            "center_x_norm": round((x + width / 2) / frame_width, 6),
            "center_y_norm": round((y + height / 2) / frame_height, 6),
            "width_norm": round(width / frame_width, 6),
            "height_norm": round(height / frame_height, 6),
            "image_path": image_paths.get(
                (int(item["video_part_id"]), int(item["frame_number"])), ""
            ),
            "object_updated_at": item["object_updated_at"],
        }


def _safe(value: str) -> str:
    cleaned = "".join(character if character.isalnum() else "-" for character in value)
    return cleaned.strip("-")[:40] or "poste"
