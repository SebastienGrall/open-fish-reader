from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from open_fish_reader.ui.models.video_part_list_item import (
    VideoPartListItem,
    VideoPartStatus,
    day_review_progress,
)


def item(part_id: int, duration_ms: int, status: VideoPartStatus) -> VideoPartListItem:
    return VideoPartListItem(
        video_part_id=part_id,
        event_id=part_id,
        source_event_id=f"e{part_id}",
        part_number=1,
        video_path=Path(f"v{part_id}.mp4"),
        video_start_time=datetime.fromisoformat("2026-11-08T00:00:00+01:00"),
        duration_ms=duration_ms,
        frame_count=20,
        status=status,
    )


def test_day_review_progress_uses_durations_and_skips_missing_files() -> None:
    items = [
        item(1, 60_000, VideoPartStatus.READ),
        item(2, 30_000, VideoPartStatus.OBSERVED),
        item(3, 90_000, VideoPartStatus.IN_PROGRESS),
        item(4, 20_000, VideoPartStatus.UNREAD),
        item(5, 500_000, VideoPartStatus.ERROR),
    ]
    progress = day_review_progress(items)
    assert (progress.reviewed_ms, progress.total_ms) == (90_000, 200_000)
    assert progress.percent == pytest.approx(45.0)
    assert (progress.reviewed_count, progress.total_count, progress.unavailable_count) == (2, 4, 1)
    assert day_review_progress([]).percent == 0.0


def test_panel_progress_bar_follows_statuses(qapp) -> None:
    from open_fish_reader.ui.widgets.video_part_panel import VideoPartPanel

    panel = VideoPartPanel()
    panel.model.set_items(
        [item(1, 30_000, VideoPartStatus.UNREAD), item(2, 90_000, VideoPartStatus.UNREAD)]
    )
    assert panel.day_progress.format() == "Journée dépouillée : 0 %"
    panel.mark_read(0)
    assert panel.day_progress.value() == 250
    assert panel.day_progress.format() == "Journée dépouillée : 25 %"
    assert "1 séquence(s) lue(s) sur 2" in panel.day_progress.toolTip()
    assert "0 min 30 s de vidéo lue sur 2 min 00 s" in panel.day_progress.toolTip()
    panel.set_observation_count(1, 1)
    assert panel.day_progress.format() == "Journée dépouillée : 100 %"
    panel.deleteLater()


def test_seek_slider_emits_only_for_user_moves(qapp) -> None:
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest

    from open_fish_reader.ui.widgets.seek_slider import SeekSlider, format_position

    assert format_position(0) == "0:00" and format_position(75.4) == "1:15"
    slider = SeekSlider()
    slider.resize(300, 24)
    requested: list[int] = []
    slider.seek_requested.connect(requested.append)
    slider.set_frame_count(1)
    assert not slider.isEnabled()
    slider.set_frame_count(101)
    assert slider.isEnabled() and slider.maximum() == 100
    slider.set_position(40)
    assert slider.value() == 40 and requested == []  # avancement de la lecture

    # Un clic sur la barre place le curseur à cet endroit.
    QTest.mouseClick(slider, Qt.MouseButton.LeftButton, pos=QPoint(290, 12))
    assert requested and requested[-1] > 85
    QTest.mouseClick(slider, Qt.MouseButton.LeftButton, pos=QPoint(5, 12))
    assert requested[-1] < 10
    slider.deleteLater()


class FakePlayback:
    def __init__(self, playing: bool) -> None:
        self.is_playing = playing
        self.calls: list[tuple[str, int | None]] = []

    def pause(self) -> None:
        self.is_playing = False
        self.calls.append(("pause", None))

    def play(self) -> None:
        self.is_playing = True
        self.calls.append(("play", None))

    def set_current_index(self, index: int) -> None:
        self.calls.append(("seek", index))


@pytest.fixture
def window(qapp, monkeypatch):
    from PySide6.QtCore import QSettings

    from open_fish_reader.ui.main_window import MainWindow

    previous = qapp.organizationName()
    qapp.setOrganizationName("OFR-test-progress-bars")
    QSettings().clear()
    window = MainWindow()
    window._video_parts = [object()]
    window._current_part_index = 0
    yield window
    window._review_clock_timer.stop()
    window._review_save_timer.stop()
    window.deleteLater()
    QSettings().clear()
    qapp.setOrganizationName(previous)


def test_seek_pauses_and_resumes_playback(window, monkeypatch) -> None:
    playback = FakePlayback(playing=True)
    monkeypatch.setattr(window, "_playback", playback)
    window._seek_to(12)  # simple clic : pause, déplacement, reprise
    assert playback.calls == [("pause", None), ("seek", 12), ("play", None)]

    playback.calls.clear()
    monkeypatch.setattr(window.reader_widget.seek_slider, "isSliderDown", lambda: True)
    window._seek_to(20)  # glisser : la lecture reprend au relâchement
    window._seek_to(25)
    assert playback.calls == [("pause", None), ("seek", 20), ("seek", 25)]
    window._seek_finished()
    assert playback.calls[-1] == ("play", None)


def test_seek_during_decoding_keeps_last_position(window, monkeypatch) -> None:
    playback = FakePlayback(playing=False)
    monkeypatch.setattr(window, "_playback", playback)
    monkeypatch.setattr(window, "_show_decoded_frame", lambda frame: None)
    window._persistent_mode = True
    window._persistent_waiting_for_frame = True
    window._persistent_requested_frame_index = 3
    window._seek_to(30)
    window._seek_to(45)
    assert window._pending_seek_index == 45
    assert playback.calls == []

    # L'image demandée arrive : on part aussitôt vers la dernière position voulue.
    window._persistent_frame_ready(3, object())  # affichage neutralisé dans le test
    assert playback.calls[-1] == ("seek", 45)
    assert window._pending_seek_index is None


def test_play_available_again_after_end_of_day(window, monkeypatch) -> None:
    from types import SimpleNamespace

    from PySide6.QtGui import QImage

    image = QImage(8, 8, QImage.Format.Format_Grayscale8)
    image.fill(0)
    window._video_parts = [SimpleNamespace(id=None, recording_fps=10.0)]
    monkeypatch.setattr(window, "_frame_count", lambda: 20)
    monkeypatch.setattr(window.video_part_panel, "next_visible_row", lambda index, step: None)
    window._current_part_index = -1  # rien à marquer comme lu dans ce test
    window._playback_sequence_finished()  # dernière séquence de la journée terminée
    window._current_part_index = 0
    assert not window.reader_widget.play_pause_button.isEnabled()

    # Retour en arrière (flèche ou curseur) : image servie depuis la mémoire.
    frame = SimpleNamespace(
        image=image, frame_number=12, absolute_timestamp=datetime(2025, 5, 1, 12, 0)
    )
    window._show_decoded_frame(frame)
    assert window.reader_widget.play_pause_button.isEnabled()
