"""Saisie et liste des périodes d'arrêt ou de dysfonctionnement des dispositifs."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QDateTime
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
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

from ...domain.device_period import STOP_TYPES, DevicePeriod, DevicePeriodValue
from ...services.device_period_service import DevicePeriodService

DATETIME_FORMAT = "dd/MM/yyyy HH:mm:ss"


def _qdatetime(moment: datetime) -> QDateTime:
    return QDateTime(moment.astimezone().replace(tzinfo=None))


class DevicePeriodEditorDialog(QDialog):
    """Nouvelle période (début = heure de l'image affichée) ou modification."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        period: DevicePeriod | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(
            "Nouvelle période d'arrêt" if period is None else "Modifier la période d'arrêt"
        )
        self.resize(460, 300)
        self.type_combo = QComboBox()
        for code, label in STOP_TYPES.items():
            self.type_combo.addItem(label, code)
        self.type_combo.setCurrentIndex(self.type_combo.findData("3"))  # maintenance
        self.start_edit = QDateTimeEdit()
        self.end_edit = QDateTimeEdit()
        for edit in (self.start_edit, self.end_edit):
            edit.setCalendarPopup(True)
            edit.setDisplayFormat(DATETIME_FORMAT)
        self.in_progress_check = QCheckBox("En cours (fin pas encore vue)")
        self.in_progress_check.toggled.connect(
            lambda checked: self.end_edit.setEnabled(not checked)
        )
        self.crossing_check = QCheckBox("Dispositif de franchissement (passe)")
        self.counting_check = QCheckBox("Dispositif de comptage (vidéo)")
        self.counting_check.setChecked(True)
        self.comment_edit = QLineEdit()
        self.comment_edit.setPlaceholderText("Ex. nettoyage vitre")

        moment = start or datetime.now().astimezone()
        self.start_edit.setDateTime(_qdatetime(moment))
        self.end_edit.setDateTime(_qdatetime(end or moment))
        self.in_progress_check.setChecked(end is None)
        if period is not None:
            self.type_combo.setCurrentIndex(self.type_combo.findData(period.stop_type))
            self.start_edit.setDateTime(_qdatetime(period.started_at))
            if period.ended_at is not None:
                self.end_edit.setDateTime(_qdatetime(period.ended_at))
            self.in_progress_check.setChecked(period.ended_at is None)
            self.crossing_check.setChecked(period.on_crossing_device)
            self.counting_check.setChecked(period.on_counting_device)
            self.comment_edit.setText(period.comment or "")
            if end is not None:  # « Terminer la période » : fin = heure de l'image
                self.end_edit.setDateTime(_qdatetime(end))
                self.in_progress_check.setChecked(False)

        form = QFormLayout()
        form.addRow("Type", self.type_combo)
        form.addRow("Début", self.start_edit)
        end_row = QHBoxLayout()
        end_row.addWidget(self.end_edit, stretch=1)
        end_row.addWidget(self.in_progress_check)
        form.addRow("Fin", end_row)
        devices = QVBoxLayout()
        devices.addWidget(self.crossing_check)
        devices.addWidget(self.counting_check)
        form.addRow("Dispositifs", devices)
        form.addRow("Commentaire", self.comment_edit)
        hint = QLabel(
            "Début et fin sont préremplis avec l'heure de l'image affichée ; corrigez-les si besoin."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: gray;")
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("Enregistrer")
        buttons.accepted.connect(self._validate_and_accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(hint)
        layout.addWidget(buttons)

    def value(self) -> DevicePeriodValue:
        return DevicePeriodValue(
            stop_type=str(self.type_combo.currentData()),
            started_at=self.start_edit.dateTime().toPython().astimezone(),
            ended_at=(
                None
                if self.in_progress_check.isChecked()
                else self.end_edit.dateTime().toPython().astimezone()
            ),
            on_crossing_device=self.crossing_check.isChecked(),
            on_counting_device=self.counting_check.isChecked(),
            comment=self.comment_edit.text().strip() or None,
        )

    def _validate_and_accept(self) -> None:
        value = self.value()
        if value.ended_at is not None and value.ended_at <= value.started_at:
            QMessageBox.warning(self, "Période invalide", "La fin doit suivre le début.")
            return
        if not (value.on_crossing_device or value.on_counting_device):
            QMessageBox.warning(
                self, "Période invalide", "Cochez au moins un dispositif (passe ou comptage)."
            )
            return
        self.accept()


def confirm_exported_change(
    parent: QWidget,
    service: DevicePeriodService,
    database_path: Path,
    period: DevicePeriod,
    action: str,
) -> bool:
    """Avertit si la période a déjà été importée dans STACOMI ; renvoie False si annulé."""
    exports = service.exports(database_path, period)
    if not exports:
        return True
    targets = ", ".join(
        f"dispositif {row['dis_identifiant']} ({row['database_label']})" for row in exports
    )
    answer = QMessageBox.warning(
        parent,
        "Période importée dans la base STACOMI",
        f"Cette période a été importée dans la base STACOMI : {targets}.\n\n"
        f"Pensez à faire le changement de ce côté après l'avoir {action}.\n\nContinuer ?",
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )
    return answer == QMessageBox.StandardButton.Yes


class DevicePeriodListDialog(QDialog):
    """Toutes les périodes de la station ; ajout, modification, suppression."""

    def __init__(
        self,
        database_path: Path,
        station_id: int,
        current_time: datetime | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Périodes de fonctionnement des dispositifs")
        self.resize(900, 460)
        self.database_path = database_path
        self.station_id = station_id
        self.current_time = current_time
        self.service = DevicePeriodService()
        self.changed = False
        self._periods: list[DevicePeriod] = []

        description = QLabel(
            "Arrêts et dysfonctionnements saisis pendant le dépouillement. Ils sont exportés "
            "vers STACOMI avec les passages (fenêtre Export STACOMI) une fois terminés."
        )
        description.setWordWrap(True)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(
            ["Type", "Début", "Fin", "Dispositifs", "Commentaire", "STACOMI"]
        )
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True)
        actions = QHBoxLayout()
        for text, slot in (
            ("Ajouter…", self._add),
            ("Modifier…", self._edit),
            ("Supprimer", self._delete),
        ):
            button = QPushButton(text)
            button.clicked.connect(slot)
            actions.addWidget(button)
        actions.addStretch(1)
        close = QPushButton("Fermer")
        close.clicked.connect(self.accept)
        actions.addWidget(close)
        layout = QVBoxLayout(self)
        layout.addWidget(description)
        layout.addWidget(self.table, stretch=1)
        layout.addLayout(actions)
        self._reload()

    def _reload(self) -> None:
        self._periods = self.service.list_for_station(self.database_path, self.station_id)
        self.table.setRowCount(len(self._periods))
        for row, period in enumerate(self._periods):
            exported = len(self.service.exports(self.database_path, period))
            values = [
                period.label,
                period.started_at.astimezone().strftime("%d/%m/%Y %H:%M:%S"),
                (
                    period.ended_at.astimezone().strftime("%d/%m/%Y %H:%M:%S")
                    if period.ended_at
                    else "en cours"
                ),
                " + ".join(
                    name
                    for name, used in (
                        ("passe", period.on_crossing_device),
                        ("comptage", period.on_counting_device),
                    )
                    if used
                ),
                period.comment or "",
                "exportée" if exported else "",
            ]
            for column, value in enumerate(values):
                self.table.setItem(row, column, QTableWidgetItem(value))
        self.table.resizeColumnsToContents()

    def _selected(self) -> DevicePeriod | None:
        row = self.table.currentRow()
        return self._periods[row] if 0 <= row < len(self._periods) else None

    def _add(self) -> None:
        dialog = DevicePeriodEditorDialog(self, start=self.current_time)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            self.service.create(self.database_path, self.station_id, dialog.value())
        except ValueError as error:
            QMessageBox.warning(self, "Période invalide", str(error))
            return
        self.changed = True
        self._reload()

    def _edit(self) -> None:
        period = self._selected()
        if period is None:
            QMessageBox.information(self, "Aucune période", "Sélectionnez une période.")
            return
        if not confirm_exported_change(self, self.service, self.database_path, period, "modifiée"):
            return
        dialog = DevicePeriodEditorDialog(self, period=period)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            self.service.update(self.database_path, period.id, dialog.value())
        except ValueError as error:
            QMessageBox.warning(self, "Période invalide", str(error))
            return
        self.changed = True
        self._reload()

    def _delete(self) -> None:
        period = self._selected()
        if period is None:
            QMessageBox.information(self, "Aucune période", "Sélectionnez une période.")
            return
        if not confirm_exported_change(self, self.service, self.database_path, period, "supprimée"):
            return
        if (
            QMessageBox.question(
                self,
                "Supprimer la période",
                f"Supprimer la période « {period.label} » du "
                f"{period.started_at.astimezone():%d/%m/%Y %H:%M:%S} ?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            != QMessageBox.StandardButton.Yes
        ):
            return
        self.service.delete(self.database_path, period.id)
        self.changed = True
        self._reload()
