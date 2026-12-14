from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from open_fish_reader.analysis.trace_replay import (
    FishKnowledge,
    ImageRect,
    ReplayOutcome,
    ReplaySettings,
    replay_sequence,
    replay_trace,
    summarize,
)
from open_fish_reader.database.connection import open_database
from open_fish_reader.services.trace_replay_service import TraceReplayService
from open_fish_reader.video.motion_trace import DetectionBlob, parse_motion_trace

FIELDS = ["x", "y", "width", "height", "area", "cx", "cy"]


def blob(x, y, width, height, area=None, cx=None, cy=None) -> DetectionBlob:
    return DetectionBlob(x, y, width, height, area, cx, cy)


def trace_data(frames: dict[int, list[list[float]]], frame_count: int = 10) -> dict:
    return {
        "schema_version": 1,
        "record_type": "motion_trace",
        "video_file": "v.mp4",
        "frame_width": 640,
        "frame_height": 540,
        "frame_count": frame_count,
        "trigger_frame_index": 0,
        "blob_fields": FIELDS,
        "frames": [
            {"frame_index": index, "event_frame_index": index, "blobs": frames.get(index, [])}
            for index in range(frame_count)
        ],
    }


def make_trace(frames: dict[int, list[list[float]]], frame_count: int = 10):
    return parse_motion_trace(trace_data(frames, frame_count), Path("v.motion.json"))


FISH = [100, 100, 80, 30, 1800, 140, 115]  # 80 × 30, remplissage 75 %
BUBBLE = [300, 200, 6, 6, 28, 303, 203]  # petite bulle ronde
PLUME = [400, 50, 10, 120, 90, 405, 110]  # panache vertical, peu compact


def test_rejection_reasons() -> None:
    settings = ReplaySettings(
        min_area=100,
        min_width=20,
        min_fill_ratio=0.5,
        max_elongation=5,
        exclusion_zones=(ImageRect(0, 0, 50, 50),),
        region_of_interest=ImageRect(0, 0, 600, 500),
    )
    assert settings.rejection_reason(blob(100, 100, 80, 30, 1800, 140, 115)) is None
    assert settings.rejection_reason(blob(300, 200, 6, 6, 28)) == "surface"
    assert settings.rejection_reason(blob(0, 0, 10, 40, 400)) == "dimensions"
    assert settings.rejection_reason(blob(400, 50, 40, 40, 300)) == "compacité"
    assert settings.rejection_reason(blob(100, 300, 200, 20, 3500)) == "forme"
    assert settings.rejection_reason(blob(10, 10, 30, 30, 800, 25, 25)) == "zone exclue"
    assert settings.rejection_reason(blob(590, 480, 40, 40, 1500)) == "hors zone utile"
    # Sans surface dans la trace : le rectangle sert de surface, la compacité est ignorée.
    assert settings.rejection_reason(blob(100, 100, 80, 30)) is None


def test_invalid_settings() -> None:
    with pytest.raises(ValueError):
        ReplaySettings(min_consecutive_frames=0)
    with pytest.raises(ValueError):
        ReplaySettings(min_fill_ratio=1.5)
    with pytest.raises(ValueError):
        ReplaySettings(min_area=100, max_area=50)


def test_longest_run_needs_consecutive_frames() -> None:
    trace = make_trace(
        {
            1: [FISH],
            2: [FISH, BUBBLE],
            3: [BUBBLE],  # la bulle seule ne suffit pas : la série s'interrompt
            4: [FISH],
            5: [FISH],
            6: [FISH],
        }
    )
    result = replay_trace(trace, ReplaySettings(min_area=100))
    assert result.longest_run == 3
    assert result.frames_with_kept_blob == 5
    assert (result.kept_blobs, result.original_blobs) == (5, 7)
    assert result.rejections == {"surface": 2}


def test_sequence_outcomes_and_summary() -> None:
    settings = ReplaySettings(min_area=100, min_consecutive_frames=2)
    fish = make_trace({1: [FISH], 2: [FISH]})
    bubbles = make_trace({index: [BUBBLE, PLUME] for index in range(10)})

    def run(event_id, traces, knowledge):
        return replay_sequence(
            event_id=event_id,
            source_event_id=f"e{event_id}",
            day_date="2026-11-08",
            start_time="2026-11-08T00:02:34+01:00",
            traces=traces,
            knowledge=knowledge,
            settings=settings,
        )

    results = [
        run(1, [bubbles, fish], FishKnowledge.FISH),  # 2e partie conservée
        run(2, [bubbles], FishKnowledge.NO_FISH),
        run(3, [bubbles], FishKnowledge.FISH),  # perte
        run(4, [None, None], FishKnowledge.UNKNOWN),
        run(5, [bubbles], FishKnowledge.UNKNOWN),
    ]
    assert [item.outcome for item in results] == [
        ReplayOutcome.KEPT,
        ReplayOutcome.DISCARDED,
        ReplayOutcome.DISCARDED,
        ReplayOutcome.NO_TRACE,
        ReplayOutcome.DISCARDED,
    ]
    assert results[0].parts_with_trace == 2
    assert results[3].part_count == 2

    summary = summarize(results)
    assert (summary.total, summary.analysed, summary.no_trace) == (5, 4, 1)
    assert (summary.kept, summary.discarded) == (1, 3)
    assert (summary.fish_analysed, summary.fish_lost) == (2, 1)
    assert (summary.no_fish_analysed, summary.no_fish_discarded) == (1, 1)
    assert summary.unknown_discarded == 1
    assert summary.fish_lost_percent == 50


@pytest.fixture
def station(annotation_database: Path, tmp_path: Path) -> tuple[Path, Path]:
    """Base de test avec une vidéo et une trace par événement."""
    source = tmp_path / "station"
    videos = source / "2026-11-08" / "videos"
    videos.mkdir(parents=True)
    connection = open_database(annotation_database)
    with connection:
        connection.execute("UPDATE stations SET source_folder = ?", (str(source),))
        for part_id in (1, 2):
            relative = f"2026-11-08/videos/e{part_id}_part001.mp4"
            (source / relative).write_bytes(b"fake")
            connection.execute(
                "UPDATE video_parts SET video_relative_path = ?, video_file_name = ? WHERE id = ?",
                (relative, Path(relative).name, part_id),
            )
    connection.close()
    (videos / "e1_part001.motion.json").write_text(
        json.dumps(trace_data({1: [FISH], 2: [FISH], 3: [FISH]})), encoding="utf-8"
    )
    (videos / "e2_part001.motion.json").write_text(
        json.dumps(trace_data({index: [BUBBLE] for index in range(10)})), encoding="utf-8"
    )
    return annotation_database, source


def test_service_runs_days_and_measures_losses(station) -> None:
    database, source = station
    connection = open_database(database)
    with connection:
        # Événement 2 : un passage saisi (poisson connu).
        connection.execute("UPDATE video_parts SET observation_count = 1 WHERE id = 2")
        # Événement 1 : lu sans observation.
        connection.execute("UPDATE video_parts SET review_status = 'read' WHERE id = 1")
    connection.close()
    service = TraceReplayService()
    assert service.indexed_days(database) == ["2026-11-08"]

    progress: list[tuple[int, int, str]] = []
    run = service.run(
        database,
        source,
        ["2026-11-08"],
        ReplaySettings(min_area=100, min_consecutive_frames=2),
        lambda *args: progress.append(args),
    )
    assert run.outcome_by_event() == {1: "kept", 2: "discarded"}
    first, second = run.results
    assert first.knowledge is FishKnowledge.NO_FISH
    assert second.knowledge is FishKnowledge.FISH
    assert run.summary.fish_lost == 1
    assert progress[-1] == (2, 2, "Bilan")

    only_first = service.run(database, source, ["2026-11-08"], ReplaySettings(), event_ids={1})
    assert [item.event_id for item in only_first.results] == [1]


def test_service_reports_missing_and_unreadable_traces(station) -> None:
    database, source = station
    videos = source / "2026-11-08" / "videos"
    (videos / "e1_part001.motion.json").unlink()
    (videos / "e2_part001.motion.json").write_text("{", encoding="utf-8")
    run = TraceReplayService().run(database, source, ["2026-11-08"], ReplaySettings())
    assert run.outcome_by_event() == {1: "no_trace", 2: "no_trace"}
    assert run.unreadable_traces == 1


def test_list_filter_on_analysis_state() -> None:
    from dataclasses import replace
    from datetime import datetime

    from open_fish_reader.ui.models.video_part_filter import VideoPartFilterState
    from open_fish_reader.ui.models.video_part_list_item import AnalysisState, VideoPartListItem

    item = VideoPartListItem(
        video_part_id=1,
        event_id=1,
        source_event_id="e1",
        part_number=1,
        video_path=Path("v.mp4"),
        video_start_time=datetime.fromisoformat("2026-11-08T00:00:00+01:00"),
        duration_ms=1000,
        frame_count=20,
    )
    discarded = replace(item, analysis_state=AnalysisState.DISCARDED)
    state = VideoPartFilterState(analysis="discarded")
    assert state.active_count == 1
    assert state.matches(discarded) and not state.matches(item)
    assert VideoPartFilterState(analysis="kept").matches(
        replace(item, analysis_state=AnalysisState.KEPT)
    )
    with pytest.raises(ValueError):
        VideoPartFilterState(analysis="inconnu")


def test_size_equivalents_use_calibration() -> None:
    from datetime import datetime

    from open_fish_reader.domain.size_calibration import SizeCalibration
    from open_fish_reader.ui.dialogs.trace_replay_dialogs import (
        area_equivalent,
        length_equivalent,
    )

    calibration = SizeCalibration(
        1, "u", 1, datetime.now().astimezone(), None, 0.2, 0.3, 0.5, None, True
    )
    assert length_equivalent(40, calibration) == "≈ 8 / 12 / 20 mm (près / milieu / loin)"
    assert area_equivalent(400, calibration).startswith("≈ carré de 4 / 6 / 10 mm")
    assert length_equivalent(0, calibration) == "critère désactivé"
    assert "pas de relation" in length_equivalent(40, None)


def test_dialogs(qapp, station, tmp_path: Path) -> None:
    from PySide6.QtCore import QSettings

    from open_fish_reader.ui.dialogs.trace_replay_dialogs import (
        SCOPE_DAY,
        TraceReplayResultsDialog,
        TraceReplaySettingsDialog,
        write_results_csv,
    )

    previous = qapp.organizationName()
    qapp.setOrganizationName("OFR-test-trace-replay")
    QSettings().clear()
    try:
        dialog = TraceReplaySettingsDialog(
            day_dates=["2026-11-07", "2026-11-08", "2026-11-09"],
            current_day="2026-11-08",
            current_sequence=None,
            calibration=None,
            calibration_date="2026-11-08",
            fps=20.0,
        )
        assert not dialog.sequence_radio.isEnabled()
        assert dialog.scope() == SCOPE_DAY
        dialog.min_area.setValue(150)
        dialog.min_frames.setValue(4)
        assert dialog.min_frames_hint.text() == "≈ 0.20 s à 20 images/s"
        dialog.to_combo.setCurrentText("2026-11-07")
        dialog.from_combo.setCurrentText("2026-11-08")
        assert dialog.selected_days() == ["2026-11-07", "2026-11-08"]
        settings = dialog.replay_settings()
        assert (settings.min_area, settings.min_consecutive_frames) == (150, 4)
        assert settings.max_area is None

        database, source = station
        connection = open_database(database)
        with connection:
            connection.execute("UPDATE video_parts SET observation_count = 1 WHERE id = 2")
        connection.close()
        run = TraceReplayService().run(
            database, source, ["2026-11-08"], ReplaySettings(min_area=100)
        )
        results = TraceReplayResultsDialog(run)
        assert results.filter_combo.currentData() == "lost"
        assert [item.event_id for item in results.visible_results()] == [2]
        assert results.table.rowCount() == 1
        requested: list[tuple[str, int]] = []
        results.sequence_requested.connect(lambda day, event: requested.append((day, event)))
        results._open_row(0, 0)
        assert requested == [("2026-11-08", 2)]

        output = tmp_path / "bilan.csv"
        assert write_results_csv(output, run) == 2
        with output.open(encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.DictReader(stream, delimiter=";"))
        assert rows[1]["resultat"] == "Écartée"
        assert rows[1]["depouillement"] == "Poisson"
        assert rows[1]["criteres"] == "surface ≥ 100 px, 1 image(s) consécutive(s)"
    finally:
        QSettings().clear()
        qapp.setOrganizationName(previous)


def test_main_window_applies_analysis_to_list(qapp, station) -> None:
    from types import SimpleNamespace

    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QToolButton

    from open_fish_reader.services.playback_queue_service import PlaybackQueueService
    from open_fish_reader.ui.main_window import MainWindow

    previous = qapp.organizationName()
    qapp.setOrganizationName("OFR-test-trace-replay")
    QSettings().clear()
    window = MainWindow()
    try:
        database, source = station
        button = next(item for item in window.findChildren(QToolButton) if item.text() == "Analyse")
        assert [action.text() for action in button.menu().actions()] == [
            "Rejouer la détection…",
            "Revoir le dernier bilan…",
            "Effacer le résultat de l'analyse",
        ]
        window._opened_station = SimpleNamespace(
            station_id=1, database_path=database, connection=open_database(database)
        )
        window._current_day_folder = source / "2026-11-08"
        window._video_parts = PlaybackQueueService().load_day(database, source, "2026-11-08")
        window.video_part_panel.set_parts(window._video_parts)
        run = TraceReplayService().run(
            database, source, ["2026-11-08"], ReplaySettings(min_area=100)
        )

        window._trace_replay_completed(run)
        assert window._replay_summary_action.isEnabled()
        assert window._replay_dialog is not None
        window._filter_discarded_sequences()
        panel = window.video_part_panel
        assert panel.filter_state.analysis == "discarded"
        assert panel.visible_count() == 1
        assert panel.first_visible_row() == 1

        window._clear_trace_replay()
        assert panel.filter_state.analysis == "all"
        assert panel.visible_count() == 2
        assert not window._replay_clear_action.isEnabled()
        window._opened_station.connection.close()
        window._opened_station = None
    finally:
        window._review_clock_timer.stop()
        window._review_save_timer.stop()
        window.deleteLater()
        QSettings().clear()
        qapp.setOrganizationName(previous)


def test_service_applies_image_zones_valid_at_sequence_start(station) -> None:
    from datetime import datetime

    from open_fish_reader.domain.image_zone import EXCLUSION, REGION_OF_INTEREST, ImageZoneValue
    from open_fish_reader.services.image_zone_service import ImageZoneService

    database, source = station
    start = datetime.fromisoformat("2026-11-01T00:00:00+01:00")
    zones = ImageZoneService()
    # Exclusion autour de la bulle (centre 303, 203), saisie sur une image deux fois plus grande.
    zones.create(database, 1, ImageZoneValue(EXCLUSION, start, None, 580, 380, 60, 60, 1280, 1080))
    # Zone utile qui ne prendra effet qu'après la séquence.
    later = datetime.fromisoformat("2027-01-01T00:00:00+01:00")
    zones.create(
        database, 1, ImageZoneValue(REGION_OF_INTEREST, later, None, 0, 0, 10, 10, 640, 540)
    )
    service = TraceReplayService()
    all_zones = zones.list_for_station(database, 1)
    days = ["2026-11-08"]

    without = service.run(database, source, days, ReplaySettings(), zones=all_zones)
    assert without.outcome_by_event() == {1: "kept", 2: "kept"}

    excluded = service.run(
        database, source, days, ReplaySettings(), zones=all_zones, use_exclusions=True
    )
    assert excluded.outcome_by_event() == {1: "kept", 2: "discarded"}
    assert excluded.results[1].rejections == {"zone exclue": 10}
    assert excluded.use_exclusions and not excluded.use_region

    cropped = service.run(
        database, source, days, ReplaySettings(), zones=all_zones, use_region=True
    )
    assert cropped.outcome_by_event() == {1: "kept", 2: "kept"}  # zone utile pas encore en vigueur
