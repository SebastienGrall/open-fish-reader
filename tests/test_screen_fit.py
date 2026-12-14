from __future__ import annotations

from PySide6.QtCore import QRect

from open_fish_reader.ui.screen_fit import BORDER_MARGIN, TITLE_BAR_MARGIN, fit_rect


def test_large_window_is_shrunk_and_moved_into_small_screen() -> None:
    area = QRect(0, 0, 1366, 728)  # 1366×768 moins une barre des tâches de 40 px
    rect = fit_rect(640, 820, QRect(400, -50, 640, 820), area)
    assert rect.height() == 728 - TITLE_BAR_MARGIN
    assert rect.width() == 640
    assert rect.top() >= area.top() and rect.bottom() <= area.bottom()

    wide = fit_rect(1220, 680, QRect(300, 40, 1220, 680), QRect(0, 0, 1024, 728))
    assert wide.width() == 1024 - BORDER_MARGIN
    assert wide.left() >= 0 and wide.right() <= 1024


def test_window_that_fits_keeps_its_size() -> None:
    area = QRect(0, 0, 1920, 1040)
    rect = fit_rect(760, 620, QRect(100, 100, 760, 620), area)
    assert (rect.width(), rect.height()) == (760, 620)
    assert rect.topLeft() == QRect(100, 100, 1, 1).topLeft()


def test_filter_shrinks_dialog_on_first_show(qapp) -> None:
    from PySide6.QtWidgets import QDialog

    from open_fish_reader.ui.screen_fit import ScreenFitFilter

    screen_fit = ScreenFitFilter()
    qapp.installEventFilter(screen_fit)
    try:
        area = qapp.primaryScreen().availableGeometry()
        dialog = QDialog()
        dialog.resize(area.width() + 400, area.height() + 400)
        dialog.show()
        assert dialog.width() <= area.width() and dialog.height() <= area.height()
        dialog.close()
        dialog.deleteLater()
    finally:
        qapp.removeEventFilter(screen_fit)
