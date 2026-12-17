from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QStyle,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .compact_video_header import (
    CompactVideoHeader,
)
from .seek_slider import SeekSlider, format_position
from .speed_control import SpeedControl
from .video_widget import VideoWidget


class ReaderWidget(QWidget):
    def __init__(
        self,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setMinimumWidth(0)

        self.setSizePolicy(
            QSizePolicy.Policy.Ignored,
            QSizePolicy.Policy.Expanding,
        )

        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self.header = CompactVideoHeader()

        # Alias conservés pour MainWindow et les tests.
        self.station_label = self.header.station_label
        self.day_label = self.header.day_label
        self.day_completed_checkbox = self.header.day_completed_checkbox
        self.file_label = self.header.file_label
        self.event_label = self.header.event_label
        self.part_label = self.header.part_label
        self.frame_label = self.header.frame_label
        self.timestamp_label = self.header.timestamp_label

        self.video_widget = VideoWidget()

        # Position dans la séquence : cliquer ou glisser pour s'y rendre.
        self.seek_slider = SeekSlider()
        self.seek_slider.setToolTip(
            "Position dans la séquence : cliquer ou glisser pour s'y rendre"
        )
        self.position_label = QLabel("-:-- / -:--")
        self.position_label.setStyleSheet("color: gray;")
        self._fps = 20.0

        self.previous_file_button = self._navigation_button(
            QStyle.StandardPixmap.SP_MediaSkipBackward,
            "Fichier précédent (↑)",
        )

        self.previous_frame_button = self._navigation_button(
            QStyle.StandardPixmap.SP_MediaSeekBackward,
            "Image précédente (←)",
        )

        self.play_pause_button = self._navigation_button(
            QStyle.StandardPixmap.SP_MediaPlay,
            "Lecture / pause (Espace)",
        )

        self.speed_control = SpeedControl()
        self.next_frame_button = self._navigation_button(
            QStyle.StandardPixmap.SP_MediaSeekForward,
            "Image suivante (→)",
        )

        self.next_file_button = self._navigation_button(
            QStyle.StandardPixmap.SP_MediaSkipForward,
            "Fichier suivant (↓)",
        )
        self.export_button = QPushButton("Exporter…")
        self.export_button.setEnabled(False)

        # Arrêts / maintenance du dispositif (menu construit par MainWindow).
        self.period_button = QToolButton()
        self.period_button.setText("Arrêt / maintenance")
        self.period_button.setToolTip(
            "Périodes de fonctionnement du dispositif (nettoyage de la vitre, panne…)"
        )
        self.period_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.period_button.setEnabled(False)

        # Bandeau des périodes d'arrêt qui couvrent l'image affichée.
        self.period_banner = QLabel()
        self.period_banner.setWordWrap(True)
        self.period_banner.setVisible(False)

        self.play_pause_button.setEnabled(False)

        self.previous_frame_button.setEnabled(False)
        self.next_frame_button.setEnabled(False)

        navigation_layout = QHBoxLayout()
        navigation_layout.setContentsMargins(
            0,
            0,
            0,
            0,
        )
        navigation_layout.setSpacing(4)

        navigation_layout.addWidget(self.previous_file_button)
        navigation_layout.addWidget(self.previous_frame_button)

        navigation_layout.addSpacing(4)

        navigation_layout.addWidget(self.play_pause_button)
        navigation_layout.addWidget(self.speed_control)

        navigation_layout.addSpacing(4)

        navigation_layout.addWidget(self.next_frame_button)
        navigation_layout.addWidget(self.next_file_button)

        self.export_button.setMinimumWidth(85)
        self.export_button.setMaximumWidth(105)

        controls_layout = QHBoxLayout()
        controls_layout.setContentsMargins(
            0,
            0,
            0,
            0,
        )
        controls_layout.setSpacing(6)

        controls_layout.addStretch(1)
        controls_layout.addLayout(navigation_layout)
        controls_layout.addStretch(1)
        controls_layout.addWidget(self.period_button)
        controls_layout.addWidget(self.export_button)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)
        layout.addWidget(self.header)
        layout.addWidget(self.period_banner)
        layout.addWidget(
            self.video_widget,
            stretch=1,
        )
        seek_layout = QHBoxLayout()
        seek_layout.setContentsMargins(0, 0, 0, 0)
        seek_layout.addWidget(self.seek_slider, stretch=1)
        seek_layout.addWidget(self.position_label)
        layout.addLayout(seek_layout)
        layout.addLayout(controls_layout)

        self.set_file_navigation_enabled(
            False,
            False,
        )

    def set_file_navigation_enabled(
        self,
        has_previous_file: bool,
        has_next_file: bool,
    ) -> None:
        self.previous_file_button.setEnabled(has_previous_file)
        self.next_file_button.setEnabled(has_next_file)

    def set_frame_navigation_enabled(
        self,
        has_previous_frame: bool,
        has_next_frame: bool,
    ) -> None:
        self.previous_frame_button.setEnabled(has_previous_frame)
        self.next_frame_button.setEnabled(has_next_frame)

    def set_navigation_enabled(
        self,
        has_previous_file: bool,
        has_next_file: bool,
    ) -> None:
        self.set_file_navigation_enabled(
            has_previous_file,
            has_next_file,
        )

    def set_period_banner(self, text: str | None, in_progress: bool = False) -> None:
        """Affiche (ou masque) le rappel des arrêts du dispositif pour l'image affichée."""
        if not text:
            self.period_banner.setVisible(False)
            return
        color = "#c0392b" if in_progress else "#b9770e"
        self.period_banner.setStyleSheet(
            f"background-color: {color}; color: white; padding: 4px; border-radius: 3px;"
        )
        self.period_banner.setText(text)
        self.period_banner.setVisible(True)

    def clear_video_information(self) -> None:
        self.file_label.setText("Fichier : -")
        self.event_label.setText("Événement : -")
        self.part_label.setText("Partie : -")
        self.frame_label.setText("Image : -")
        self.timestamp_label.setText("Horodatage : -")
        self.video_widget.clear()
        self.set_frame_navigation_enabled(False, False)
        self.seek_slider.set_frame_count(0)
        self.position_label.setText("-:-- / -:--")

    def set_position(self, frame_index: int, frame_count: int, fps: float) -> None:
        """Curseur et temps écoulé / durée de la séquence."""
        self._fps = fps if fps > 0 else 20.0
        self.seek_slider.set_frame_count(frame_count)
        self.seek_slider.set_position(frame_index)
        self.position_label.setText(
            f"{format_position(frame_index / self._fps)} / "
            f"{format_position(max(0, frame_count - 1) / self._fps)}"
        )

    def _navigation_button(
        self,
        standard_pixmap: QStyle.StandardPixmap,
        tooltip: str,
    ) -> QToolButton:
        button = QToolButton(self)

        button.setIcon(self.style().standardIcon(standard_pixmap))
        button.setToolTip(tooltip)
        button.setStatusTip(tooltip)
        button.setAccessibleName(tooltip)
        button.setAutoRaise(True)
        button.setFixedSize(34, 30)
        button.setIconSize(QSize(20, 20))

        return button

    def set_playing(
        self,
        playing: bool,
    ) -> None:
        if playing:
            standard_pixmap = QStyle.StandardPixmap.SP_MediaPause
            tooltip = "Pause (Espace)"
        else:
            standard_pixmap = QStyle.StandardPixmap.SP_MediaPlay
            tooltip = "Lecture (Espace)"

        self.play_pause_button.setIcon(self.style().standardIcon(standard_pixmap))
        self.play_pause_button.setToolTip(tooltip)
        self.play_pause_button.setStatusTip(tooltip)

    def refresh_navigation_icons(self) -> None:
        icons = (
            (
                self.previous_file_button,
                QStyle.StandardPixmap.SP_MediaSkipBackward,
            ),
            (
                self.previous_frame_button,
                QStyle.StandardPixmap.SP_MediaSeekBackward,
            ),
            (
                self.next_frame_button,
                QStyle.StandardPixmap.SP_MediaSeekForward,
            ),
            (
                self.next_file_button,
                QStyle.StandardPixmap.SP_MediaSkipForward,
            ),
        )

        for button, icon_type in icons:
            button.setIcon(self.style().standardIcon(icon_type))
