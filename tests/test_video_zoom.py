from __future__ import annotations

import pytest


@pytest.fixture
def widget(qapp):
    from PySide6.QtGui import QImage

    from open_fish_reader.ui.widgets.video_widget import VideoWidget

    widget = VideoWidget()
    widget.resize(400, 200)
    image = QImage(400, 200, QImage.Format.Format_RGB888)
    image.fill(0)
    widget.set_image(image)
    yield widget
    widget.deleteLater()


def wheel(widget, position, steps: int) -> None:
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtWidgets import QApplication

    event = QWheelEvent(
        QPointF(position),
        QPointF(widget.mapToGlobal(QPoint(*map(int, (position.x(), position.y()))))),
        QPoint(),
        QPoint(0, 120 * steps),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    QApplication.sendEvent(widget, event)


def test_zoom_keeps_point_under_cursor_and_maps_coordinates(widget) -> None:
    from PySide6.QtCore import QPointF, QRectF

    zooms: list[float] = []
    widget.zoom_changed.connect(zooms.append)
    widget.zoom_at(2.0, QPointF(100, 50))
    assert widget.zoom == 2.0 and zooms == [2.0]
    assert widget._source_rect() == QRectF(50, 25, 200, 100)
    # Le point sous le curseur reste le même ; les coordonnées restent celles de l'image.
    assert widget._widget_to_image(QPointF(100, 50)) == QPointF(100, 50)
    assert widget._widget_to_image(QPointF(0, 0)) == QPointF(50, 25)

    widget.zoom_at(100.0, QPointF(0, 0))  # borné
    assert widget.zoom == 8.0
    source = widget._source_rect()
    assert source.left() >= 0 and source.top() >= 0  # jamais hors de l'image

    widget.reset_zoom()
    assert widget.zoom == 1.0 and zooms[-1] == 1.0
    assert widget._source_rect() == QRectF(0, 0, 400, 200)


def test_wheel_only_when_enabled_and_pan_and_double_click(widget) -> None:
    from PySide6.QtCore import QPoint, QPointF, QRectF, Qt
    from PySide6.QtTest import QTest

    wheel(widget, QPointF(200, 100), 2)
    assert widget.zoom == pytest.approx(1.5625)
    wheel(widget, QPointF(200, 100), -2)
    assert widget.zoom == 1.0

    widget.set_zoom_enabled(False)  # lecture en cours
    wheel(widget, QPointF(200, 100), 3)
    assert widget.zoom == 1.0
    widget.set_zoom_enabled(True)

    widget.zoom_at(2.0, QPointF(200, 100))
    assert widget._source_rect() == QRectF(100, 50, 200, 100)
    QTest.mousePress(widget, Qt.MouseButton.LeftButton, pos=QPoint(200, 100))
    QTest.mouseMove(widget, QPoint(240, 120))
    QTest.mouseRelease(widget, Qt.MouseButton.LeftButton, pos=QPoint(240, 120))
    # Glisser de 40 px vers la droite déplace la vue de 20 px image vers la gauche.
    assert widget._source_rect() == QRectF(80, 40, 200, 100)

    QTest.mouseDClick(widget, Qt.MouseButton.LeftButton, pos=QPoint(200, 100))
    assert widget.zoom == 1.0

    widget.zoom_at(2.0, QPointF(200, 100))
    widget.set_zoom_enabled(False)
    assert widget.zoom == 1.0  # la lecture repart sur l'image entière


def test_zoom_within_useful_zone_and_box_drawing(widget) -> None:
    from PySide6.QtCore import QPoint, QPointF, QRectF, Qt
    from PySide6.QtTest import QTest

    widget.set_view_region(QRectF(100, 0, 200, 100))
    widget.zoom_at(2.0, QPointF(200, 100))
    assert widget._source_rect() == QRectF(150, 25, 100, 50)

    drawn: list[QRectF] = []
    widget.box_drawn.connect(drawn.append)
    assert widget.start_box_drawing()
    # Pendant un tracé, le clic gauche trace au lieu de déplacer la vue.
    QTest.mousePress(widget, Qt.MouseButton.LeftButton, pos=QPoint(100, 0))
    QTest.mouseMove(widget, QPoint(300, 200))
    QTest.mouseRelease(widget, Qt.MouseButton.LeftButton, pos=QPoint(300, 200))
    assert drawn == [QRectF(175, 25, 50, 50)]  # coordonnées de l'image entière

    widget.set_view_region(None)  # changement de cadrage : zoom remis à 1
    assert widget.zoom == 1.0


def test_max_scale_limits_enlargement_of_small_videos(qapp) -> None:
    from PySide6.QtCore import QPointF, QRectF
    from PySide6.QtGui import QImage

    from open_fish_reader.ui.widgets.video_widget import VideoWidget

    widget = VideoWidget()
    widget.resize(1000, 800)
    image = QImage(256, 256, QImage.Format.Format_Grayscale8)
    image.fill(0)
    widget.set_image(image)
    try:
        assert widget._image_target_rect() == QRectF(100, 0, 800, 800)  # ajustée

        widget.set_max_scale(2.0)  # 256 px affichés en 512 px, centrés
        assert widget._image_target_rect() == QRectF(244, 144, 512, 512)
        assert widget._widget_to_image(QPointF(500, 400)) == QPointF(128, 128)
        assert widget._widget_to_image(QPointF(200, 400)) is None  # fond noir

        # Le zoom agrandit le contenu sans changer la taille du cadre.
        widget.zoom_at(2.0, QPointF(500, 400))
        assert widget._image_target_rect() == QRectF(244, 144, 512, 512)
        assert widget._source_rect().width() == 128

        widget.set_max_scale(None)
        assert widget._image_target_rect() == QRectF(100, 0, 800, 800)
    finally:
        widget.deleteLater()


def test_max_scale_is_remembered_per_station(qapp) -> None:
    from types import SimpleNamespace

    from PySide6.QtCore import QSettings

    from open_fish_reader.ui.main_window import MainWindow

    previous = qapp.organizationName()
    qapp.setOrganizationName("OFR-test-max-scale")
    QSettings().clear()
    window = MainWindow()
    try:
        video = window.reader_widget.video_widget
        window._opened_station = SimpleNamespace(database_path="C:/bases/sysipap.sqlite3")
        window._load_max_scale()
        assert video.max_scale is None
        window._max_scale_actions[2.0].trigger()
        assert video.max_scale == 2.0

        window._opened_station = SimpleNamespace(database_path="C:/bases/counter.sqlite3")
        window._load_max_scale()  # autre station : réglage par défaut
        assert video.max_scale is None
        assert window._max_scale_actions[None].isChecked()

        window._opened_station = SimpleNamespace(database_path="C:/bases/sysipap.sqlite3")
        window._load_max_scale()
        assert video.max_scale == 2.0
        assert window._max_scale_actions[2.0].isChecked()
    finally:
        window._review_clock_timer.stop()
        window._review_save_timer.stop()
        window.deleteLater()
        QSettings().clear()
        qapp.setOrganizationName(previous)
