from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QByteArray, QSettings, Qt, Signal
from PySide6.QtGui import QCloseEvent, QKeyEvent
from PySide6.QtWidgets import QLabel, QPushButton, QVBoxLayout, QWidget

SETTINGS_GEOMETRY = "display/detached_video_geometry"

KeyHandler = Callable[[QKeyEvent, QWidget | None], bool]


class DetachedVideoWindow(QWidget):
    """Fenêtre séparée pour le lecteur (autre écran, portrait, plein écran).

    Les touches non traitées par le lecteur sont confiées à ``key_handler``
    (flèches, vitesse) pour que les raccourcis restent ceux de la fenêtre
    principale. Fermer la fenêtre demande de ramener le lecteur.
    """

    close_requested = Signal()

    def __init__(
        self,
        key_handler: KeyHandler,
        settings: QSettings,
        title: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self.setWindowTitle(title)
        self._key_handler = key_handler
        self._settings = settings
        self._content: QWidget | None = None
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self.resize(720, 960)

    @property
    def content(self) -> QWidget | None:
        return self._content

    def attach(self, widget: QWidget) -> None:
        self._content = widget
        self._layout.addWidget(widget)
        widget.show()

    def take_content(self) -> QWidget | None:
        widget = self._content
        if widget is not None:
            self._layout.removeWidget(widget)
        self._content = None
        return widget

    def show_restored(self) -> None:
        geometry = self._settings.value(SETTINGS_GEOMETRY)
        if isinstance(geometry, QByteArray | bytes) and geometry:
            self.restoreGeometry(QByteArray(geometry))
        self.show()
        self.raise_()
        self.activateWindow()

    def save_geometry(self) -> None:
        self._settings.setValue(SETTINGS_GEOMETRY, self.saveGeometry())

    def toggle_full_screen(self) -> None:
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_F11 and event.modifiers() == Qt.KeyboardModifier.NoModifier:
            self.toggle_full_screen()
            event.accept()
            return
        if event.key() == Qt.Key.Key_Escape and self.isFullScreen():
            self.showNormal()
            event.accept()
            return
        if self._key_handler(event, self.focusWidget()):
            event.accept()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event: QCloseEvent) -> None:
        # Le lecteur revient dans la fenêtre principale ; la fenêtre est seulement masquée.
        event.ignore()
        self.close_requested.emit()


class VideoPlaceholder(QWidget):
    """Occupe la place du lecteur quand il est dans sa propre fenêtre."""

    reattach_requested = Signal()
    show_window_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        label = QLabel("La vidéo est affichée dans une fenêtre séparée.")
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setWordWrap(True)
        show_button = QPushButton("Afficher la fenêtre vidéo")
        show_button.clicked.connect(self.show_window_requested)
        reattach_button = QPushButton("Ramener la vidéo ici")
        reattach_button.clicked.connect(self.reattach_requested)
        layout = QVBoxLayout(self)
        layout.addStretch()
        layout.addWidget(label)
        layout.addWidget(show_button, alignment=Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(reattach_button, alignment=Qt.AlignmentFlag.AlignCenter)
        layout.addStretch()
