from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from open_fish_reader.database.connection import open_database
from open_fish_reader.services.review_time_tracker import ReviewTimeTracker, format_duration
from open_fish_reader.services.review_tracking_service import ReviewTrackingService

NOW = datetime.fromisoformat("2026-12-11T10:00:00.000+01:00")


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


def test_playing_time_always_counts(clock: FakeClock) -> None:
    tracker = ReviewTimeTracker(clock, idle_grace_seconds=60)
    tracker.start(playing=True)
    clock.advance(600)  # dix minutes de lecture sans toucher à rien
    elapsed = tracker.snapshot()
    assert elapsed.active_ms == 600_000
    assert elapsed.playing_ms == 600_000


def test_coffee_break_is_ignored(clock: FakeClock) -> None:
    tracker = ReviewTimeTracker(clock, idle_grace_seconds=60)
    tracker.start(playing=True)
    clock.advance(30)
    tracker.set_playing(False)  # pause, puis départ au café
    assert tracker.is_counting()
    clock.advance(20 * 60)
    assert not tracker.is_counting()
    elapsed = tracker.snapshot()
    assert elapsed.active_ms == 90_000  # 30 s de lecture + 60 s de grâce
    assert elapsed.playing_ms == 30_000


def test_paused_work_counts_while_user_is_active(clock: FakeClock) -> None:
    tracker = ReviewTimeTracker(clock, idle_grace_seconds=60)
    tracker.start(playing=True)
    tracker.set_playing(False)
    for _ in range(5):  # saisie d'un rectangle, clics toutes les 40 s
        clock.advance(40)
        tracker.register_activity()
    clock.advance(10)
    assert tracker.snapshot().active_ms == 210_000
    clock.advance(300)
    assert tracker.snapshot().active_ms == 260_000  # +50 s restant de la grâce


def test_nothing_counts_before_first_playback(clock: FakeClock) -> None:
    tracker = ReviewTimeTracker(clock)
    assert tracker.idle_grace_seconds == 30
    tracker.start(playing=False)  # journée ouverte, pas encore de lecture
    for _ in range(10):
        clock.advance(20)
        tracker.register_activity()
    assert not tracker.started and not tracker.is_counting()
    assert tracker.snapshot().active_ms == 0
    tracker.set_playing(True)
    clock.advance(10)
    tracker.set_playing(False)
    clock.advance(120)
    assert tracker.snapshot().active_ms == 40_000  # 10 s de lecture + 30 s de grâce


def test_stopped_tracker_does_not_count(clock: FakeClock) -> None:
    tracker = ReviewTimeTracker(clock)
    tracker.start(playing=True)
    clock.advance(5)
    assert tracker.stop().active_ms == 5_000
    clock.advance(100)
    tracker.register_activity()
    assert not tracker.is_counting()
    tracker.start()
    assert tracker.snapshot().active_ms == 0


def test_format_duration() -> None:
    assert format_duration(0) == "0:00:00"
    assert format_duration(307_400) == "0:05:07"
    assert format_duration(45_000_000) == "12:30:00"


def test_sessions_and_day_completion(annotation_database: Path) -> None:
    service = ReviewTrackingService()
    day_id = service.day_id_for_date(annotation_database, 1, "2026-11-08")
    assert day_id == 1
    assert service.day_id_for_date(annotation_database, 1, "2026-01-01") is None

    first = service.start_session(annotation_database, day_id, " SG ", NOW)
    service.save_session(annotation_database, first, 30_000, 20_000, NOW)
    service.finish_session(annotation_database, first, 60_000, 40_000, NOW)
    second = service.start_session(annotation_database, day_id, "AB", NOW)
    service.finish_session(annotation_database, second, 15_000, 0, NOW)
    empty = service.start_session(annotation_database, day_id, "ZZ", NOW)
    service.finish_session(annotation_database, empty, 0, 0, NOW)

    assert service.day_active_ms(annotation_database, day_id) == 75_000
    summary = service.list_day_summaries(annotation_database, 1)["2026-11-08"]
    assert summary.operators == ("AB", "SG")  # session vide supprimée
    assert not summary.completed

    assert service.unfinished_part_count(annotation_database, day_id) == 2
    review = service.set_day_completed(annotation_database, day_id, True, "SG", NOW)
    assert review is not None and review.operator == "SG"
    summary = service.list_day_summaries(annotation_database, 1)["2026-11-08"]
    assert summary.completed and summary.completed_by == "SG"
    assert summary.completed_at == NOW

    assert service.set_day_completed(annotation_database, day_id, False) is None
    assert service.get_day_review(annotation_database, day_id) is None


def test_operator_is_required(annotation_database: Path) -> None:
    service = ReviewTrackingService()
    with pytest.raises(ValueError, match="opérateur"):
        service.start_session(annotation_database, 1, "  ", NOW)
    with pytest.raises(ValueError, match="opérateur"):
        service.set_day_completed(annotation_database, 1, True, "", NOW)
    connection = open_database(annotation_database)
    assert connection.execute("SELECT COUNT(*) FROM day_reviews").fetchone()[0] == 0
    connection.close()


def test_day_selection_dialog_shows_and_hides_completed(qapp, annotation_database: Path) -> None:
    from open_fish_reader.ui.dialogs.day_selection_dialog import DaySelectionDialog

    service = ReviewTrackingService()
    session = service.start_session(annotation_database, 1, "SG", NOW)
    service.finish_session(annotation_database, session, 3_725_000, 0, NOW)
    service.set_day_completed(annotation_database, 1, True, "SG", NOW)
    folders = [Path("C:/station/2026-11-08"), Path("C:/station/2026-11-09")]

    dialog = DaySelectionDialog(
        folders,
        {"2026-11-08": (2, 2)},
        summaries=service.list_day_summaries(annotation_database, 1),
    )

    done = dialog.days_list.topLevelItem(1)
    assert done.text(0) == "08/11/2026"
    assert done.text(1).startswith("✔ Traitée (SG")
    assert done.text(2) == "SG"
    assert done.text(3) == "1:02:05"
    assert dialog.days_list.topLevelItem(0).text(1) == "À dépouiller"
    dialog.hide_completed_checkbox.setChecked(True)
    assert done.isHidden()
    assert dialog.days_list.currentItem().text(0) == "09/11/2026"


def test_main_window_tracks_session_and_day_completion(
    qapp, annotation_database: Path, monkeypatch
) -> None:
    from types import SimpleNamespace

    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QMessageBox

    from open_fish_reader.ui.main_window import MainWindow

    previous_organization = qapp.organizationName()
    qapp.setOrganizationName("OFR-test-review-tracking")
    QSettings().clear()
    QSettings().setValue("review/operator", "SG")
    window = MainWindow()
    try:
        clock = FakeClock()
        window._review_tracker = ReviewTimeTracker(clock)
        window._opened_station = SimpleNamespace(
            station_id=1,
            database_path=annotation_database,
            connection=open_database(annotation_database),
        )
        previous = ReviewTrackingService().start_session(annotation_database, 1, "AB", NOW)
        ReviewTrackingService().finish_session(annotation_database, previous, 600_000, 0, NOW)
        window._begin_review_session("2026-11-08")
        label = window._review_clock_label
        assert label.text() == "⏱ 0:10:00 (démarre à la lecture)"
        clock.advance(300)  # journée ouverte sans lecture : rien ne compte
        window._refresh_review_clock()
        assert window._review_session_id is None
        assert label.text() == "⏱ 0:10:00 (démarre à la lecture)"
        checkbox = window.reader_widget.day_completed_checkbox
        assert checkbox.isEnabled() and not checkbox.isChecked()
        assert window._operator_button.text() == "Opérateur : SG"

        window._playback_state_changed(True)
        assert window._review_session_id is not None
        clock.advance(42)
        window._refresh_review_clock()
        assert label.text() == "⏱ 0:10:42"
        window._playback_state_changed(False)
        assert label.text() == "⏱ 0:10:42 (arrêt dans 30 s)"
        clock.advance(12)
        window._refresh_review_clock()
        assert label.text() == "⏱ 0:10:54 (arrêt dans 18 s)"
        clock.advance(600)  # pause café
        window._refresh_review_clock()
        assert label.text() == "⏱ 0:11:12 (pause)"
        assert not label.isEnabled()

        monkeypatch.setattr(
            QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Yes
        )
        window._day_completed_clicked(True)
        assert checkbox.isChecked()
        assert checkbox.text() == "Journée traitée (SG)"

        window._close_opened_station()
        assert not checkbox.isEnabled()
        summary = ReviewTrackingService().list_day_summaries(annotation_database, 1)
        assert summary["2026-11-08"].active_ms == 672_000
        assert summary["2026-11-08"].completed_by == "SG"
    finally:
        window._review_clock_timer.stop()
        window._review_save_timer.stop()
        window.deleteLater()
        QSettings().clear()
        qapp.setOrganizationName(previous_organization)


def _row(day: str, operator: str, minutes: int, worked: str | None = None):
    from open_fish_reader.domain.review_tracking import ReviewSessionRow

    return ReviewSessionRow(
        day_date=datetime.fromisoformat(day).date(),
        started_at=datetime.fromisoformat(f"{worked or day}T09:00:00+01:00"),
        operator=operator,
        active_ms=minutes * 60_000,
    )


def test_period_statistics(tmp_path: Path) -> None:
    import csv
    from datetime import date

    from open_fish_reader.services.review_statistics import (
        MONTH,
        WEEK,
        WORK_DATE,
        aggregate_sessions,
        operators_of,
        period_for,
        write_statistics_csv,
    )

    rows = [
        _row("2026-11-08", "SG", 30, worked="2026-12-10"),  # dimanche
        _row("2026-11-09", "AB", 20, worked="2026-12-10"),  # lundi, semaine suivante
        _row("2026-11-09", "SG", 10, worked="2026-12-11"),
        _row("2026-10-31", "SG", 5, worked="2026-12-11"),
    ]
    week = period_for(date(2026, 11, 8), WEEK)
    assert (week.start, week.end) == (date(2026, 11, 2), date(2026, 11, 8))
    assert period_for(date(2026, 2, 10), MONTH).end == date(2026, 2, 28)

    by_week = aggregate_sessions(rows, WEEK)
    assert by_week[0].by_operator == {"AB": 20 * 60_000, "SG": 10 * 60_000}
    by_month = aggregate_sessions(rows, MONTH)
    assert [item.period.label for item in by_month] == ["Novembre 2026", "Octobre 2026"]
    assert by_month[0].total_ms == 60 * 60_000
    assert operators_of(by_month) == ["SG", "AB"]
    by_work_day = aggregate_sessions(rows, "day", WORK_DATE)
    assert [(item.period.label, item.total_ms // 60_000) for item in by_work_day] == [
        ("11/12/2026", 15),
        ("10/12/2026", 50),
    ]

    output = tmp_path / "temps.csv"
    assert write_statistics_csv(output, by_month, MONTH, WORK_DATE) == 3
    raw = output.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    with output.open(encoding="utf-8-sig", newline="") as stream:
        lines = list(csv.DictReader(stream, delimiter=";"))
    assert lines[0] == {
        "regroupement": "Mois",
        "date_de_reference": "Date du dépouillement",
        "periode": "Novembre 2026",
        "date_debut": "2026-11-01",
        "date_fin": "2026-11-30",
        "operateur": "AB",
        "temps_actif": "0:20:00",
        "heures": "0,33",
    }
    assert [line["operateur"] for line in lines] == ["AB", "SG", "SG"]


def test_statistics_dialog_table(qapp) -> None:
    from open_fish_reader.ui.dialogs.review_statistics_dialog import ReviewStatisticsDialog

    dialog = ReviewStatisticsDialog(
        "Station", [_row("2026-11-08", "SG", 30), _row("2026-11-09", "AB", 90)]
    )
    lines = dialog.table_text().splitlines()
    assert lines[0] == "Période\tTotal\tAB\tSG"
    assert lines[1] == "Novembre 2026\t2:00:00\t1:30:00\t0:30:00"
    assert lines[-1] == "Total\t2:00:00\t1:30:00\t0:30:00"
    dialog.granularity_combo.setCurrentIndex(dialog.granularity_combo.findData("day"))
    assert dialog.table.rowCount() == 3
