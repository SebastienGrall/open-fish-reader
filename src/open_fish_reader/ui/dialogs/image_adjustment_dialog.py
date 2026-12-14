from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ...video.image_adjustment import (
    BRIGHTNESS_RANGE,
    CONTRAST_RANGE,
    GAMMA_RANGE,
    ImageAdjustments,
    LocalAdjustment,
    ToneSettings,
)
from ..widgets.video_widget import VideoWidget

LOCAL_ZONE_COLOR = QColor(255, 214, 10, 0)  # contour seul : l'effet reste visible
GAMMA_SCALE = 100


class _SliderField(QWidget):
    """Curseur et champ numérique synchronisés."""

    value_changed = Signal()

    def __init__(self, minimum: float, maximum: float, decimals: int = 0) -> None:
        super().__init__()
        self._scale = 10**decimals
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(round(minimum * self._scale), round(maximum * self._scale))
        if decimals:
            self.spin: QSpinBox | QDoubleSpinBox = QDoubleSpinBox()
            self.spin.setDecimals(decimals)
            self.spin.setSingleStep(0.05)
        else:
            self.spin = QSpinBox()
        self.spin.setRange(minimum, maximum)
        self.spin.setFixedWidth(80)
        self.slider.valueChanged.connect(self._slider_moved)
        self.spin.valueChanged.connect(self._spin_changed)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.slider, stretch=1)
        layout.addWidget(self.spin)

    def value(self) -> float:
        return float(self.spin.value())

    def set_value(self, value: float) -> None:
        self.spin.setValue(value)

    def _slider_moved(self, position: int) -> None:
        value = position / self._scale
        if abs(self.spin.value() - value) > 1e-9:
            self.spin.setValue(value)

    def _spin_changed(self, value: float) -> None:
        position = round(value * self._scale)
        if self.slider.value() != position:
            self.slider.blockSignals(True)
            self.slider.setValue(position)
            self.slider.blockSignals(False)
        self.value_changed.emit()


class _ToneFields(QWidget):
    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.brightness = _SliderField(*BRIGHTNESS_RANGE)
        self.contrast = _SliderField(*CONTRAST_RANGE)
        self.gamma = _SliderField(*GAMMA_RANGE, decimals=2)
        form = QFormLayout(self)
        form.setContentsMargins(0, 0, 0, 0)
        form.addRow("Luminosité", self.brightness)
        form.addRow("Contraste", self.contrast)
        form.addRow("Gamma (> 1 : éclaircit les zones sombres)", self.gamma)
        for field in (self.brightness, self.contrast, self.gamma):
            field.value_changed.connect(self.changed)

    def tone(self) -> ToneSettings:
        return ToneSettings(
            brightness=round(self.brightness.value()),
            contrast=round(self.contrast.value()),
            gamma=round(self.gamma.value(), 2),
        )

    def set_tone(self, tone: ToneSettings) -> None:
        for field in (self.brightness, self.contrast, self.gamma):
            field.blockSignals(True)
        self.brightness.set_value(tone.brightness)
        self.contrast.set_value(tone.contrast)
        self.gamma.set_value(tone.gamma)
        for field in (self.brightness, self.contrast, self.gamma):
            field.blockSignals(False)


class ImageAdjustmentDialog(QDialog):
    """Réglages d'affichage de l'image (non modal : la lecture continue)."""

    adjustments_changed = Signal(object)

    def __init__(
        self,
        adjustments: ImageAdjustments,
        image: QImage | None,
        view_region: QRectF | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Réglages de l'image")
        self._local = adjustments.local
        self._frame_size: tuple[int, int] | None = None
        self._updating = False

        self.preview = VideoWidget()
        self.preview.setMinimumSize(320, 160)
        self.preview.box_drawn.connect(self._zone_drawn)

        self.enabled_check = QCheckBox("Appliquer les réglages à l'affichage")
        self.global_fields = _ToneFields()
        global_box = QGroupBox("Image entière")
        QVBoxLayout(global_box).addWidget(self.global_fields)

        self.local_box = QGroupBox("Zone réglée séparément (en plus de l'image entière)")
        self.local_box.setCheckable(True)
        self.local_fields = _ToneFields()
        self.feather = _SliderField(0, 200)
        self.feather.spin.setSuffix(" px")
        self.draw_button = QPushButton("Tracer la zone sur l'aperçu")
        self.draw_button.clicked.connect(self._start_drawing)
        self.bottom_button = QPushButton("Tiers bas de l'image")
        self.bottom_button.clicked.connect(self._bottom_third)
        self.zone_label = QLabel()
        self.zone_label.setStyleSheet("color: gray;")
        zone_line = QHBoxLayout()
        zone_line.addWidget(self.draw_button)
        zone_line.addWidget(self.bottom_button)
        zone_line.addWidget(self.zone_label, stretch=1)
        local_layout = QVBoxLayout(self.local_box)
        local_layout.addLayout(zone_line)
        local_layout.addWidget(self.local_fields)
        feather_form = QFormLayout()
        feather_form.addRow("Fondu sur les bords", self.feather)
        local_layout.addLayout(feather_form)

        note = QLabel(
            "Seul l'affichage change : vidéos, mesures, exports et analyses utilisent "
            "l'image d'origine. Réglages mémorisés pour la station."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: gray;")

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        reset = buttons.addButton("Réinitialiser", QDialogButtonBox.ButtonRole.ResetRole)
        reset.clicked.connect(self._reset)
        buttons.rejected.connect(self.close)

        # Réglages défilants : la fenêtre tient sur un petit écran (ex. 1366×768).
        controls = QWidget()
        controls_layout = QVBoxLayout(controls)
        controls_layout.setContentsMargins(0, 0, 0, 0)
        controls_layout.addWidget(self.enabled_check)
        controls_layout.addWidget(global_box)
        controls_layout.addWidget(self.local_box)
        controls_layout.addWidget(note)
        controls_layout.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(controls)
        scroll.setMinimumHeight(180)

        layout = QVBoxLayout(self)
        layout.addWidget(self.preview, stretch=3)
        layout.addWidget(scroll, stretch=2)
        layout.addWidget(buttons)
        self.resize(640, 820)

        self._load(adjustments)
        self.enabled_check.toggled.connect(self._changed)
        self.global_fields.changed.connect(self._changed)
        self.local_fields.changed.connect(self._changed)
        self.feather.value_changed.connect(self._changed)
        self.local_box.toggled.connect(self._changed)
        self.preview.set_view_region(view_region)
        self.set_image(image)

    # ------------------------------------------------------------------

    def set_image(self, image: QImage | None) -> None:
        """Image d'origine affichée dans l'aperçu (image courante de la vidéo)."""
        if image is None or image.isNull():
            self._frame_size = None
            self.preview.clear()
        else:
            self._frame_size = (image.width(), image.height())
            self.preview.set_image(image)
        self.draw_button.setEnabled(self._frame_size is not None)
        self.bottom_button.setEnabled(self._frame_size is not None)
        self._refresh_preview()

    def set_view_region(self, region: QRectF | None) -> None:
        self.preview.set_view_region(region)

    def adjustments(self) -> ImageAdjustments:
        local = self._local
        if local is not None:
            local = replace(
                local,
                tone=self.local_fields.tone(),
                feather=round(self.feather.value()),
                enabled=self.local_box.isChecked(),
            )
        return ImageAdjustments(
            enabled=self.enabled_check.isChecked(),
            tone=self.global_fields.tone(),
            local=local,
        )

    # ------------------------------------------------------------------

    def _load(self, adjustments: ImageAdjustments) -> None:
        self._updating = True
        self.enabled_check.setChecked(adjustments.enabled)
        self.global_fields.set_tone(adjustments.tone)
        local = adjustments.local
        self._local = local
        self.local_fields.set_tone(local.tone if local else ToneSettings(gamma=1.6))
        self.feather.set_value(local.feather if local else 30)
        self.local_box.setChecked(local is not None and local.enabled)
        self._updating = False

    def _set_local_rect(self, x: float, y: float, width: float, height: float) -> None:
        assert self._frame_size is not None
        frame_width, frame_height = self._frame_size
        self._local = LocalAdjustment(
            x=x,
            y=y,
            width=width,
            height=height,
            frame_width=frame_width,
            frame_height=frame_height,
            tone=self.local_fields.tone(),
            feather=round(self.feather.value()),
        )
        self.local_box.blockSignals(True)
        self.local_box.setChecked(True)
        self.local_box.blockSignals(False)
        self._changed()

    def _start_drawing(self) -> None:
        self.preview.setFocus()
        self.preview.start_box_drawing()

    def _zone_drawn(self, rect: QRectF) -> None:
        self._set_local_rect(rect.x(), rect.y(), rect.width(), rect.height())

    def _bottom_third(self) -> None:
        if self._frame_size is None:
            return
        width, height = self._frame_size
        self._set_local_rect(0, height * 2 / 3, width, height / 3)

    def _reset(self) -> None:
        self._load(ImageAdjustments(local=None))
        self._changed()

    def _changed(self, *_args) -> None:
        if self._updating:
            return
        self._refresh_preview()
        self.adjustments_changed.emit(self.adjustments())

    def _refresh_preview(self) -> None:
        adjustments = self.adjustments()
        self.preview.set_image_adjustments(adjustments)
        local = adjustments.local
        if local is None:
            self.zone_label.setText("Aucune zone tracée.")
            self.preview.set_zone_overlays([])
            return
        size = self._frame_size or (local.frame_width, local.frame_height)
        x, y, w, h = local.scaled_to(*size)
        self.zone_label.setText(f"Zone : {x}, {y} — {w} × {h} px")
        self.preview.set_zone_overlays(
            [(QRectF(x, y, w, h), LOCAL_ZONE_COLOR)] if self.local_box.isChecked() else []
        )
