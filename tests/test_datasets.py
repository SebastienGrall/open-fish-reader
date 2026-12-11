from __future__ import annotations

import csv
import json
import shutil
from datetime import datetime
from pathlib import Path

import av
import numpy as np
import pytest
from PySide6.QtGui import QImage

from open_fish_reader.database.connection import open_database
from open_fish_reader.datasets.dataset_aggregator import aggregate_datasets, main
from open_fish_reader.datasets.dataset_exporter import DatasetExporter, DatasetExportOptions
from open_fish_reader.datasets.dataset_format import DatasetFormatError, read_manifest
from open_fish_reader.datasets.frame_extractor import FrameTarget, extract_frames
from open_fish_reader.domain.annotation import BoxGeometry
from open_fish_reader.services.annotation_service import AnnotationObjectValue, AnnotationService

FRAME_COUNT = 12
OBSERVED_AT = datetime.fromisoformat("2026-11-08T00:02:34.000+01:00")


def _write_video(path: Path) -> list[int]:
    """Vidéo 640x540 dont l'image i est d'un gris uniforme 20 * i. Renvoie les PTS."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with av.open(str(path), "w") as container:
        stream = container.add_stream("mpeg4", rate=20)
        stream.width, stream.height, stream.pix_fmt = 640, 540, "yuv420p"
        for index in range(FRAME_COUNT):
            array = np.full((540, 640, 3), 20 * index, dtype=np.uint8)
            frame = av.VideoFrame.from_ndarray(array, format="rgb24")
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)
    with av.open(str(path)) as container:
        return [frame.pts for frame in container.decode(container.streams.video[0])]


@pytest.fixture
def station(annotation_database: Path, tmp_path: Path):
    """Base de station dont les deux événements ont une vraie vidéo."""
    source = tmp_path / "source"
    pts = {}
    for part_id in (1, 2):
        relative = f"2026-11-08/videos/event{part_id}_part001.mp4"
        pts[part_id] = _write_video(source / relative)
        connection = open_database(annotation_database)
        with connection:
            connection.execute(
                "UPDATE video_parts SET video_relative_path = ?, video_file_name = ? WHERE id = ?",
                (relative, Path(relative).name, part_id),
            )
            connection.execute("UPDATE stations SET source_folder = ?", (str(source),))
        connection.close()
    return annotation_database, pts


def _annotate_fish(database: Path, frame_number: int, pts: int | None, direction: int = 1) -> None:
    AnnotationService().create_object(
        database,
        station_id=1,
        event_id=1,
        value=AnnotationObjectValue(1, None, direction, "certain", None),
        box=BoxGeometry(1, frame_number, pts, 100.0, 50.0, 200.0, 80.0),
        observed_at=OBSERVED_AT,
    )


def _rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as source:
        return list(csv.DictReader(source))


def test_frame_extractor_matches_pts_and_index(tmp_path: Path) -> None:
    video = tmp_path / "clip.mp4"
    pts = _write_video(video)
    frames = extract_frames(video, [FrameTarget(3, pts[3]), FrameTarget(7, None)])
    assert abs(float(frames[FrameTarget(3, pts[3])].mean()) - 60) < 6
    assert abs(float(frames[FrameTarget(7, None)].mean()) - 140) < 6


def test_export_completed_sequences(station, tmp_path: Path) -> None:
    database, pts = station
    _annotate_fish(database, 5, pts[1][5])
    service = AnnotationService()
    service.set_condition(database, 1, "bubbling", True)
    service.complete_event(database, 1)
    service.complete_event(database, 2)
    # Une séquence en cours n'est pas exportée par défaut.
    connection = open_database(database)
    with connection:
        connection.execute(
            "INSERT INTO events (id, day_id, source_event_id, station_name, event_start_time,"
            " event_detection_time, first_video_start_time, last_video_end_time, part_count,"
            " total_frame_count, total_duration_ms, created_at, updated_at)"
            " SELECT 3, day_id, 'event_3', station_name, event_start_time, event_detection_time,"
            " first_video_start_time, last_video_end_time, 0, 0, 0, created_at, updated_at"
            " FROM events WHERE id = 1"
        )
    connection.close()
    service.set_condition(database, 3, "turbidity", True)

    result = DatasetExporter().export(
        database, DatasetExportOptions(tmp_path / "exports", annotator="SG")
    )

    folder = result.output_folder
    assert (result.sequence_count, result.object_count) == (2, 1)
    assert (result.image_count, result.video_count) == (1, 2)
    assert result.warnings == []
    assert not list((tmp_path / "exports").glob(".*partial"))

    sequences = {row["source_event_id"]: row for row in _rows(folder / "sequences.csv")}
    assert sequences["event_1"]["contains_fish"] == "1"
    assert sequences["event_1"]["conditions"] == "bubbling"
    assert sequences["event_2"]["contains_fish"] == "0"

    (fish,) = _rows(folder / "objects.csv")
    assert fish["category"] == "fish" and fish["class_code"] == "TRF"
    assert float(fish["center_x_norm"]) == pytest.approx(200 / 640)
    assert float(fish["height_norm"]) == pytest.approx(80 / 540)
    image = QImage(str(folder / fish["image_path"]))
    assert (image.width(), image.height()) == (640, 540)
    assert abs(image.pixelColor(320, 270).red() - 100) < 8

    parts = _rows(folder / "video_parts.csv")
    assert all((folder / row["video_path"]).is_file() for row in parts)

    manifest = read_manifest(folder)
    assert manifest["kind"] == "export"
    assert manifest["annotator"] == "SG"


def test_export_reports_missing_video(station, tmp_path: Path) -> None:
    database, _pts = station
    AnnotationService().complete_event(database, 2)
    source = Path(
        open_database(database).execute("SELECT source_folder FROM stations").fetchone()[0]
    )
    (source / "2026-11-08/videos/event2_part001.mp4").unlink()

    result = DatasetExporter().export(database, DatasetExportOptions(tmp_path / "exports"))

    assert result.sequence_count == 1
    assert result.video_count == 0
    assert any("introuvable" in warning for warning in result.warnings)


def _post_copy(database: Path, tmp_path: Path, name: str) -> Path:
    copy = tmp_path / f"{name}.sqlite"
    shutil.copy2(database, copy)
    return copy


def test_aggregation_merges_posts_and_reports_conflicts(station, tmp_path: Path) -> None:
    database, pts = station
    _annotate_fish(database, 5, pts[1][5])
    AnnotationService().complete_event(database, 1)

    # Deux postes partent de la même base, puis divergent.
    post_a = _post_copy(database, tmp_path, "post_a")
    post_b = _post_copy(database, tmp_path, "post_b")
    AnnotationService().complete_event(post_a, 2)  # seulement sur A
    connection = open_database(post_b)
    with connection:
        connection.execute("UPDATE annotation_objects SET migration_direction = -1")
        connection.execute(
            "UPDATE event_annotations SET updated_at = '2030-01-01T00:00:00.000+01:00'"
        )
    connection.close()

    export_a = DatasetExporter().export(post_a, DatasetExportOptions(tmp_path / "a"))
    export_b = DatasetExporter().export(post_b, DatasetExportOptions(tmp_path / "b"))
    destination = tmp_path / "merged"

    result = aggregate_datasets(
        [export_a.output_folder, export_b.output_folder, export_a.output_folder], destination
    )

    assert result.source_count == 2
    assert result.sequence_count == 2
    assert result.conflict_count == 1
    assert result.missing_media == []
    (conflict,) = _rows(destination / "conflicts.csv")
    assert conflict["source_event_id"] == "event_1"
    (fish,) = _rows(destination / "objects.csv")
    assert fish["migration_direction"] == "-1"  # version la plus récente (poste B)
    assert (destination / fish["image_path"]).is_file()
    manifest = json.loads((destination / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["kind"] == "aggregate"
    assert len(manifest["sources"]) == 2
    assert manifest["counts"]["sequences_with_fish"] == 1


def test_identical_exports_do_not_conflict(station, tmp_path: Path) -> None:
    database, _pts = station
    AnnotationService().complete_event(database, 2)
    first = DatasetExporter().export(database, DatasetExportOptions(tmp_path / "one"))
    second = DatasetExporter().export(database, DatasetExportOptions(tmp_path / "two"))

    assert (
        main([str(tmp_path / "merged"), str(first.output_folder), str(second.output_folder)]) == 0
    )
    assert _rows(tmp_path / "merged" / "conflicts.csv") == []
    assert len(_rows(tmp_path / "merged" / "sequences.csv")) == 1


def test_aggregation_rejects_foreign_folder_and_used_destination(tmp_path: Path) -> None:
    foreign = tmp_path / "foreign"
    foreign.mkdir()
    (foreign / "manifest.json").write_text('{"format": "autre"}', encoding="utf-8")
    with pytest.raises(DatasetFormatError):
        aggregate_datasets([foreign], tmp_path / "out")

    used = tmp_path / "used"
    used.mkdir()
    (used / "file.txt").write_text("x", encoding="utf-8")
    with pytest.raises(FileExistsError):
        aggregate_datasets([foreign], used)
