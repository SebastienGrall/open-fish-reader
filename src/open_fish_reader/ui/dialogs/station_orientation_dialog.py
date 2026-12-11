from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QDateTime
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDateTimeEdit,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...domain.station_orientation import LEFT_TO_RIGHT, RIGHT_TO_LEFT
from ...services.station_orientation_service import StationOrientationService

UPSTREAM_DIRECTION_LABELS = {
    LEFT_TO_RIGHT: "Gauche → droite",
    RIGHT_TO_LEFT: "Droite → gauche",
}


@dataclass(frozen=True, slots=True)
class StationOrientationValue:
    valid_from: datetime
    upstream_direction: str
    comment: str | None


class StationOrientationEditorDialog(QDialog):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Nouvelle orientation de la station")
        self.resize(440, 200)

        self.valid_from_edit = QDateTimeEdit(QDateTime.currentDateTime())
        self.valid_from_edit.setCalendarPopup(True)
        self.valid_from_edit.setDisplayFormat("dd/MM/yyyy HH:mm:ss")

        self.direction_combo = QComboBox()
        for direction, label in UPSTREAM_DIRECTION_LABELS.items():
            self.direction_combo.addItem(label, direction)

        self.comment_edit = QLineEdit()
        self.comment_edit.setPlaceholderText("Ex. caméra installée rive gauche")

        form = QFormLayout()
        form.addRow("Valide à partir du *", self.valid_from_edit)
        form.addRow("Montaison à l'image *", self.direction_combo)
        form.addRow("Commentaire", self.comment_edit)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("Enregistrer")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(buttons)

    def value(self) -> StationOrientationValue:
        return StationOrientationValue(
            valid_from=self.valid_from_edit.dateTime().toPython().astimezone(),
            upstream_direction=str(self.direction_combo.currentData()),
            comment=self.comment_edit.text().strip() or None,
        )


class StationOrientationDialog(QDialog):
    def __init__(
        self,
        database_path: Path,
        station_id: int,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.database_path = database_path
        self.station_id = station_id
        self.service = StationOrientationService()
        self.setWindowTitle("Orientation de la station")
        self.resize(760, 420)

        title = QLabel("Orientation de la station")
        title.setStyleSheet("font-size: 18px; font-weight: 600;")
        description = QLabel(
            "Indique dans quel sens les poissons en montaison traversent l'image. "
            "Ce réglage sert à déduire le sens visuel des objets annotés. "
            "Une nouvelle orientation clôt automatiquement la précédente "
            "(caméra déplacée ou retournée)."
        )
        description.setWordWrap(True)

        add_button = QPushButton("Ajouter une orientation…")
        add_button.clicked.connect(self._add)
        actions = QHBoxLayout()
        actions.addWidget(add_button)
        actions.addStretch()

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Début", "Fin", "Montaison à l'image", "Commentaire"])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)

        close_button = QPushButton("Fermer")
        close_button.clicked.connect(self.accept)
        buttons = QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(close_button)

        layout = QVBoxLayout(self)
        layout.addWidget(title)
        layout.addWidget(description)
        layout.addLayout(actions)
        layout.addWidget(self.table, stretch=1)
        layout.addLayout(buttons)

        self._reload()

    def _reload(self) -> None:
        items = self.service.list_for_station(self.database_path, self.station_id)
        self.table.setRowCount(len(items))
        for row, item in enumerate(items):
            values = (
                item.valid_from.strftime("%d/%m/%Y %H:%M:%S"),
                item.valid_to.strftime("%d/%m/%Y %H:%M:%S") if item.valid_to else "en cours",
                UPSTREAM_DIRECTION_LABELS.get(item.upstream_direction, item.upstream_direction),
                item.comment or "",
            )
            for column, value in enumerate(values):
                self.table.setItem(row, column, QTableWidgetItem(value))
        self.table.resizeColumnsToContents()

    def _add(self) -> None:
        dialog = StationOrientationEditorDialog(self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        value = dialog.value()
        try:
            self.service.create(
                self.database_path,
                self.station_id,
                value.valid_from,
                value.upstream_direction,
                value.comment,
            )
        except ValueError as error:
            QMessageBox.warning(self, "Orientation invalide", str(error))
            return
        self._reload()
