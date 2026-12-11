from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...domain.review_tracking import DayReviewSummary
from ...services.review_time_tracker import format_duration

COLUMNS = ("Journée", "État", "Opérateur(s)", "Temps actif", "Index")
COMPLETED_COLOR = QColor(46, 160, 67)


class DaySelectionDialog(QDialog):
    day_selected = Signal(Path, bool)

    def __init__(
        self,
        day_folders: list[Path],
        indexed_days: dict[str, tuple[int, int]],
        parent: QWidget | None = None,
        summaries: dict[str, DayReviewSummary] | None = None,
    ) -> None:
        super().__init__(parent)
        summaries = summaries or {}
        self.setWindowTitle("Choisir une journée")
        self.resize(820, 520)
        title = QLabel("Sélectionnez la journée à dépouiller")
        title.setStyleSheet("font-size: 16px; font-weight: 600;")

        self.days_list = QTreeWidget()
        self.days_list.setHeaderLabels(COLUMNS)
        self.days_list.setRootIsDecorated(False)
        self.days_list.setAlternatingRowColors(True)
        self.days_list.header().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.days_list.header().setStretchLastSection(True)
        for folder in sorted(day_folders, reverse=True):
            self.days_list.addTopLevelItem(
                self._make_item(folder, indexed_days.get(folder.name, (0, 0)), summaries)
            )

        completed = sum(1 for summary in summaries.values() if summary.completed)
        self.hide_completed_checkbox = QCheckBox("Masquer les journées traitées")
        self.hide_completed_checkbox.toggled.connect(self._apply_filter)
        self.summary_label = QLabel(f"{completed} / {len(day_folders)} journée(s) traitée(s)")

        open_button = QPushButton("Ouvrir la journée")
        refresh_button = QPushButton("Réindexer")
        close_button = QPushButton("Fermer")
        open_button.setDefault(True)
        open_button.clicked.connect(lambda: self._select(False))
        refresh_button.clicked.connect(lambda: self._select(True))
        close_button.clicked.connect(self.reject)
        self.days_list.itemDoubleClicked.connect(lambda _item, _column: self._select(False))

        options = QHBoxLayout()
        options.addWidget(self.hide_completed_checkbox)
        options.addStretch()
        options.addWidget(self.summary_label)
        buttons = QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(refresh_button)
        buttons.addWidget(open_button)
        buttons.addWidget(close_button)
        layout = QVBoxLayout(self)
        layout.addWidget(title)
        layout.addWidget(self.days_list)
        layout.addLayout(options)
        layout.addLayout(buttons)
        if self.days_list.topLevelItemCount():
            self.days_list.setCurrentItem(self.days_list.topLevelItem(0))

    @staticmethod
    def _make_item(
        folder: Path,
        index_counts: tuple[int, int],
        summaries: dict[str, DayReviewSummary],
    ) -> QTreeWidgetItem:
        events, parts = index_counts
        summary = summaries.get(folder.name)
        date_text = datetime.strptime(folder.name, "%Y-%m-%d").strftime("%d/%m/%Y")
        index_text = f"{events} événements, {parts} parties" if events or parts else "Non indexée"
        state = "À dépouiller"
        operators = ""
        active = ""
        tooltip = ""
        if summary is not None:
            operators = ", ".join(summary.operators)
            active = format_duration(summary.active_ms) if summary.active_ms else ""
            if summary.completed:
                done_on = summary.completed_at.strftime("%d/%m/%Y") if summary.completed_at else ""
                state = f"✔ Traitée ({summary.completed_by}, {done_on})"
                tooltip = f"Journée déclarée traitée par {summary.completed_by} le {done_on}"
            elif summary.active_ms:
                state = "En cours"
        item = QTreeWidgetItem([date_text, state, operators, active, index_text])
        item.setData(0, Qt.ItemDataRole.UserRole, str(folder))
        item.setData(1, Qt.ItemDataRole.UserRole, bool(summary and summary.completed))
        if summary is not None and summary.completed:
            item.setForeground(1, QBrush(COMPLETED_COLOR))
            item.setToolTip(1, tooltip)
        return item

    def _apply_filter(self, hide_completed: bool) -> None:
        for index in range(self.days_list.topLevelItemCount()):
            item = self.days_list.topLevelItem(index)
            item.setHidden(hide_completed and bool(item.data(1, Qt.ItemDataRole.UserRole)))
        current = self.days_list.currentItem()
        if current is None or current.isHidden():
            for index in range(self.days_list.topLevelItemCount()):
                item = self.days_list.topLevelItem(index)
                if not item.isHidden():
                    self.days_list.setCurrentItem(item)
                    break

    def _select(self, force: bool) -> None:
        item = self.days_list.currentItem()
        if item is None or item.isHidden():
            return
        self.day_selected.emit(Path(item.data(0, Qt.ItemDataRole.UserRole)), force)
        self.accept()
