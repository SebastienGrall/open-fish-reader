from __future__ import annotations

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage

from open_fish_reader.domain.annotation import NonFishClass
from open_fish_reader.domain.taxon import Taxon
from open_fish_reader.services.annotation_service import AnnotationObjectValue
from open_fish_reader.ui.dialogs.annotation_object_dialog import AnnotationObjectDialog
from open_fish_reader.ui.widgets.video_widget import AnnotationOverlay, VideoWidget


def _taxon() -> Taxon:
    return Taxon(
        id=7,
        taxon_uuid="uuid",
        source_tax_id=None,
        tax_code="TRF",
        stage_code=5,
        stage_label="Adulte",
        common_name="Truite fario",
        sandre_code=None,
        scientific_name="Salmo trutta",
        is_active=True,
        keyboard_shortcut="T",
        display_order=0,
    )


def _non_fish() -> list[NonFishClass]:
    return [NonFishClass(id=3, code="FEU", label="Feuilles", display_order=0, is_active=True)]


def test_dialog_keyboard_selects_taxon_and_direction(qtbot) -> None:
    dialog = AnnotationObjectDialog([_taxon()], _non_fish(), None)
    qtbot.addWidget(dialog)

    qtbot.keyClick(dialog.class_list, Qt.Key.Key_T, delay=-1)
    qtbot.keyClick(dialog.class_list, Qt.Key.Key_Minus)

    value = dialog.value()
    assert value.taxon_id == 7
    assert value.non_fish_class_id is None
    assert value.migration_direction == -1


def test_dialog_without_direction_preselection(qtbot) -> None:
    initial = AnnotationObjectValue(
        taxon_id=None,
        non_fish_class_id=3,
        migration_direction=1,
        confidence="probable",
        comment="feuille",
    )
    dialog = AnnotationObjectDialog(
        [_taxon()], _non_fish(), None, initial_value=initial, preselect_direction=False
    )
    qtbot.addWidget(dialog)

    assert dialog.direction_group.checkedButton() is None
    qtbot.keyClick(dialog.class_list, Qt.Key.Key_0)
    value = dialog.value()
    assert value.non_fish_class_id == 3
    assert value.migration_direction == 0
    assert value.confidence == "probable"


def test_video_widget_draws_box_in_image_coordinates(qtbot) -> None:
    widget = VideoWidget()
    qtbot.addWidget(widget)
    image = QImage(640, 540, QImage.Format.Format_RGB888)
    image.fill(QColor("#000000"))
    widget.set_image(image)
    widget.resize(640, 540)
    widget.show()
    qtbot.waitExposed(widget)

    assert widget.start_box_drawing()
    assert widget.interaction_active

    with qtbot.waitSignal(widget.box_drawn) as blocker:
        qtbot.mousePress(widget, Qt.MouseButton.LeftButton, pos=QPoint(100, 50))
        qtbot.mouseMove(widget, QPoint(300, 130))
        qtbot.mouseRelease(widget, Qt.MouseButton.LeftButton, pos=QPoint(300, 130))

    rect: QRectF = blocker.args[0]
    assert (rect.x(), rect.y(), rect.width(), rect.height()) == (100.0, 50.0, 200.0, 80.0)
    assert not widget.interaction_active


def test_video_widget_finds_smallest_overlay(qtbot) -> None:
    widget = VideoWidget()
    qtbot.addWidget(widget)
    image = QImage(640, 540, QImage.Format.Format_RGB888)
    widget.set_image(image)
    widget.resize(640, 540)
    widget.set_annotation_overlays(
        [
            AnnotationOverlay(1, QRectF(0, 0, 400, 400), QColor("green"), "TRF +"),
            AnnotationOverlay(2, QRectF(100, 100, 50, 50), QColor("orange"), "FEU −"),
        ]
    )

    assert widget.overlay_at(QPointF(120, 120)) == 2
    assert widget.overlay_at(QPointF(300, 300)) == 1
    assert widget.overlay_at(QPointF(600, 500)) is None
    widget.set_annotations_visible(False)
    assert widget.overlay_at(QPointF(120, 120)) is None


def test_context_menu_reflects_sequence_state(qtbot, annotation_database) -> None:
    from datetime import datetime
    from pathlib import Path

    from PySide6.QtWidgets import QWidget

    from open_fish_reader.domain.indexed_video_part import IndexedVideoPart
    from open_fish_reader.services.annotation_service import AnnotationService
    from open_fish_reader.ui.controllers.annotation_controller import AnnotationController
    from open_fish_reader.video.frame import DecodedFrame

    shown: list[list[str]] = []

    parent = QWidget()
    qtbot.addWidget(parent)
    video_widget = VideoWidget(parent)
    paused: list[bool] = []
    controller = AnnotationController(parent, video_widget, lambda: paused.append(True), print)
    controller.exec_menu = lambda menu, _position: shown.append(
        [action.text() for action in menu.actions()]
    )
    controller.set_station(annotation_database, 1)
    controller.set_taxa([])

    start = datetime.fromisoformat("2026-11-08T00:02:34.000+01:00")
    part = IndexedVideoPart(
        id=1,
        event_id=1,
        source_event_id="event_1",
        part_number=1,
        video_path=Path("v.mp4"),
        video_start_time=start,
        video_end_time=start,
        frame_count=20,
        recording_fps=20.0,
        frame_width=640,
        frame_height=540,
    )
    image = QImage(640, 540, QImage.Format.Format_RGB888)
    controller.set_current_part(part)
    controller.set_current_frame(DecodedFrame(image, 3, None, 150, start))

    video_widget.context_menu_requested.emit(QPoint(0, 0), None, None)
    AnnotationService().complete_event(annotation_database, 1)
    video_widget.context_menu_requested.emit(QPoint(0, 0), None, None)

    assert paused
    before, after = shown
    assert before[0] == "Séquence non annotée"
    assert "Terminer la séquence : sans poisson" in before
    assert "Entourer un objet…" in before
    assert after[0] == "Séquence terminée : sans poisson (0 objet(s))"
    assert "Reprendre l'annotation de la séquence" in after
