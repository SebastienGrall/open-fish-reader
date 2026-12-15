from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QMouseEvent, QWheelEvent
from PySide6.QtWidgets import QSlider, QStyle, QStyleOptionSlider, QWidget


def format_position(seconds: float) -> str:
    seconds = max(0.0, seconds)
    minutes, rest = divmod(int(seconds), 60)
    return f"{minutes:d}:{rest:02d}"


class SeekSlider(QSlider):
    """Curseur de position dans la séquence (une valeur par image).

    ``seek_requested`` n'est émis que par l'utilisateur (clic, glisser) :
    l'avancement de la lecture passe par ``set_position`` sans l'émettre.
    Un clic sur la barre place directement le curseur à cet endroit.
    """

    seek_requested = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(Qt.Orientation.Horizontal, parent)
        # Pas de focus : les flèches restent la navigation image par image.
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setRange(0, 0)
        self.setEnabled(False)
        self.valueChanged.connect(self._value_changed)
        self._programmatic = False

    def set_frame_count(self, frame_count: int) -> None:
        maximum = max(0, frame_count - 1)
        if self.maximum() != maximum:
            self._programmatic = True
            self.setRange(0, maximum)
            self._programmatic = False
        self.setEnabled(frame_count > 1)

    def set_position(self, frame_index: int) -> None:
        if self.isSliderDown() or self.value() == frame_index:
            return
        self._programmatic = True
        self.setValue(frame_index)
        self._programmatic = False

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.maximum() > self.minimum():
            option = QStyleOptionSlider()
            self.initStyleOption(option)
            style = self.style()
            handle = style.subControlRect(
                QStyle.ComplexControl.CC_Slider, option, QStyle.SubControl.SC_SliderHandle, self
            )
            if not handle.contains(event.position().toPoint()):
                groove = style.subControlRect(
                    QStyle.ComplexControl.CC_Slider,
                    option,
                    QStyle.SubControl.SC_SliderGroove,
                    self,
                )
                span = max(1, groove.width() - handle.width())
                offset = round(event.position().x()) - groove.x() - handle.width() // 2
                self.setValue(
                    QStyle.sliderValueFromPosition(
                        self.minimum(), self.maximum(), max(0, min(offset, span)), span
                    )
                )
        super().mousePressEvent(event)

    def wheelEvent(self, event: QWheelEvent) -> None:
        # La molette ne déplace pas la lecture par mégarde.
        event.ignore()

    def _value_changed(self, value: int) -> None:
        if not self._programmatic:
            self.seek_requested.emit(value)
