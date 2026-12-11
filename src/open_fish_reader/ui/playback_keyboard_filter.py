from __future__ import annotations

from collections.abc import Callable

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
        toggle_callback: Callable[[], None],
        measurement_active_callback: Callable[[], bool],
        playback_available_callback: Callable[[], bool],
        taxon_shortcut_callback: Callable[[str], bool],
    ) -> None:
        super().__init__(main_window)

        self._main_window = main_window
        self._toggle_callback = toggle_callback
        self._measurement_active_callback = measurement_active_callback
        self._playback_available_callback = playback_available_callback
        self._taxon_shortcut_callback = taxon_shortcut_callback

    def eventFilter(
        self,
        watched: QObject,
        event: QEvent,
    ) -> bool:
        if event.type() != QEvent.Type.KeyPress:
            return False

        if event.modifiers() != Qt.KeyboardModifier.NoModifier:
            return False

        if QApplication.activeModalWidget() is not None:
            return False

        if QApplication.activeWindow() is not self._main_window:
            return False

        focused = QApplication.focusWidget()

        if focused is None:
            return False

        if not (focused is self._main_window or self._main_window.isAncestorOf(focused)):
            return False

        # Ne jamais intercepter les touches
        # utilisées pour modifier un champ.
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

        key = event.key()

        # Pendant une mesure, les raccourcis
        # de lecture et de taxon sont désactivés.
        if self._measurement_active_callback():
            return False

        # Lecture / pause.
        if key == Qt.Key.Key_Space:
            if event.isAutoRepeat():
                return True

            if self._playback_available_callback():
                self._toggle_callback()

            return True

        # Raccourcis taxonomiques.
        text = event.text().strip().upper()

        if not text or len(text) != 1:
            return False

        # Les directions restent gérées par
        # les QShortcut existants.
        if text in {"+", "-", "0"}:
            return False

        if event.isAutoRepeat():
            return False

        return bool(self._taxon_shortcut_callback(text))
