from __future__ import annotations

from PySide6.QtCore import (
    QEvent,
    QObject,
    Qt,
)
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QLineEdit,
    QPlainTextEdit,
    QTextEdit,
    QWidget,
)


class PlaybackKeyboardFilter(QObject):
    def __init__(
        self,
        main_window: QWidget,
        toggle_callback,
        measurement_active_callback,
        playback_available_callback,
    ) -> None:
        super().__init__(main_window)

        self._main_window = main_window
        self._toggle_callback = toggle_callback
        self._measurement_active_callback = (
            measurement_active_callback
        )
        self._playback_available_callback = (
            playback_available_callback
        )

    def eventFilter(
        self,
        watched: QObject,
        event: QEvent,
    ) -> bool:
        if event.type() != QEvent.Type.KeyPress:
            return False

        if event.key() != Qt.Key.Key_Space:
            return False

        if (
            event.modifiers()
            != Qt.KeyboardModifier.NoModifier
        ):
            return False

        if event.isAutoRepeat():
            return True

        if QApplication.activeModalWidget() is not None:
            return False

        active_window = QApplication.activeWindow()

        if active_window is not self._main_window:
            return False

        focused = QApplication.focusWidget()

        if focused is None:
            return False

        if not (
            focused is self._main_window
            or self._main_window.isAncestorOf(focused)
        ):
            return False

        if isinstance(
            focused,
            (
                QLineEdit,
                QTextEdit,
                QPlainTextEdit,
                QAbstractSpinBox,
                QComboBox,
            ),
        ):
            return False

        if self._measurement_active_callback():
            return True

        if not self._playback_available_callback():
            return True

        self._toggle_callback()
        return True