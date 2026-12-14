from __future__ import annotations

import numpy as np
import pytest

from open_fish_reader.video.image_adjustment import (
    ImageAdjustments,
    LocalAdjustment,
    ToneSettings,
    adjust_array,
    adjust_image,
)


def gray(value: int, width: int = 100, height: int = 60) -> np.ndarray:
    return np.full((height, width, 3), value, dtype=np.uint8)


def to_qimage(array: np.ndarray):
    from PySide6.QtGui import QImage

    height, width = array.shape[:2]
    data = np.ascontiguousarray(array)
    return QImage(data.data, width, height, width * 3, QImage.Format.Format_RGB888).copy()


def test_tone_lookup_tables() -> None:
    assert np.array_equal(ToneSettings().lut(), np.arange(256))
    assert ToneSettings().is_neutral
    brighter = ToneSettings(gamma=2.0).lut()
    assert brighter[0] == 0 and brighter[255] == 255
    assert brighter[64] > 64  # les tons sombres sont éclaircis
    assert ToneSettings(brightness=50).lut()[100] > 100
    contrast = ToneSettings(contrast=50).lut()
    assert contrast[64] < 64 and contrast[192] > 192
    with pytest.raises(ValueError):
        ToneSettings(gamma=0.1)
    with pytest.raises(ValueError):
        ToneSettings(brightness=150)


def test_local_zone_only_changes_its_area_with_feather() -> None:
    local = LocalAdjustment(0, 30, 100, 30, 100, 60, ToneSettings(brightness=60), feather=10)
    result = adjust_array(gray(80), ImageAdjustments(local=local))
    assert (result[:30] == 80).all()  # au-dessus de la zone : inchangé
    assert result[45, 50, 0] > 120  # cœur de la zone : plein effet
    edge, inside = result[30, 50, 0], result[40, 50, 0]
    assert 80 <= edge < inside  # fondu depuis le bord

    disabled = ImageAdjustments(local=LocalAdjustment(0, 30, 100, 30, 100, 60, enabled=False))
    assert not disabled.is_active
    assert np.array_equal(adjust_array(gray(80), disabled), gray(80))


def test_local_zone_scales_to_image_size() -> None:
    # Zone tracée sur une image deux fois plus grande.
    local = LocalAdjustment(0, 60, 200, 60, 200, 120, ToneSettings(brightness=60), feather=0)
    assert local.scaled_to(100, 60) == (0, 30, 100, 30)
    result = adjust_array(gray(80), ImageAdjustments(local=local))
    assert (result[:30] == 80).all() and (result[30:] > 80).all()


def test_json_round_trip_and_invalid_text() -> None:
    adjustments = ImageAdjustments(
        enabled=False,
        tone=ToneSettings(10, -5, 1.4),
        local=LocalAdjustment(1, 2, 30, 40, 640, 540, ToneSettings(gamma=2.0), 15),
    )
    assert ImageAdjustments.from_json(adjustments.to_json()) == adjustments
    assert ImageAdjustments.from_json(None) == ImageAdjustments()
    assert ImageAdjustments.from_json("{pas du json") == ImageAdjustments()
    assert ImageAdjustments.from_json('{"tone": {"gamma": 99}}') == ImageAdjustments()


def test_adjust_image_and_video_widget_keep_original(qapp) -> None:
    from open_fish_reader.ui.widgets.video_widget import VideoWidget

    image = to_qimage(gray(80))
    assert adjust_image(image, ImageAdjustments()) is image
    adjusted = adjust_image(image, ImageAdjustments(tone=ToneSettings(brightness=60)))
    assert adjusted.pixelColor(5, 5).red() > 80
    assert image.pixelColor(5, 5).red() == 80

    widget = VideoWidget()
    widget.set_image(image)
    assert widget.displayed_image() is image
    widget.set_image_adjustments(ImageAdjustments(tone=ToneSettings(brightness=60)))
    assert widget.displayed_image().pixelColor(5, 5).red() > 80
    assert widget._image is image
    widget.deleteLater()


def test_adjustment_dialog(qapp) -> None:
    from open_fish_reader.ui.dialogs.image_adjustment_dialog import ImageAdjustmentDialog

    emitted: list[ImageAdjustments] = []
    dialog = ImageAdjustmentDialog(ImageAdjustments(), to_qimage(gray(80, 90, 60)))
    dialog.adjustments_changed.connect(emitted.append)
    assert not dialog.local_box.isChecked()
    dialog.global_fields.gamma.slider.setValue(150)
    assert emitted[-1].tone.gamma == 1.5

    dialog._bottom_third()
    local = emitted[-1].local
    assert local is not None and local.enabled
    assert (local.x, local.y, local.width, local.height) == (0, 40, 90, 20)
    assert local.tone.gamma == 1.6  # réglage par défaut de la zone : éclaircir
    dialog.local_fields.brightness.set_value(30)
    assert emitted[-1].local.tone.brightness == 30
    dialog.local_box.setChecked(False)
    assert not emitted[-1].local.enabled
    assert dialog.preview._zone_overlays == []

    dialog._reset()
    assert emitted[-1] == ImageAdjustments(local=None)
    dialog.deleteLater()


def test_main_window_stores_adjustments_per_station(qapp, annotation_database) -> None:
    from types import SimpleNamespace

    from PySide6.QtCore import QSettings

    from open_fish_reader.database.connection import open_database
    from open_fish_reader.ui.main_window import MainWindow

    previous = qapp.organizationName()
    qapp.setOrganizationName("OFR-test-image-adjustment")
    QSettings().clear()
    window = MainWindow()
    try:
        window._opened_station = SimpleNamespace(
            station_id=1,
            database_path=annotation_database,
            connection=open_database(annotation_database),
        )
        window._load_image_adjustments()
        assert window._image_adjustments == ImageAdjustments()
        window._open_image_adjustments()
        dialog = window._image_adjustment_dialog
        assert dialog is not None and dialog.isVisible()
        dialog.global_fields.brightness.set_value(20)
        video_widget = window.reader_widget.video_widget
        assert video_widget.image_adjustments.tone.brightness == 20

        window._image_adjustments = ImageAdjustments()
        window._load_image_adjustments()  # relecture des préférences de la station
        assert window._image_adjustments.tone.brightness == 20
        assert window._image_adjustment_dialog is None
        window._opened_station.connection.close()
        window._opened_station = None
    finally:
        window._review_clock_timer.stop()
        window._review_save_timer.stop()
        window.deleteLater()
        QSettings().clear()
        qapp.setOrganizationName(previous)


def test_no_feather_on_edges_touching_the_image_border() -> None:
    # Tiers bas : bords gauche, droit et bas confondus avec ceux de l'image.
    local = LocalAdjustment(0, 30, 100, 30, 100, 60, ToneSettings(brightness=60), feather=10)
    result = adjust_array(gray(80), ImageAdjustments(local=local))
    full = result[45, 50, 0]
    assert result[45, 0, 0] == full and result[45, 99, 0] == full and result[59, 50, 0] == full
    assert result[30, 50, 0] < full  # le bord haut, intérieur à l'image, reste fondu
