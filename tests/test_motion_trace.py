from __future__ import annotations

import csv
import json
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QPointF
from PySide6.QtGui import QImage

from open_fish_reader.database.connection import open_database
from open_fish_reader.domain.annotation import BoxGeometry
from open_fish_reader.domain.indexed_video_part import IndexedVideoPart
from open_fish_reader.services.annotation_service import AnnotationObjectValue, AnnotationService
from open_fish_reader.video.frame import DecodedFrame
from open_fish_reader.video.motion_trace import (
    MotionTraceError,
    load_motion_trace,
    parse_motion_trace,
    trace_path_for,
)

START = datetime.fromisoformat("2026-11-08T00:02:34.000+01:00")


def counter_trace(**header) -> dict:
    """Trace au format écrit par le Counter 1.2.0 (video_recorder._write_motion_trace)."""
    data = {
        "schema_version": 1,
        "record_type": "motion_trace",
        "event_id": "event_1",
        "station_name": "Station",
        "video_file": "v_part001.mp4",
        "part_number": 1,
        "recording_fps": 20.0,
        "frame_width": 640,
        "frame_height": 540,
        "frame_count": 4,
        "trigger_frame_index": 2,
        "blob_fields": ["x", "y", "width", "height", "area", "cx", "cy"],
        "frames": [
            {"frame_index": 0, "event_frame_index": 0},
            {
                "frame_index": 1,
                "event_frame_index": 1,
                "capture_time": "2026-11-08T00:02:34.050+01:00",
                "max_motion_percent": 0.4,
                "triggered_cells": [],
                "cell_levels": {},
                "global_change_rejected": False,
                "blob_count": 0,
                "blobs": [],
            },
            {
                "frame_index": 2,
                "event_frame_index": 2,
                "max_motion_percent": 6.2,
                "triggered_cells": [12, 13],
                "blob_count": 3,
                "blobs": [
                    [100, 50, 200, 80, 9000, 200.0, 90.0],
                    [150, 60, 30, 20, 400, 165.0, 70.0],
                    [600, 500, 80, 80, 300, 630.0, 520.0],
                ],
            },
            {"frame_index": 3, "event_frame_index": 3},
        ],
    }
    data.update(header)
    return data


def test_parse_counter_trace() -> None:
    trace = parse_motion_trace(counter_trace(), Path("v_part001.motion.json"), 640, 540)

    assert trace.trigger_frame_index == 2
    assert set(trace.frames) == {1, 2}  # images sans trace ignorées
    assert trace.frames_with_blobs == 1
    assert trace.blobs_at(0) == ()
    frame = trace.frames[2]
    assert frame.triggered_cells == (12, 13)
    assert frame.blob_count == 3
    large, small, edge = frame.blobs
    assert (large.x, large.y, large.width, large.height, large.area) == (100, 50, 200, 80, 9000)
    # Zone qui déborde : ramenée dans l'image.
    assert (edge.x + edge.width, edge.y + edge.height) == (640, 540)
    # La plus petite zone qui contient le point est proposée.
    assert trace.blob_at(2, 160, 65) == small
    assert trace.blob_at(2, 120, 120) == large
    assert trace.blob_at(2, 10, 10) is None
    assert trace.blob_at(1, 160, 65) is None


def test_blob_fields_order_and_scaling() -> None:
    data = counter_trace(
        frame_width=320,
        frame_height=270,
        blob_fields=["area", "x", "y", "width", "height"],
        frames=[{"frame_index": 5, "event_frame_index": 5, "blobs": [[99, 10, 20, 30, 40]]}],
    )
    (blob,) = parse_motion_trace(data, Path("t.motion.json"), 640, 540).blobs_at(5)
    assert (blob.x, blob.y, blob.width, blob.height) == (20, 40, 60, 80)
    assert blob.area == 99 * 4  # surface ramenée à l'échelle de la vidéo
    assert blob.center == (50, 80)  # pas de cx, cy : centre du rectangle


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"record_type": "video_part"}, "n'est pas une trace"),
        ({"schema_version": 2}, "non prise en charge"),
        ({"blob_fields": ["x", "y", "area"]}, "width, height"),
        ({"frame_width": 0}, "incomplet"),
    ],
)
def test_invalid_traces_are_rejected(change: dict, message: str) -> None:
    with pytest.raises(MotionTraceError, match=message):
        parse_motion_trace(counter_trace(**change), Path("t.motion.json"))


def test_load_trace_next_to_video(tmp_path: Path) -> None:
    video = tmp_path / "Station_20261108_000234_part001.mp4"
    path = trace_path_for(video)
    assert path.name == "Station_20261108_000234_part001.motion.json"
    with pytest.raises(MotionTraceError, match="introuvable"):
        load_motion_trace(path)
    path.write_text("{pas du json", encoding="utf-8")
    with pytest.raises(MotionTraceError, match="illisible"):
        load_motion_trace(path)
    path.write_text(json.dumps(counter_trace()), encoding="utf-8")
    assert load_motion_trace(path).frames_with_blobs == 1


def test_geometry_origin_is_stored_and_validated(annotation_database: Path) -> None:
    service = AnnotationService()
    value = AnnotationObjectValue(1, None, 1, "certain", None)
    result = service.create_object(
        annotation_database,
        station_id=1,
        event_id=1,
        value=value,
        box=BoxGeometry(1, 2, None, 100, 50, 200, 80, geometry_origin="counter_detector"),
        observed_at=START,
    )
    (item,) = service.list_objects_for_event(annotation_database, 1)
    assert item.id == result.object_id
    assert item.source == "manual"  # validé par l'opérateur
    assert item.boxes[0].geometry_origin == "counter_detector"

    with pytest.raises(ValueError, match="Origine de rectangle"):
        service.create_object(
            annotation_database,
            station_id=1,
            event_id=1,
            value=value,
            box=BoxGeometry(1, 3, None, 1, 1, 5, 5, geometry_origin="autre"),
            observed_at=START,
        )


def test_existing_boxes_default_to_drawn(annotation_database: Path) -> None:
    AnnotationService().create_object(
        annotation_database,
        station_id=1,
        event_id=1,
        value=AnnotationObjectValue(1, None, 0, "certain", None),
        box=BoxGeometry(1, 2, None, 10, 10, 20, 20),
        observed_at=START,
    )
    connection = open_database(annotation_database)
    origin = connection.execute("SELECT geometry_origin FROM annotation_boxes").fetchone()[0]
    with pytest.raises(Exception, match="CHECK"):
        connection.execute("UPDATE annotation_boxes SET geometry_origin = 'x'")
    connection.close()
    assert origin == "drawn"


def test_export_and_aggregate_geometry_origin(annotation_database: Path, tmp_path: Path) -> None:
    from open_fish_reader.datasets.dataset_aggregator import aggregate_datasets
    from open_fish_reader.datasets.dataset_exporter import DatasetExporter, DatasetExportOptions

    service = AnnotationService()
    service.create_object(
        annotation_database,
        station_id=1,
        event_id=1,
        value=AnnotationObjectValue(1, None, 1, "certain", None),
        box=BoxGeometry(1, 2, None, 100, 50, 200, 80, geometry_origin="counter_detector"),
        observed_at=START,
    )
    service.complete_event(annotation_database, 1)
    options = DatasetExportOptions(tmp_path / "exports", include_images=False, include_videos=False)
    folder = DatasetExporter().export(annotation_database, options).output_folder

    objects = folder / "objects.csv"
    with objects.open(encoding="utf-8", newline="") as source:
        (row,) = list(csv.DictReader(source))
    assert row["geometry_origin"] == "counter_detector"

    # Un export de la version 0.10.0 n'a pas la colonne : elle vaut « drawn ».
    with objects.open(encoding="utf-8", newline="") as source:
        rows = list(csv.DictReader(source))
    old_columns = [name for name in rows[0] if name != "geometry_origin"]
    with objects.open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=old_columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    destination = tmp_path / "merged"
    aggregate_datasets([folder], destination)
    with (destination / "objects.csv").open(encoding="utf-8", newline="") as source:
        (merged,) = list(csv.DictReader(source))
    assert merged["geometry_origin"] == "drawn"


def test_controller_overlays_and_annotates_detected_zone(
    qtbot, qapp, annotation_database: Path, tmp_path: Path, monkeypatch
) -> None:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QDialog, QWidget

    from open_fish_reader.ui.controllers import annotation_controller as module
    from open_fish_reader.ui.controllers.annotation_controller import AnnotationController
    from open_fish_reader.ui.widgets.video_widget import VideoWidget

    previous_organization = qapp.organizationName()
    qapp.setOrganizationName("OFR-test-motion-trace")
    QSettings().clear()
    try:
        video = tmp_path / "v_part001.mp4"
        trace_path_for(video).write_text(json.dumps(counter_trace()), encoding="utf-8")
        parent = QWidget()
        qtbot.addWidget(parent)
        video_widget = VideoWidget(parent)
        controller = AnnotationController(parent, video_widget, lambda: None, lambda _m: None)
        shown: list[list[str]] = []
        controller.exec_menu = lambda menu, _position: shown.append(
            [action.text() for action in menu.actions()]
        )
        controller.set_station(annotation_database, 1)
        part = IndexedVideoPart(
            id=1,
            event_id=1,
            source_event_id="event_1",
            part_number=1,
            video_path=video,
            video_start_time=START,
            video_end_time=START,
            frame_count=4,
            recording_fps=20.0,
            frame_width=640,
            frame_height=540,
        )
        image = QImage(640, 540, QImage.Format.Format_RGB888)
        controller.set_current_part(part)
        assert controller.trace is not None

        controller.set_current_frame(DecodedFrame(image, 2, None, 100, START))
        assert len(video_widget.detection_boxes) == 3
        controller.set_current_frame(DecodedFrame(image, 3, None, 150, START))
        assert video_widget.detection_boxes == []

        controller.set_current_frame(DecodedFrame(image, 2, None, 100, START))
        video_widget.context_menu_requested.emit(QPoint(0, 0), None, QPointF(160, 65))
        assert "Annoter la zone détectée (30 × 20 px)…" in shown[-1]
        assert "Afficher les zones de détection du Counter" in shown[-1]

        class AcceptingDialog:
            def __init__(self, *args, **kwargs) -> None:
                pass

            def exec(self):
                return QDialog.DialogCode.Accepted

            def value(self):
                return AnnotationObjectValue(None, 1, -1, "certain", None)

        monkeypatch.setattr(module, "AnnotationObjectDialog", AcceptingDialog)
        controller._annotate_blob(controller.trace.blob_at(2, 160, 65))
        (item,) = AnnotationService().list_objects_for_event(annotation_database, 1)
        box = item.boxes[0]
        assert (box.x, box.y, box.width, box.height) == (150, 60, 30, 20)
        assert (box.frame_number, box.geometry_origin) == (2, "counter_detector")

        controller.set_detections_visible(False)
        assert video_widget.detection_boxes == []
        video_widget.context_menu_requested.emit(QPoint(0, 0), None, QPointF(160, 65))
        assert not any(text.startswith("Annoter la zone") for text in shown[-1])
        assert "Afficher les zones de détection du Counter" in shown[-1]
        assert QSettings().value(module.SETTINGS_SHOW_DETECTIONS, type=bool) is False

        # Partie sans trace : l'entrée du menu l'indique.
        controller.set_current_part(replace(part, video_path=tmp_path / "autre.mp4"))
        controller.set_current_frame(DecodedFrame(image, 2, None, 100, START))
        video_widget.context_menu_requested.emit(QPoint(0, 0), None, QPointF(160, 65))
        assert "Zones de détection : aucune trace pour cette vidéo" in shown[-1]
        assert not any(text.startswith("Annoter la zone") for text in shown[-1])
    finally:
        QSettings().clear()
        qapp.setOrganizationName(previous_organization)
