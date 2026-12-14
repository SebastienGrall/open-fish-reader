from __future__ import annotations

import csv
import math
from datetime import date
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...analysis.trace_replay import (
    FishKnowledge,
    ReplayOutcome,
    ReplaySettings,
    SequenceReplay,
)
from ...domain.size_calibration import SizeCalibration
from ...services.trace_replay_service import ReplayRun

SETTINGS_PREFIX = "analysis/replay/"

SCOPE_SEQUENCE = "sequence"
SCOPE_DAY = "day"
SCOPE_DAYS = "days"

OUTCOME_LABELS = {
    ReplayOutcome.KEPT: "Conservée",
    ReplayOutcome.DISCARDED: "Écartée",
    ReplayOutcome.NO_TRACE: "Sans trace",
}
KNOWLEDGE_LABELS = {
    FishKnowledge.FISH: "Poisson",
    FishKnowledge.NO_FISH: "Sans poisson",
    FishKnowledge.UNKNOWN: "Non dépouillée",
}


def length_equivalent(pixels: float, calibration: SizeCalibration | None) -> str:
    """Longueur en pixels exprimée en mm selon la position sur la vitre."""
    if calibration is None:
        return "pas de relation taille / pixels à cette date"
    if pixels <= 0:
        return "critère désactivé"
    values = [
        pixels * calibration.near_mm_per_pixel,
        pixels * calibration.middle_mm_per_pixel,
        pixels * calibration.far_mm_per_pixel,
    ]
    return "≈ " + " / ".join(f"{value:.0f}" for value in values) + " mm (près / milieu / loin)"


def area_equivalent(pixels: float, calibration: SizeCalibration | None) -> str:
    """Surface en pixels exprimée comme le côté d'un carré équivalent, en mm."""
    if calibration is None:
        return "pas de relation taille / pixels à cette date"
    if pixels <= 0:
        return "critère désactivé"
    side = math.sqrt(pixels)
    values = [
        side * calibration.near_mm_per_pixel,
        side * calibration.middle_mm_per_pixel,
        side * calibration.far_mm_per_pixel,
    ]
    return (
        "≈ carré de "
        + " / ".join(f"{value:.0f}" for value in values)
        + " mm de côté (près / milieu / loin)"
    )


class TraceReplaySettingsDialog(QDialog):
    """Portée et critères du rejeu de la détection."""

    def __init__(
        self,
        *,
        day_dates: list[str],
        current_day: str | None,
        current_sequence: str | None,
        calibration: SizeCalibration | None,
        calibration_date: str | None,
        fps: float,
        region_count: int = 0,
        exclusion_count: int = 0,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Rejouer la détection")
        self._settings = QSettings()
        self._calibration = calibration
        self._fps = fps if fps > 0 else 20.0
        self._day_dates = day_dates

        # Portée
        self.sequence_radio = QRadioButton(
            f"Séquence affichée ({current_sequence})" if current_sequence else "Séquence affichée"
        )
        self.day_radio = QRadioButton(
            f"Journée ouverte ({current_day})" if current_day else "Journée ouverte"
        )
        self.days_radio = QRadioButton("Plusieurs journées, du")
        self.sequence_radio.setEnabled(current_sequence is not None)
        self.day_radio.setEnabled(current_day is not None)
        self.days_radio.setEnabled(bool(day_dates))
        self.scope_group = QButtonGroup(self)
        for button in (self.sequence_radio, self.day_radio, self.days_radio):
            self.scope_group.addButton(button)
        self.from_combo = QComboBox()
        self.to_combo = QComboBox()
        for combo in (self.from_combo, self.to_combo):
            combo.addItems(day_dates)
        if day_dates:
            self.from_combo.setCurrentIndex(0)
            self.to_combo.setCurrentIndex(len(day_dates) - 1)
        days_line = QHBoxLayout()
        days_line.addWidget(self.days_radio)
        days_line.addWidget(self.from_combo)
        days_line.addWidget(QLabel("au"))
        days_line.addWidget(self.to_combo)
        days_line.addStretch()
        scope_box = QGroupBox("Séquences à analyser")
        scope_layout = QVBoxLayout(scope_box)
        scope_layout.addWidget(self.sequence_radio)
        scope_layout.addWidget(self.day_radio)
        scope_layout.addLayout(days_line)
        indexed_note = QLabel("Seules les journées déjà indexées sont proposées.")
        indexed_note.setStyleSheet("color: gray;")
        scope_layout.addWidget(indexed_note)
        preferred = self.day_radio if current_day else self.days_radio
        (preferred if preferred.isEnabled() else self.days_radio).setChecked(True)

        # Critères
        self.min_area = self._spin(0, 1_000_000, "min_area", 0)
        self.max_area = self._spin(0, 10_000_000, "max_area", 0)
        self.min_width = self._spin(0, 10_000, "min_width", 0)
        self.min_height = self._spin(0, 10_000, "min_height", 0)
        self.min_fill = self._spin(0, 100, "min_fill_percent", 0)
        self.min_fill.setSuffix(" %")
        self.max_elongation = QDoubleSpinBox()
        self.max_elongation.setRange(0, 50)
        self.max_elongation.setDecimals(1)
        self.max_elongation.setSingleStep(0.5)
        self.max_elongation.setSpecialValueText("sans limite")
        self.max_elongation.setValue(
            float(self._settings.value(f"{SETTINGS_PREFIX}max_elongation", 0))
        )
        self.min_frames = self._spin(1, 10_000, "min_consecutive_frames", 1)
        for spin in (self.min_area, self.max_area, self.min_width, self.min_height):
            spin.setSuffix(" px")
        self.max_area.setSpecialValueText("sans limite")

        self.min_area_hint = self._hint()
        self.max_area_hint = self._hint()
        self.min_width_hint = self._hint()
        self.min_height_hint = self._hint()
        self.min_frames_hint = self._hint()
        for spin in (
            self.min_area,
            self.max_area,
            self.min_width,
            self.min_height,
            self.min_frames,
        ):
            spin.valueChanged.connect(self._update_hints)

        criteria_box = QGroupBox("Zones retenues (une zone doit passer tous les critères)")
        form = QFormLayout(criteria_box)
        form.addRow("Surface minimale", self._with_hint(self.min_area, self.min_area_hint))
        form.addRow("Surface maximale", self._with_hint(self.max_area, self.max_area_hint))
        form.addRow("Largeur minimale", self._with_hint(self.min_width, self.min_width_hint))
        form.addRow("Hauteur minimale", self._with_hint(self.min_height, self.min_height_hint))
        form.addRow(
            "Compacité minimale",
            self._with_hint(self.min_fill, self._hint("part du rectangle occupée par l'objet")),
        )
        form.addRow(
            "Allongement maximal",
            self._with_hint(self.max_elongation, self._hint("grand côté ÷ petit côté")),
        )
        # Zones de l'image (Configuration)
        self.region_check = QCheckBox(
            f"Ignorer les objets hors de la zone utile ({region_count} période(s) définie(s))"
        )
        self.exclusion_check = QCheckBox(
            f"Ignorer les objets dans les zones d'exclusion ({exclusion_count} zone(s) définie(s))"
        )
        for check, key, count in (
            (self.region_check, "use_region_of_interest", region_count),
            (self.exclusion_check, "use_exclusions", exclusion_count),
        ):
            check.setEnabled(count > 0)
            check.setChecked(
                count > 0
                and str(self._settings.value(f"{SETTINGS_PREFIX}{key}", "true")).lower() == "true"
            )
        zones_box = QGroupBox("Zones de l'image")
        zones_layout = QVBoxLayout(zones_box)
        zones_layout.addWidget(self.region_check)
        zones_layout.addWidget(self.exclusion_check)
        zones_note = self._hint(
            "Zones en vigueur au début de chaque séquence, appliquées au centre des objets. "
            "À définir dans Configuration > Zone utile de l'image / Zones d'exclusion."
        )
        zones_note.setWordWrap(True)
        zones_layout.addWidget(zones_note)

        trigger_box = QGroupBox("Déclenchement")
        trigger_form = QFormLayout(trigger_box)
        trigger_form.addRow(
            "Images consécutives avec une zone retenue",
            self._with_hint(self.min_frames, self.min_frames_hint),
        )

        calibration_text = (
            f"Équivalences en mm d'après la relation taille / pixels en vigueur le "
            f"{calibration_date}."
            if calibration
            else f"Aucune relation taille / pixels le {calibration_date or '-'} : équivalences "
            "en mm indisponibles (Configuration > Relations taille / pixels)."
        )
        notes = QLabel(
            f"{calibration_text}\n"
            "Le rejeu repart des zones enregistrées par le Counter (traces .motion.json, "
            "Counter 1.2.0 et plus) : elles ont déjà passé ses filtres, l'analyse ne peut "
            "donc que durcir la détection. Les séquences sans trace ne sont pas analysées."
        )
        notes.setWordWrap(True)
        notes.setStyleSheet("color: gray;")

        buttons = QDialogButtonBox()
        run_button = buttons.addButton("Lancer l'analyse", QDialogButtonBox.ButtonRole.AcceptRole)
        run_button.setDefault(True)
        buttons.addButton(QDialogButtonBox.StandardButton.Cancel)
        reset_button = buttons.addButton(
            "Réinitialiser les critères", QDialogButtonBox.ButtonRole.ResetRole
        )
        reset_button.clicked.connect(self._reset_criteria)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.addWidget(scope_box)
        content_layout.addWidget(criteria_box)
        content_layout.addWidget(zones_box)
        content_layout.addWidget(trigger_box)
        content_layout.addWidget(notes)
        content_layout.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(content)
        layout = QVBoxLayout(self)
        layout.addWidget(scroll)
        layout.addWidget(buttons)
        self.resize(720, 760)
        self._update_hints()

    # ------------------------------------------------------------------

    def scope(self) -> str:
        if self.sequence_radio.isChecked():
            return SCOPE_SEQUENCE
        if self.day_radio.isChecked():
            return SCOPE_DAY
        return SCOPE_DAYS

    def selected_days(self) -> list[str]:
        start, end = sorted((self.from_combo.currentText(), self.to_combo.currentText()))
        return [day for day in self._day_dates if start <= day <= end]

    def use_region(self) -> bool:
        return self.region_check.isEnabled() and self.region_check.isChecked()

    def use_exclusions(self) -> bool:
        return self.exclusion_check.isEnabled() and self.exclusion_check.isChecked()

    def replay_settings(self) -> ReplaySettings:
        return ReplaySettings(
            min_area=self.min_area.value(),
            max_area=self.max_area.value() or None,
            min_width=self.min_width.value(),
            min_height=self.min_height.value(),
            min_fill_ratio=self.min_fill.value() / 100,
            max_elongation=self.max_elongation.value() or None,
            min_consecutive_frames=self.min_frames.value(),
        )

    # ------------------------------------------------------------------

    def _spin(self, minimum: int, maximum: int, key: str, default: int) -> QSpinBox:
        spin = QSpinBox()
        spin.setRange(minimum, maximum)
        spin.setValue(int(self._settings.value(f"{SETTINGS_PREFIX}{key}", default)))
        spin.setProperty("settings_key", key)
        spin.setProperty("default_value", default)
        return spin

    @staticmethod
    def _hint(text: str = "") -> QLabel:
        label = QLabel(text)
        label.setStyleSheet("color: gray;")
        return label

    @staticmethod
    def _with_hint(field: QWidget, hint: QLabel) -> QWidget:
        container = QWidget()
        line = QHBoxLayout(container)
        line.setContentsMargins(0, 0, 0, 0)
        line.addWidget(field)
        line.addWidget(hint, stretch=1)
        return container

    def _update_hints(self, *_args) -> None:
        self.min_area_hint.setText(area_equivalent(self.min_area.value(), self._calibration))
        self.max_area_hint.setText(area_equivalent(self.max_area.value(), self._calibration))
        self.min_width_hint.setText(length_equivalent(self.min_width.value(), self._calibration))
        self.min_height_hint.setText(length_equivalent(self.min_height.value(), self._calibration))
        seconds = self.min_frames.value() / self._fps
        self.min_frames_hint.setText(f"≈ {seconds:.2f} s à {self._fps:.0f} images/s")

    def _reset_criteria(self) -> None:
        for spin in (
            self.min_area,
            self.max_area,
            self.min_width,
            self.min_height,
            self.min_fill,
            self.min_frames,
        ):
            spin.setValue(int(spin.property("default_value")))
        self.max_elongation.setValue(0)

    def _accept(self) -> None:
        try:
            self.replay_settings()
        except ValueError as error:
            QMessageBox.warning(self, "Critères invalides", str(error))
            return
        if self.scope() == SCOPE_DAYS and not self.selected_days():
            QMessageBox.warning(self, "Aucune journée", "Choisissez au moins une journée.")
            return
        for spin in (
            self.min_area,
            self.max_area,
            self.min_width,
            self.min_height,
            self.min_fill,
            self.min_frames,
        ):
            self._settings.setValue(
                f"{SETTINGS_PREFIX}{spin.property('settings_key')}", spin.value()
            )
        self._settings.setValue(f"{SETTINGS_PREFIX}max_elongation", self.max_elongation.value())
        for check, key in (
            (self.region_check, "use_region_of_interest"),
            (self.exclusion_check, "use_exclusions"),
        ):
            if check.isEnabled():
                self._settings.setValue(
                    f"{SETTINGS_PREFIX}{key}", "true" if check.isChecked() else "false"
                )
        self.accept()


def describe_settings(settings: ReplaySettings) -> str:
    parts = []
    if settings.min_area:
        parts.append(f"surface ≥ {settings.min_area:.0f} px")
    if settings.max_area:
        parts.append(f"surface ≤ {settings.max_area:.0f} px")
    if settings.min_width:
        parts.append(f"largeur ≥ {settings.min_width:.0f} px")
    if settings.min_height:
        parts.append(f"hauteur ≥ {settings.min_height:.0f} px")
    if settings.min_fill_ratio:
        parts.append(f"compacité ≥ {settings.min_fill_ratio:.0%}")
    if settings.max_elongation:
        parts.append(f"allongement ≤ {settings.max_elongation:.1f}")
    parts.append(f"{settings.min_consecutive_frames} image(s) consécutive(s)")
    return ", ".join(parts)


def describe_run(run: ReplayRun) -> str:
    """Critères de l'analyse, zones de l'image comprises."""
    zones = []
    if run.use_region:
        zones.append("zone utile")
    if run.use_exclusions:
        zones.append("zones d'exclusion")
    text = describe_settings(run.settings)
    return f"{text}, {' + '.join(zones)}" if zones else text


RESULT_FILTERS = {
    "lost": "Écartées alors qu'un poisson est connu (pertes)",
    "discarded": "Écartées",
    "kept": "Conservées",
    "no_trace": "Sans trace",
    "all": "Toutes",
}

CSV_FIELDS = (
    "journee",
    "heure",
    "evenement",
    "resultat",
    "depouillement",
    "plus_longue_serie_images",
    "zones_retenues",
    "zones_enregistrees",
    "rejets",
)


class TraceReplayResultsDialog(QDialog):
    """Bilan d'une analyse et liste des séquences."""

    # Journée, identifiant d'événement : ouvrir la séquence.
    sequence_requested = Signal(str, int)
    # Demande d'afficher les séquences écartées dans la liste de gauche.
    show_discarded_requested = Signal()

    def __init__(self, run: ReplayRun, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._run = run
        self.setWindowTitle("Bilan de l'analyse")
        summary = run.summary
        days = run.day_dates
        period = days[0] if len(days) == 1 else f"{days[0]} au {days[-1]}" if days else "-"

        lines = [
            f"<b>Période :</b> {period} — <b>critères :</b> {describe_run(run)}",
            (
                f"<b>{summary.total}</b> séquence(s), dont <b>{summary.analysed}</b> analysée(s) "
                f"({summary.no_trace} sans trace de détection)."
            ),
            (
                f"Écartées : <b>{summary.discarded}</b> ({summary.discarded_percent:.0f} % des "
                f"analysées) — conservées : <b>{summary.kept}</b>."
            ),
            (
                f"Parmi les écartées : <b>{summary.no_fish_discarded}</b> déjà vues sans poisson "
                f"(sur {summary.no_fish_analysed}), {summary.unknown_discarded} non dépouillée(s)."
            ),
        ]
        if summary.fish_analysed:
            color = "#d70015" if summary.fish_lost else "#248a3d"
            lines.append(
                f"<span style='color:{color}'><b>Poissons perdus : {summary.fish_lost}</b> sur "
                f"{summary.fish_analysed} séquence(s) avec poisson connu "
                f"({summary.fish_lost_percent:.0f} %).</span>"
            )
        else:
            lines.append(
                "Aucune séquence avec poisson connu parmi les analysées : pertes non mesurables."
            )
        if run.unreadable_traces:
            lines.append(
                f"{run.unreadable_traces} trace(s) illisible(s) ignorée(s) (voir le journal)."
            )
        summary_label = QLabel("<br>".join(lines))
        summary_label.setWordWrap(True)
        summary_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        self.filter_combo = QComboBox()
        for code, label in RESULT_FILTERS.items():
            self.filter_combo.addItem(label, code)
        self.filter_combo.setCurrentIndex(
            self.filter_combo.findData("lost" if summary.fish_lost else "discarded")
        )
        self.filter_combo.currentIndexChanged.connect(self._refresh)

        self.table = QTableWidget()
        self.table.setColumnCount(8)
        self.table.setHorizontalHeaderLabels(
            (
                "Journée",
                "Heure",
                "Événement",
                "Résultat",
                "Dépouillement",
                "Plus longue série",
                "Zones retenues / enregistrées",
                "Rejets",
            )
        )
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setSortingEnabled(True)
        self.table.cellDoubleClicked.connect(self._open_row)
        self.count_label = QLabel()

        show_button = QPushButton("Filtrer la liste : écartées")
        show_button.setToolTip(
            "Affiche dans la liste de gauche les séquences écartées de la journée ouverte"
        )
        show_button.clicked.connect(self.show_discarded_requested)
        export_button = QPushButton("Exporter CSV…")
        export_button.clicked.connect(self._export_csv)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        buttons.addButton(show_button, QDialogButtonBox.ButtonRole.ActionRole)
        buttons.addButton(export_button, QDialogButtonBox.ButtonRole.ActionRole)

        filter_line = QHBoxLayout()
        filter_line.addWidget(QLabel("Afficher"))
        filter_line.addWidget(self.filter_combo)
        filter_line.addStretch()
        filter_line.addWidget(self.count_label)
        hint = QLabel("Double-clic sur une séquence de la journée ouverte pour l'afficher.")
        hint.setStyleSheet("color: gray;")

        layout = QVBoxLayout(self)
        layout.addWidget(summary_label)
        layout.addLayout(filter_line)
        layout.addWidget(self.table, stretch=1)
        layout.addWidget(hint)
        layout.addWidget(buttons)
        self.resize(940, 600)
        self._refresh()

    def visible_results(self) -> list[SequenceReplay]:
        code = self.filter_combo.currentData()
        results = self._run.results
        if code == "lost":
            return [
                item
                for item in results
                if item.outcome is ReplayOutcome.DISCARDED and item.knowledge is FishKnowledge.FISH
            ]
        if code == "all":
            return list(results)
        return [item for item in results if item.outcome.value == code]

    def _refresh(self, *_args) -> None:
        results = self.visible_results()
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(results))
        for row, item in enumerate(results):
            values = (
                item.day_date,
                item.start_time[11:19],
                item.source_event_id,
                OUTCOME_LABELS[item.outcome],
                KNOWLEDGE_LABELS[item.knowledge],
                item.longest_run,
                f"{item.kept_blobs} / {item.original_blobs}",
                _rejections_text(item),
            )
            for column, value in enumerate(values):
                cell = QTableWidgetItem()
                cell.setData(Qt.ItemDataRole.DisplayRole, value)
                if column == 0:
                    cell.setData(Qt.ItemDataRole.UserRole, item.event_id)
                self.table.setItem(row, column, cell)
        self.table.setSortingEnabled(True)
        self.count_label.setText(f"{len(results)} séquence(s)")

    def _open_row(self, row: int, _column: int) -> None:
        cell = self.table.item(row, 0)
        if cell is not None:
            self.sequence_requested.emit(cell.text(), int(cell.data(Qt.ItemDataRole.UserRole)))

    def _export_csv(self) -> None:
        default_name = f"analyse_detection_{date.today():%Y-%m-%d}.csv"
        selected, _filter = QFileDialog.getSaveFileName(
            self, "Exporter le bilan de l'analyse", default_name, "Fichiers CSV (*.csv)"
        )
        if not selected:
            return
        path = Path(selected)
        if path.suffix.lower() != ".csv":
            path = path.with_suffix(".csv")
        try:
            write_results_csv(path, self._run)
        except OSError as error:
            QMessageBox.critical(self, "Export impossible", str(error))
            return
        QMessageBox.information(self, "Export terminé", str(path))


def _rejections_text(item: SequenceReplay) -> str:
    return ", ".join(f"{reason} {count}" for reason, count in sorted(item.rejections.items()))


def write_results_csv(path: Path, run: ReplayRun) -> int:
    """Une ligne par séquence ; critères rappelés dans la colonne « criteres »."""
    criteria = describe_run(run)
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=(*CSV_FIELDS, "criteres"), delimiter=";")
        writer.writeheader()
        for item in run.results:
            writer.writerow(
                {
                    "journee": item.day_date,
                    "heure": item.start_time[11:19],
                    "evenement": item.source_event_id,
                    "resultat": OUTCOME_LABELS[item.outcome],
                    "depouillement": KNOWLEDGE_LABELS[item.knowledge],
                    "plus_longue_serie_images": item.longest_run,
                    "zones_retenues": item.kept_blobs,
                    "zones_enregistrees": item.original_blobs,
                    "rejets": _rejections_text(item),
                    "criteres": criteria,
                }
            )
    return len(run.results)
