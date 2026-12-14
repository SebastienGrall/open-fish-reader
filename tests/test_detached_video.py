from __future__ import annotations

import pytest


@pytest.fixture
def window(qapp):
    from PySide6.QtCore import QSettings

    from open_fish_reader.ui.main_window import MainWindow

    previous = qapp.organizationName()
    qapp.setOrganizationName("OFR-test-detached-video")
    QSettings().clear()
    window = MainWindow()
    window.show()
    yield window
    window._review_clock_timer.stop()
    window._review_save_timer.stop()
    window.close()
    window.deleteLater()
    QSettings().clear()
    qapp.setOrganizationName(previous)


def test_detach_and_reattach_video(window) -> None:
    from PySide6.QtCore import QSettings

    reader = window.reader_widget
    splitter = window.reader_splitter
    assert splitter.indexOf(reader) == 1 and not window.video_detached

    window._detach_action.setChecked(True)
    detached = window._detached_window
    assert window.video_detached and detached is not None
    assert detached.isVisible() and detached.isAncestorOf(reader)
    assert splitter.indexOf(window._video_placeholder) == 1
    assert splitter.indexOf(reader) == -1
    assert QSettings().value("display/video_detached") == "true"

    # Fermer la fenêtre vidéo ramène le lecteur.
    detached.close()
    assert not window.video_detached
    assert not detached.isVisible()
    assert splitter.indexOf(reader) == 1
    assert not window._detach_action.isChecked()
    assert QSettings().value("display/video_detached") == "false"
    assert QSettings().value("display/detached_video_geometry") is not None

    # Le bouton de l'emplacement ramène aussi le lecteur.
    window._detach_action.setChecked(True)
    window._video_placeholder.reattach_requested.emit()
    assert splitter.indexOf(reader) == 1 and not window.video_detached


def test_keys_work_from_detached_window(window, monkeypatch) -> None:
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent

    from open_fish_reader.ui import playback_keyboard_filter as module

    calls: list[str] = []
    monkeypatch.setattr(window, "_show_next_frame", lambda: calls.append("next"))
    window._detach_action.setChecked(True)
    detached = window._detached_window

    right = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Right, Qt.KeyboardModifier.NoModifier)
    detached.keyPressEvent(right)
    assert calls == ["next"]

    # Espace et touches d'espèces : le filtre accepte la fenêtre vidéo active.
    toggles: list[bool] = []
    video_widget = window.reader_widget.video_widget
    monkeypatch.setattr(module.QApplication, "activeWindow", staticmethod(lambda: detached))
    monkeypatch.setattr(module.QApplication, "focusWidget", staticmethod(lambda: video_widget))
    keyboard_filter = window._playback_keyboard_filter
    monkeypatch.setattr(keyboard_filter, "_toggle_callback", lambda: toggles.append(True))
    monkeypatch.setattr(keyboard_filter, "_playback_available_callback", lambda: True)
    space = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier, " ")
    assert keyboard_filter.eventFilter(video_widget, space)
    assert toggles == [True]

    window._reattach_video()
    toggles.clear()
    # Lecteur ramené : la fenêtre vidéo (masquée) n'est plus prise en compte.
    assert not keyboard_filter.eventFilter(video_widget, space)
    assert toggles == []
    assert window._detached_windows() == []


def test_detached_window_full_screen_toggle(window) -> None:
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent

    window._detach_action.setChecked(True)
    detached = window._detached_window
    f11 = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_F11, Qt.KeyboardModifier.NoModifier)
    detached.keyPressEvent(f11)
    assert detached.isFullScreen()
    escape = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
    detached.keyPressEvent(escape)
    assert not detached.isFullScreen()
