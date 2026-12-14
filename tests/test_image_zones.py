from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from open_fish_reader.database.connection import open_database
from open_fish_reader.database.repositories.image_zone_repository import ImageZoneRepository
from open_fish_reader.domain.image_zone import (
    EXCLUSION,
    REGION_OF_INTEREST,
    ImageZoneValue,
    zones_at,
)
from open_fish_reader.services.image_zone_service import ImageZoneService

TZ = timezone(timedelta(hours=1))
NOW = datetime(2026, 12, 14, 9, 0, tzinfo=TZ)


def moment(day: int, hour: int = 0) -> datetime:
    return datetime(2026, 11, day, hour, tzinfo=TZ)


def zone_value(
    kind: str = REGION_OF_INTEREST,
    start: int = 1,
    end: int | None = None,
    rect: tuple[float, float, float, float] = (10, 20, 300, 200),
    frame: tuple[int, int] = (640, 540),
) -> ImageZoneValue:
    return ImageZoneValue(
        kind=kind,
        valid_from=moment(start),
        valid_to=moment(end) if end is not None else None,
        x=rect[0],
        y=rect[1],
        width=rect[2],
        height=rect[3],
        frame_width=frame[0],
        frame_height=frame[1],
        comment="vitre",
    )


def test_repository_validates_and_refuses_overlapping_useful_zones(annotation_database) -> None:
    connection = open_database(annotation_database)
    try:
        repository = ImageZoneRepository(connection)
        first = repository.create(1, zone_value(start=1, end=10), NOW)
        with pytest.raises(ValueError, match="zone utile"):
            repository.create(1, zone_value(start=5), NOW)
        second = repository.create(1, zone_value(start=10), NOW)
        # Les zones d'exclusion peuvent se superposer.
        repository.create(1, zone_value(EXCLUSION, start=1), NOW)
        repository.create(1, zone_value(EXCLUSION, start=3, end=4), NOW)

        with pytest.raises(ValueError, match="dépasse"):
            repository.create(1, zone_value(EXCLUSION, rect=(600, 0, 100, 10)), NOW)
        with pytest.raises(ValueError, match="vide"):
            repository.create(1, zone_value(EXCLUSION, rect=(0, 0, 0, 10)), NOW)
        with pytest.raises(ValueError, match="postérieure"):
            repository.create(1, zone_value(EXCLUSION, start=5, end=5), NOW)
        with pytest.raises(ValueError, match="type"):
            repository.update(first, zone_value(EXCLUSION, start=1, end=10), NOW)
        with pytest.raises(ValueError, match="zone utile"):
            repository.update(first, zone_value(start=1, end=11), NOW)

        zones = repository.list_for_station(1)
        assert len(zones) == 4
        regions = repository.list_for_station(1, REGION_OF_INTEREST)
        assert [zone.id for zone in regions] == [second, first]  # plus récente d'abord
        assert zones[0].comment == "vitre"
        assert regions[1].valid_from == moment(1)

        repository.delete(second)
        assert len(repository.list_for_station(1, REGION_OF_INTEREST)) == 1
    finally:
        connection.close()


def test_zones_at_and_scaling(annotation_database) -> None:
    service = ImageZoneService()
    service.create(annotation_database, 1, zone_value(start=1, end=10, frame=(1280, 1080)))
    service.create(annotation_database, 1, zone_value(EXCLUSION, start=3, end=4))
    service.create(annotation_database, 1, zone_value(EXCLUSION, start=1))
    zones = service.list_for_station(annotation_database, 1)

    region, exclusions = zones_at(zones, moment(3, 12))
    assert region is not None
    assert region.scaled_to(640, 540) == (5, 10, 150, 100)
    assert len(exclusions) == 2

    region, exclusions = zones_at(zones, moment(10))
    assert region is None  # fin exclusive
    assert len(exclusions) == 1
    assert zones_at(zones, datetime(2026, 10, 31, tzinfo=TZ)) == (None, [])


def test_video_widget_view_region_maps_coordinates(qapp) -> None:
    from PySide6.QtCore import QPointF, QRectF
    from PySide6.QtGui import QImage

    from open_fish_reader.ui.widgets.video_widget import VideoWidget

    widget = VideoWidget()
    widget.resize(400, 200)
    image = QImage(200, 100, QImage.Format.Format_RGB32)
    image.fill(0)
    widget.set_image(image)
    widget.set_view_region(QRectF(50, 0, 100, 100))
    # Région carrée affichée sur 200 × 200 px, centrée horizontalement.
    assert widget._image_target_rect() == QRectF(100, 0, 200, 200)
    assert widget._widget_to_image(QPointF(200, 100)) == QPointF(100, 50)
    assert widget._widget_to_image(QPointF(100, 0)) == QPointF(50, 0)
    assert widget._widget_to_image(QPointF(50, 100)) is None
    widget.set_view_region(None)
    assert widget.view_region is None
    assert widget._widget_to_image(QPointF(200, 100)) == QPointF(100, 50)
    widget.deleteLater()


def test_zone_dialogs(qapp, annotation_database) -> None:
    from PySide6.QtCore import QDate, QRectF

    from open_fish_reader.ui.dialogs.image_zone_dialogs import (
        ImageZoneEditorDialog,
        ImageZonesDialog,
    )

    saved: list[ImageZoneValue] = []
    editor = ImageZoneEditorDialog(
        kind=EXCLUSION,
        image=None,
        frame_size=(640, 540),
        initial=None,
        default_day=date(2026, 11, 8),
        save=saved.append,
    )
    assert not editor.open_ended.isChecked()
    editor._box_drawn(QRectF(12.4, 20, 100.6, 50))
    editor.to_edit.setDate(QDate(2026, 11, 9))
    value = editor.value()
    assert (value.x, value.y, value.width, value.height) == (12, 20, 101, 50)
    assert value.valid_from.date() == date(2026, 11, 8)
    assert value.valid_to is not None and value.valid_to.date() == date(2026, 11, 10)
    editor._accept()
    assert saved == [value]

    service = ImageZoneService()
    service.create(annotation_database, 1, zone_value(start=1, end=10))
    service.create(annotation_database, 1, zone_value(start=10))
    dialog = ImageZonesDialog(
        kind=REGION_OF_INTEREST,
        database_path=annotation_database,
        station_id=1,
        image=None,
        frame_size=(640, 540),
        reference_moment=moment(12),
    )
    assert dialog.table.rowCount() == 2
    assert dialog.table.item(0, 1).text() == "sans fin"
    assert dialog.table.item(1, 1).text() == "09/11/2026"  # fin affichée inclusive
    assert not dialog.edit_button.isEnabled()
    dialog.table.selectRow(1)
    assert dialog.edit_button.isEnabled()
    assert len(dialog.preview._zone_overlays) == 2  # zone en vigueur + zone sélectionnée
    assert dialog.preview_label.text() == (
        "Séquence affichée (12/11/2026) : zone utile à partir du 10/11/2026 appliquée."
    )
    dialog._reference_moment = moment(5)
    dialog._update_preview()
    assert "zone utile du 01/11/2026 au 09/11/2026 appliquée" in dialog.preview_label.text()
    dialog._reference_moment = datetime(2026, 10, 1, tzinfo=TZ)
    dialog._update_preview()
    assert "aucune zone utile en vigueur" in dialog.preview_label.text()
    editor.deleteLater()
    dialog.deleteLater()


def test_main_window_crops_to_useful_zone(qapp, annotation_database: Path) -> None:
    from types import SimpleNamespace

    from PySide6.QtCore import QRectF, QSettings

    from open_fish_reader.services.playback_queue_service import PlaybackQueueService
    from open_fish_reader.ui.main_window import MainWindow

    previous = qapp.organizationName()
    qapp.setOrganizationName("OFR-test-image-zones")
    QSettings().clear()
    window = MainWindow()
    try:
        ImageZoneService().create(
            annotation_database,
            1,
            ImageZoneValue(REGION_OF_INTEREST, moment(1), None, 64, 54, 320, 270, 1280, 1080, None),
        )
        window._opened_station = SimpleNamespace(
            station_id=1,
            database_path=annotation_database,
            connection=open_database(annotation_database),
        )
        window._video_parts = PlaybackQueueService().load_day(
            annotation_database, Path("C:/station"), "2026-11-08"
        )
        window._current_part_index = 0
        window._reload_image_zones()
        video_widget = window.reader_widget.video_widget
        assert window._crop_action.isChecked()
        assert video_widget.view_region == QRectF(32, 27, 160, 135)

        window._crop_action.setChecked(False)
        assert video_widget.view_region is None
        assert QSettings().value("display/crop_to_region") == "false"
        window._opened_station.connection.close()
        window._opened_station = None
    finally:
        window._review_clock_timer.stop()
        window._review_save_timer.stop()
        window.deleteLater()
        QSettings().clear()
        qapp.setOrganizationName(previous)
