from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from open_fish_reader.database.connection import open_database
from open_fish_reader.database.repositories.video_part_repository import VideoPartRepository
from open_fish_reader.domain.indexed_video_part import IndexedVideoPart
from open_fish_reader.services.annotation_service import AnnotationService
from open_fish_reader.ui.models.video_part_filter import VideoPartFilterState
from open_fish_reader.ui.models.video_part_list_item import (
    AnnotationState,
    VideoPartListItem,
    VideoPartStatus,
    annotation_state_from,
)
from open_fish_reader.ui.widgets.video_part_panel import VideoPartPanel


def _part(tmp_path: Path, part_id: int, event_id: int, **changes) -> IndexedVideoPart:
    path = tmp_path / f"clip{part_id}.mp4"
    path.write_bytes(b"video")
    start = datetime(2026, 11, 8, 10, 0, tzinfo=UTC) + timedelta(minutes=part_id)
    part = IndexedVideoPart(
        id=part_id,
        event_id=event_id,
        source_event_id=f"event_{event_id}",
        part_number=1,
        video_path=path,
        video_start_time=start,
        video_end_time=start + timedelta(seconds=2),
        frame_count=40,
        recording_fps=20.0,
        frame_width=640,
        frame_height=540,
    )
    return replace(part, **changes)


def test_annotation_state_from_values() -> None:
    assert annotation_state_from(None, None) is AnnotationState.NONE
    assert annotation_state_from("in_progress", True) is AnnotationState.IN_PROGRESS
    assert annotation_state_from("completed", True) is AnnotationState.WITH_FISH
    assert annotation_state_from("completed", False) is AnnotationState.WITHOUT_FISH
    assert annotation_state_from("completed", None) is AnnotationState.UNCERTAIN


def test_filter_state_matches_both_criteria(tmp_path: Path) -> None:
    item = VideoPartListItem.from_indexed_part(
        _part(
            tmp_path,
            1,
            1,
            review_status="read",
            annotation_status="completed",
            annotation_contains_fish=False,
        )
    )
    assert VideoPartFilterState().matches(item)
    assert VideoPartFilterState(review="read", annotation="without_fish").matches(item)
    assert VideoPartFilterState(annotation="completed").matches(item)
    assert not VideoPartFilterState(annotation="to_annotate").matches(item)
    assert not VideoPartFilterState(review="unread").matches(item)
    assert VideoPartFilterState(review="read", annotation="all").active_count == 1


def test_unknown_filter_is_rejected() -> None:
    with pytest.raises(ValueError):
        VideoPartFilterState(annotation="fish_only")


def test_panel_navigation_skips_hidden_rows(qtbot, tmp_path: Path) -> None:
    panel = VideoPartPanel()
    qtbot.addWidget(panel)
    panel.set_parts(
        [
            _part(tmp_path, 1, 1, annotation_status="completed", annotation_contains_fish=False),
            _part(tmp_path, 2, 2),
            _part(tmp_path, 3, 3, annotation_status="completed", annotation_contains_fish=True),
            _part(tmp_path, 4, 4),
        ]
    )

    with qtbot.waitSignal(panel.filters_changed):
        panel.set_filter_state(VideoPartFilterState(annotation="not_annotated"))

    assert panel.visible_count() == 2
    assert panel.first_visible_row() == 1
    assert panel.next_visible_row(1, 1) == 3
    assert panel.next_visible_row(3, 1) is None
    assert panel.next_visible_row(3, -1) == 1
    # Depuis une ligne masquée, on va à la suivante visible.
    assert panel.next_visible_row(2, 1) == 3
    assert panel.filter_button.text() == "Filtres (1)"
    assert panel.summary_label.text() == "2 / 4 fichiers affichés"


def test_panel_hides_sequence_once_annotated(qtbot, tmp_path: Path) -> None:
    panel = VideoPartPanel()
    qtbot.addWidget(panel)
    panel.set_parts([_part(tmp_path, 1, 7), _part(tmp_path, 2, 7), _part(tmp_path, 3, 8)])
    panel.set_filter_state(VideoPartFilterState(annotation="to_annotate"))
    assert panel.visible_count() == 3

    # Les deux parties de l'événement 7 disparaissent ensemble.
    panel.set_event_annotation(7, "completed", False)

    assert panel.visible_count() == 1
    assert panel.first_visible_row() == 2
    assert panel.model.item_at(0).annotation_state is AnnotationState.WITHOUT_FISH


def test_panel_open_request_uses_day_row(qtbot, tmp_path: Path) -> None:
    panel = VideoPartPanel()
    qtbot.addWidget(panel)
    panel.set_parts([_part(tmp_path, 1, 1, review_status="read"), _part(tmp_path, 2, 2)])
    panel.set_filter_state(VideoPartFilterState(review="unread"))

    with qtbot.waitSignal(panel.open_requested) as blocker:
        panel.list_view.activated.emit(panel.proxy.index(0, 0))
    assert blocker.args == [1]
    assert panel.model.item_at(1).status is VideoPartStatus.UNREAD


def test_day_query_returns_event_annotation(annotation_database: Path) -> None:
    AnnotationService().complete_event(annotation_database, 2)
    connection = open_database(annotation_database)
    try:
        connection.execute("UPDATE days SET day_date = '2026-11-08'")
        parts = VideoPartRepository(connection).list_for_day("2026-11-08", Path("C:/station"))
    finally:
        connection.close()

    states = {
        part.event_id: (part.annotation_status, part.annotation_contains_fish) for part in parts
    }
    assert states == {1: (None, None), 2: ("completed", False)}
