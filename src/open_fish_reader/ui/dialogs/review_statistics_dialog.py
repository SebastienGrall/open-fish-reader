from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QGuiApplication
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...domain.review_tracking import ReviewSessionRow
from ...services.review_statistics import (
    DATE_BASES,
    GRANULARITIES,
    MONTH,
    RECORDING_DATE,
    aggregate_sessions,
    operators_of,
    write_statistics_csv,
)
from ...services.review_time_tracker import format_duration


class ReviewStatisticsDialog(QDialog):
    """Tableau du temps de dépouillement par période et par opérateur."""

    def __init__(
        self,
        station_name: str,
        rows: Sequence[ReviewSessionRow],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._rows = list(rows)
        self._station_name = station_name
        self._totals = []
        self.setWindowTitle("Temps de dépouillement")
        self.resize(760, 520)

        self.granularity_combo = QComboBox()
        for key, label in GRANULARITIES.items():
            self.granularity_combo.addItem(label, key)
        self.granularity_combo.setCurrentIndex(self.granularity_combo.findData(MONTH))
        self.basis_combo = QComboBox()
        for key, label in DATE_BASES.items():
            self.basis_combo.addItem(label, key)
        self.basis_combo.setCurrentIndex(self.basis_combo.findData(RECORDING_DATE))
        self.granularity_combo.currentIndexChanged.connect(self._refresh)
        self.basis_combo.currentIndexChanged.connect(self._refresh)

        self.table = QTableWidget()
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)

        export_button = QPushButton("Exporter CSV…")
        export_button.setToolTip("Une ligne par période et par opérateur")
        export_button.clicked.connect(self._export_csv)
        copy_button = QPushButton("Copier le tableau")
        copy_button.setToolTip("Copie au format tableur (colle dans Excel / LibreOffice)")
        copy_button.clicked.connect(self._copy)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        buttons.addButton(export_button, QDialogButtonBox.ButtonRole.ActionRole)
        buttons.addButton(copy_button, QDialogButtonBox.ButtonRole.ActionRole)

        options = QHBoxLayout()
        options.addWidget(QLabel("Regrouper par"))
        options.addWidget(self.granularity_combo)
        options.addSpacing(16)
        options.addWidget(QLabel("selon la"))
        options.addWidget(self.basis_combo)
        options.addStretch()

        note = QLabel(
            "Temps actif : lecture, plus 30 s après chaque action en pause. "
            f"Station : {station_name}. Données de ce poste uniquement."
        )
        note.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.addLayout(options)
        layout.addWidget(self.table)
        layout.addWidget(note)
        layout.addWidget(buttons)
        self._refresh()

    def _refresh(self) -> None:
        totals = aggregate_sessions(
            self._rows, self.granularity_combo.currentData(), self.basis_combo.currentData()
        )
        self._totals = totals
        operators = operators_of(totals)
        headers = ["Période", "Total", *operators]
        self.table.clear()
        self.table.setColumnCount(len(headers))
        self.table.setHorizontalHeaderLabels(headers)
        self.table.setRowCount(len(totals) + (1 if totals else 0))
        for row, item in enumerate(totals):
            values = [item.period.label, item.total_ms]
            values += [item.by_operator.get(operator, 0) for operator in operators]
            self._fill_row(row, values)
        if totals:
            grand = [sum(item.by_operator.get(op, 0) for item in totals) for op in operators]
            self._fill_row(len(totals), ["Total", sum(grand), *grand], bold=True)

    def _fill_row(self, row: int, values: list, bold: bool = False) -> None:
        for column, value in enumerate(values):
            if isinstance(value, int):
                text = format_duration(value) if value else ""
                alignment = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            else:
                text = str(value)
                alignment = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
            cell = QTableWidgetItem(text)
            cell.setTextAlignment(alignment)
            if bold:
                font = QFont(cell.font())
                font.setBold(True)
                cell.setFont(font)
            self.table.setItem(row, column, cell)

    def table_text(self) -> str:
        lines = [
            "\t".join(
                self.table.horizontalHeaderItem(column).text()
                for column in range(self.table.columnCount())
            )
        ]
        for row in range(self.table.rowCount()):
            lines.append(
                "\t".join(
                    (self.table.item(row, column).text() if self.table.item(row, column) else "")
                    for column in range(self.table.columnCount())
                )
            )
        return "\n".join(lines)

    def _copy(self) -> None:
        QGuiApplication.clipboard().setText(self.table_text())

    def _export_csv(self) -> None:
        if not self._totals:
            QMessageBox.information(
                self, "Aucun temps", "Aucun temps de dépouillement n'est enregistré."
            )
            return
        granularity = self.granularity_combo.currentData()
        basis = self.basis_combo.currentData()
        default_name = (
            f"temps_depouillement_{self._station_name}_{granularity}_{date.today():%Y-%m-%d}.csv"
        )
        selected_path, _filter = QFileDialog.getSaveFileName(
            self,
            "Exporter le temps de dépouillement",
            default_name,
            "Fichiers CSV (*.csv);;Tous les fichiers (*)",
        )
        if not selected_path:
            return
        output_path = Path(selected_path)
        if output_path.suffix.lower() != ".csv":
            output_path = output_path.with_suffix(".csv")
        try:
            count = write_statistics_csv(output_path, self._totals, granularity, basis)
        except OSError as error:
            QMessageBox.critical(self, "Export impossible", str(error))
            return
        QMessageBox.information(
            self, "Export terminé", f"{count} ligne(s) exportée(s) :\n{output_path}"
        )
