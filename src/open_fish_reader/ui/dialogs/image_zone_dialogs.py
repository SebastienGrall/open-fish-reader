from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from pathlib import Path

from PySide6.QtCore import QDate, QRectF, Signal
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...domain.image_zone import (
    EXCLUSION,
    REGION_OF_INTEREST,
    ImageZone,
    ImageZoneValue,
)
from ...services.image_zone_service import ImageZoneService
from ..widgets.video_widget import VideoWidget

ZONE_COLORS = {
    REGION_OF_INTEREST: QColor("#30d158"),
    EXCLUSION: QColor("#ff453a"),
}
SELECTED_COLOR = QColor("#ffd60a")

TEXTS = {
    REGION_OF_INTEREST: {
        "list_title": "Zone utile de l'image (rognage)",
        "editor_title": "Zone utile de l'image",
        "help": (
            "La zone utile recadre l'affichage sur la vitre et limite l'analyse aux objets "
            "dont le centre est dans la zone. Une seule zone utile à la fois : pour un "
            "nouveau cadrage, fermez la précédente par une date de fin."
        ),
    },
    EXCLUSION: {
        "list_title": "Zones d'exclusion de l'analyse",
        "editor_title": "Zone d'exclusion",
        "help": (
            "Les objets dont le centre tombe dans une zone d'exclusion sont ignorés par "
            "l'analyse (ex. objet coincé devant la vitre). Plusieurs zones possibles, "
            "chacune avec sa période."
        ),
    },
}


def start_of_day(day: date) -> datetime:
    return datetime.combine(day, time()).astimezone()


def zone_period_text(zone: ImageZone) -> tuple[str, str]:
    start = zone.valid_from.strftime("%d/%m/%Y")
    if zone.valid_to is None:
        return start, "sans fin"
    # La fin enregistrée est exclusive (minuit du lendemain) : on affiche le dernier jour.
    return start, (zone.valid_to - timedelta(days=1)).strftime("%d/%m/%Y")


class ImageZoneEditorDialog(QDialog):
    """Tracé ou saisie d'une zone et de sa période de validité."""

    def __init__(
        self,
        *,
        kind: str,
        image: QImage | None,
        frame_size: tuple[int, int],
        initial: ImageZone | None,
        default_day: date,
        save: Callable[[ImageZoneValue], None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(TEXTS[kind]["editor_title"])
        self._kind = kind
        self._save = save
        self._frame_width, self._frame_height = frame_size

        self.preview = VideoWidget()
        self.preview.setMinimumSize(480, 300)
        if image is not None:
            self.preview.set_image(image)
        self.preview.box_drawn.connect(self._box_drawn)
        draw_button = QPushButton("Tracer le rectangle sur l'image")
        draw_button.setEnabled(image is not None)
        draw_button.clicked.connect(self._start_drawing)
        self.draw_hint = QLabel(
            "Glissez sur l'image pour tracer la zone, ou saisissez ses coordonnées."
            if image is not None
            else "Aucune image : saisissez les coordonnées en pixels."
        )
        self.draw_hint.setStyleSheet("color: gray;")

        self.x_spin = self._coordinate_spin(self._frame_width - 1)
        self.y_spin = self._coordinate_spin(self._frame_height - 1)
        self.width_spin = self._coordinate_spin(self._frame_width, minimum=1)
        self.height_spin = self._coordinate_spin(self._frame_height, minimum=1)
        coordinates = QHBoxLayout()
        for label, spin in (
            ("x", self.x_spin),
            ("y", self.y_spin),
            ("largeur", self.width_spin),
            ("hauteur", self.height_spin),
        ):
            coordinates.addWidget(QLabel(label))
            coordinates.addWidget(spin)
        coordinates.addWidget(QLabel(f"px (image {self._frame_width} × {self._frame_height})"))
        coordinates.addStretch()

        self.from_edit = QDateEdit()
        self.to_edit = QDateEdit()
        for edit in (self.from_edit, self.to_edit):
            edit.setCalendarPopup(True)
            edit.setDisplayFormat("dd/MM/yyyy")
        self.open_ended = QCheckBox("Sans date de fin")
        self.open_ended.toggled.connect(lambda checked: self.to_edit.setEnabled(not checked))
        self.comment_edit = QLineEdit()
        self.comment_edit.setPlaceholderText(
            "Ex. cadrage de la vitre" if kind == REGION_OF_INTEREST else "Ex. branche coincée"
        )

        if initial is not None:
            self._set_rect(initial.x, initial.y, initial.width, initial.height)
            self.from_edit.setDate(QDate(initial.valid_from.date()))
            if initial.valid_to is None:
                self.open_ended.setChecked(True)
                self.to_edit.setDate(QDate(initial.valid_from.date()))
            else:
                self.to_edit.setDate(QDate((initial.valid_to - timedelta(days=1)).date()))
            self.comment_edit.setText(initial.comment or "")
        else:
            margin_x, margin_y = self._frame_width // 10, self._frame_height // 10
            self._set_rect(
                margin_x,
                margin_y,
                self._frame_width - 2 * margin_x,
                self._frame_height - 2 * margin_y,
            )
            self.from_edit.setDate(QDate(default_day))
            self.to_edit.setDate(QDate(default_day))
            # Zone utile : en général sans fin ; exclusion : souvent quelques jours.
            self.open_ended.setChecked(kind == REGION_OF_INTEREST)
        self.to_edit.setEnabled(not self.open_ended.isChecked())

        period = QHBoxLayout()
        period.addWidget(self.from_edit)
        period.addWidget(QLabel("au"))
        period.addWidget(self.to_edit)
        period.addWidget(self.open_ended)
        period.addStretch()

        form = QFormLayout()
        form.addRow("Rectangle", coordinates)
        form.addRow("Valable du", period)
        form.addRow("Commentaire", self.comment_edit)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("Enregistrer")
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)

        draw_line = QHBoxLayout()
        draw_line.addWidget(draw_button)
        draw_line.addWidget(self.draw_hint, stretch=1)
        layout = QVBoxLayout(self)
        layout.addWidget(self.preview, stretch=1)
        layout.addLayout(draw_line)
        layout.addLayout(form)
        layout.addWidget(buttons)
        self.resize(760, 620)
        for spin in (self.x_spin, self.y_spin, self.width_spin, self.height_spin):
            spin.valueChanged.connect(self._update_preview)
        self._update_preview()

    def _coordinate_spin(self, maximum: int, minimum: int = 0) -> QSpinBox:
        spin = QSpinBox()
        spin.setRange(minimum, max(minimum, maximum))
        return spin

    def _set_rect(self, x: float, y: float, width: float, height: float) -> None:
        self.x_spin.setValue(round(x))
        self.y_spin.setValue(round(y))
        self.width_spin.setValue(round(width))
        self.height_spin.setValue(round(height))

    def _start_drawing(self) -> None:
        self.preview.setFocus()
        self.preview.start_box_drawing()

    def _box_drawn(self, rect: QRectF) -> None:
        self._set_rect(rect.x(), rect.y(), rect.width(), rect.height())

    def _update_preview(self, *_args) -> None:
        rect = QRectF(
            self.x_spin.value(),
            self.y_spin.value(),
            self.width_spin.value(),
            self.height_spin.value(),
        )
        self.preview.set_zone_overlays([(rect, ZONE_COLORS[self._kind])])

    def value(self) -> ImageZoneValue:
        valid_from = start_of_day(self.from_edit.date().toPython())
        valid_to = None
        if not self.open_ended.isChecked():
            valid_to = start_of_day(self.to_edit.date().toPython() + timedelta(days=1))
        return ImageZoneValue(
            kind=self._kind,
            valid_from=valid_from,
            valid_to=valid_to,
            x=float(self.x_spin.value()),
            y=float(self.y_spin.value()),
            width=float(self.width_spin.value()),
            height=float(self.height_spin.value()),
            frame_width=self._frame_width,
            frame_height=self._frame_height,
            comment=self.comment_edit.text().strip() or None,
        )

    def _accept(self) -> None:
        try:
            self._save(self.value())
        except ValueError as error:
            QMessageBox.warning(self, "Zone non enregistrée", str(error))
            return
        self.accept()


class ImageZonesDialog(QDialog):
    """Liste des zones d'un type pour la station, avec aperçu sur l'image."""

    zones_changed = Signal()

    def __init__(
        self,
        *,
        kind: str,
        database_path: Path,
        station_id: int,
        image: QImage | None,
        frame_size: tuple[int, int] | None,
        reference_moment: datetime | None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(TEXTS[kind]["list_title"])
        self._kind = kind
        self._database_path = database_path
        self._station_id = station_id
        self._image = image
        self._frame_size = frame_size
        self._reference_moment = reference_moment
        self._service = ImageZoneService()
        self._zones: list[ImageZone] = []

        help_label = QLabel(TEXTS[kind]["help"])
        help_label.setWordWrap(True)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(("Du", "Au", "Rectangle (px)", "Commentaire"))
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.itemSelectionChanged.connect(self._update_preview)
        self.table.cellDoubleClicked.connect(lambda _row, _column: self._edit())

        self.preview = VideoWidget()
        self.preview.setMinimumSize(420, 260)
        if image is not None:
            self.preview.set_image(image)
        self.preview_label = QLabel()
        self.preview_label.setWordWrap(True)

        self.add_button = QPushButton("Ajouter…")
        self.edit_button = QPushButton("Modifier…")
        self.delete_button = QPushButton("Supprimer")
        self.add_button.clicked.connect(self._add)
        self.edit_button.clicked.connect(self._edit)
        self.delete_button.clicked.connect(self._delete)
        if frame_size is None:
            self.add_button.setEnabled(False)
            self.add_button.setToolTip("Ouvrez une séquence pour tracer une zone sur l'image.")

        actions = QHBoxLayout()
        actions.addWidget(self.add_button)
        actions.addWidget(self.edit_button)
        actions.addWidget(self.delete_button)
        actions.addStretch()
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(help_label)
        content = QHBoxLayout()
        left = QVBoxLayout()
        left.addWidget(self.table, stretch=1)
        left.addLayout(actions)
        right = QVBoxLayout()
        right.addWidget(self.preview, stretch=1)
        right.addWidget(self.preview_label)
        content.addLayout(left, stretch=1)
        content.addLayout(right, stretch=1)
        layout.addLayout(content, stretch=1)
        layout.addWidget(close)
        self.resize(1000, 520)
        self._reload()

    @property
    def zones(self) -> list[ImageZone]:
        return list(self._zones)

    def _reload(self, select_id: int | None = None) -> None:
        self._zones = self._service.list_for_station(
            self._database_path, self._station_id, self._kind
        )
        self.table.setRowCount(len(self._zones))
        for row, zone in enumerate(self._zones):
            start, end = zone_period_text(zone)
            values = (
                start,
                end,
                f"{zone.x:.0f}, {zone.y:.0f} — {zone.width:.0f} × {zone.height:.0f}",
                zone.comment or "",
            )
            for column, value in enumerate(values):
                self.table.setItem(row, column, QTableWidgetItem(value))
        row = next((i for i, zone in enumerate(self._zones) if zone.id == select_id), None)
        if row is not None:
            self.table.selectRow(row)
        self._update_preview()

    def _selected(self) -> ImageZone | None:
        rows = self.table.selectionModel().selectedRows()
        return self._zones[rows[0].row()] if rows else None

    def _update_preview(self) -> None:
        selected = self._selected()
        self.edit_button.setEnabled(selected is not None)
        self.delete_button.setEnabled(selected is not None)
        overlays = []
        shown = 0
        for zone in self._zones:
            active = self._reference_moment is None or zone.is_valid_at(self._reference_moment)
            if zone is not selected and not active:
                continue
            width, height = self._frame_size or (zone.frame_width, zone.frame_height)
            x, y, w, h = zone.scaled_to(width, height)
            color = SELECTED_COLOR if zone is selected else ZONE_COLORS[self._kind]
            overlays.append((QRectF(x, y, w, h), color))
            shown += 1
        self.preview.set_zone_overlays(overlays)
        self.preview_label.setText(self._applied_text(shown))

    def _applied_text(self, shown: int) -> str:
        if self._reference_moment is None:
            return f"Aperçu : {shown} zone(s)."
        day = f"{self._reference_moment:%d/%m/%Y}"
        active = [zone for zone in self._zones if zone.is_valid_at(self._reference_moment)]
        if self._kind != REGION_OF_INTEREST:
            return f"Séquence affichée ({day}) : {len(active)} zone(s) d'exclusion en vigueur."
        if not active:
            return (
                f"Séquence affichée ({day}) : aucune zone utile en vigueur, "
                "l'image entière est affichée."
            )
        start, end = zone_period_text(active[0])
        period = f"à partir du {start}" if active[0].valid_to is None else f"du {start} au {end}"
        return f"Séquence affichée ({day}) : zone utile {period} appliquée."

    def _default_day(self) -> date:
        return (self._reference_moment or datetime.now().astimezone()).date()

    def _open_editor(self, initial: ImageZone | None) -> int | None:
        saved: list[int] = []
        frame_size = self._frame_size or (
            (initial.frame_width, initial.frame_height) if initial else None
        )
        if frame_size is None:
            return None

        def save(value: ImageZoneValue) -> None:
            if initial is None:
                saved.append(self._service.create(self._database_path, self._station_id, value))
            else:
                self._service.update(self._database_path, initial.id, value)
                saved.append(initial.id)

        editor = ImageZoneEditorDialog(
            kind=self._kind,
            image=self._image,
            frame_size=frame_size,
            initial=initial,
            default_day=self._default_day(),
            save=save,
            parent=self,
        )
        if editor.exec() != QDialog.DialogCode.Accepted or not saved:
            return None
        self.zones_changed.emit()
        return saved[0]

    def _add(self) -> None:
        zone_id = self._open_editor(None)
        if zone_id is not None:
            self._reload(zone_id)

    def _edit(self) -> None:
        zone = self._selected()
        if zone is None:
            return
        zone_id = self._open_editor(zone)
        if zone_id is not None:
            self._reload(zone_id)

    def _delete(self) -> None:
        zone = self._selected()
        if zone is None:
            return
        start, end = zone_period_text(zone)
        answer = QMessageBox.question(
            self, "Supprimer la zone", f"Supprimer la zone valable du {start} au {end} ?"
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._service.delete(self._database_path, zone.id)
        self.zones_changed.emit()
        self._reload()
