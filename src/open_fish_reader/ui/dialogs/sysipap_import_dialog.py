"""Fenêtre de réglage de l'import des vidéos Sysipap (fichiers SNB)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QDateTime, QSettings, QTime
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QDateTimeEdit,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ...sysipap.snb_importer import DEFAULT_GAP_SECONDS, DEFAULT_MAX_PART_SECONDS

SETTINGS_PREFIX = "sysipap/"
SETTINGS_LAST_END = "sysipap/last_end/"  # + dossier de la station


@dataclass(frozen=True)
class SysipapImportRequest:
    snb_folder: Path
    ssm_path: Path | None
    station_folder: Path
    station_name: str
    start: datetime
    end: datetime
    counts_only: bool
    gap_seconds: float
    max_part_seconds: float
    open_station: bool


def _row(*widgets: QWidget) -> QHBoxLayout:
    row = QHBoxLayout()
    for index, widget in enumerate(widgets):
        row.addWidget(widget, stretch=1 if index == 0 else 0)
    return row


def last_end_key(station_folder: Path) -> str:
    return SETTINGS_LAST_END + str(station_folder.resolve()).replace("\\", "/").replace("/", "|")


class SysipapImportDialog(QDialog):
    """Choix des fichiers SNB, des comptages SSM, de la période et de la station créée."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Importer des vidéos Sysipap (SNB)")
        self.resize(640, 560)
        self._settings = QSettings()

        intro = QLabel(
            "Convertit les enregistrements Sysipap en station lisible par le Reader : une "
            "vidéo par séquence (coupure quand il n'y a plus d'image pendant le délai choisi), "
            "avec l'heure exacte de chaque image. Un import peut être relancé : ce qui est "
            "déjà converti n'est pas refait."
        )
        intro.setWordWrap(True)

        # Sources
        self.snb_edit = QLineEdit(self._value("snb_folder"))
        self.snb_edit.setPlaceholderText("Dossier contenant les fichiers .SNB")
        snb_browse = QPushButton("Parcourir…")
        snb_browse.clicked.connect(self._browse_snb)
        self.ssm_edit = QLineEdit(self._value("ssm_path"))
        self.ssm_edit.setPlaceholderText(
            "Facultatif : dossier des .SSM ou fichier de concaténation"
        )
        ssm_folder = QPushButton("Dossier…")
        ssm_folder.clicked.connect(self._browse_ssm_folder)
        ssm_file = QPushButton("Fichier…")
        ssm_file.clicked.connect(self._browse_ssm_file)
        sources = QGroupBox("Fichiers Sysipap")
        sources_form = QFormLayout(sources)
        sources_form.addRow("Vidéos (SNB) :", _row(self.snb_edit, snb_browse))
        sources_form.addRow("Comptages (SSM) :", _row(self.ssm_edit, ssm_folder, ssm_file))

        # Ce qu'il faut convertir
        self.period_radio = QRadioButton("Toutes les séquences de la période (usage quotidien)")
        self.counts_radio = QRadioButton(
            "Seulement les séquences qui contiennent un comptage SSM (passages connus)"
        )
        group = QButtonGroup(self)
        group.addButton(self.period_radio)
        group.addButton(self.counts_radio)
        counts_only = self._value("counts_only", "false") == "true"
        (self.counts_radio if counts_only else self.period_radio).setChecked(True)
        self.start_edit = QDateTimeEdit()
        self.end_edit = QDateTimeEdit()
        for edit in (self.start_edit, self.end_edit):
            edit.setCalendarPopup(True)
            edit.setDisplayFormat("dd/MM/yyyy HH:mm")
        now = QDateTime.currentDateTime()
        self.end_edit.setDateTime(now)
        self.start_edit.setDateTime(QDateTime(now.date(), QTime(0, 0)))
        since_last = QPushButton("Depuis le dernier import")
        since_last.setToolTip("Début = fin du dernier import vers ce dossier de station")
        since_last.clicked.connect(self._since_last_import)
        content = QGroupBox("Ce qu'il faut convertir")
        content_layout = QVBoxLayout(content)
        content_layout.addWidget(self.period_radio)
        content_layout.addWidget(self.counts_radio)
        period_form = QFormLayout()
        period_form.addRow("Du :", _row(self.start_edit, since_last))
        period_form.addRow("Au :", self.end_edit)
        content_layout.addLayout(period_form)
        hint = QLabel(
            "Avec les comptages, la période filtre l'heure saisie dans le SSM. Pour un "
            "poisson non mesuré, la séquence précédente est aussi convertie quand elle est "
            "proche (saisie faite en lecture accélérée)."
        )
        hint.setWordWrap(True)
        content_layout.addWidget(hint)

        # Station
        self.name_edit = QLineEdit(self._value("station_name"))
        self.name_edit.setPlaceholderText("Ex. Poses RG Sysipap")
        self.station_edit = QLineEdit(self._value("station_folder"))
        self.station_edit.setPlaceholderText("Dossier de la station créée (une vidéo par séquence)")
        station_browse = QPushButton("Parcourir…")
        station_browse.clicked.connect(self._browse_station)
        self.gap_spin = QDoubleSpinBox()
        self.gap_spin.setRange(0.5, 60.0)
        self.gap_spin.setSingleStep(0.5)
        self.gap_spin.setSuffix(" s")
        self.gap_spin.setValue(float(self._value("gap_seconds", str(DEFAULT_GAP_SECONDS))))
        self.gap_spin.setToolTip(
            "Une nouvelle séquence commence après ce délai sans image. 2 s convient avec une "
            "« tempo alarme » Sysipap de 2,5 à 3 s."
        )
        self.part_spin = QSpinBox()
        self.part_spin.setRange(10, 3600)
        self.part_spin.setSuffix(" s")
        self.part_spin.setValue(
            int(float(self._value("max_part_seconds", str(DEFAULT_MAX_PART_SECONDS))))
        )
        self.part_spin.setToolTip(
            "Les séquences plus longues sont découpées en parties, comme le Counter."
        )
        station = QGroupBox("Station créée")
        station_form = QFormLayout(station)
        station_form.addRow("Nom :", self.name_edit)
        station_form.addRow("Dossier :", _row(self.station_edit, station_browse))
        station_form.addRow("Nouvelle séquence après :", self.gap_spin)
        station_form.addRow("Durée maximale d'une vidéo :", self.part_spin)

        self.open_check = QCheckBox("Ouvrir la station à la fin de l'import")
        self.open_check.setChecked(self._value("open_station", "true") == "true")

        body = QWidget()
        body_layout = QVBoxLayout(body)
        body_layout.addWidget(intro)
        body_layout.addWidget(sources)
        body_layout.addWidget(content)
        body_layout.addWidget(station)
        body_layout.addWidget(self.open_check)
        body_layout.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Importer")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(scroll)
        layout.addWidget(buttons)

    # ------------------------------------------------------------------

    def _value(self, key: str, default: str = "") -> str:
        return str(self._settings.value(SETTINGS_PREFIX + key, default, str))

    def _browse_snb(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, "Dossier des fichiers SNB", self.snb_edit.text()
        )
        if folder:
            self.snb_edit.setText(folder)

    def _browse_ssm_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, "Dossier des fichiers SSM", self.ssm_edit.text()
        )
        if folder:
            self.ssm_edit.setText(folder)

    def _browse_ssm_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Fichier de comptages Sysipap",
            self.ssm_edit.text(),
            "Comptages Sysipap (*.SSM *.ssm *.txt);;Tous (*)",
        )
        if path:
            self.ssm_edit.setText(path)

    def _browse_station(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, "Dossier de la station", self.station_edit.text()
        )
        if folder:
            self.station_edit.setText(folder)

    def _since_last_import(self) -> None:
        text = self.station_edit.text().strip()
        value = self._settings.value(last_end_key(Path(text))) if text else None
        if not value:
            QMessageBox.information(
                self, "Dernier import", "Aucun import enregistré pour ce dossier de station."
            )
            return
        moment = QDateTime.fromString(str(value), "yyyy-MM-ddTHH:mm:ss")
        if moment.isValid():
            self.start_edit.setDateTime(moment)
            self.end_edit.setDateTime(QDateTime.currentDateTime())

    # ------------------------------------------------------------------

    def request(self) -> SysipapImportRequest:
        ssm = self.ssm_edit.text().strip()
        return SysipapImportRequest(
            snb_folder=Path(self.snb_edit.text().strip()),
            ssm_path=Path(ssm) if ssm else None,
            station_folder=Path(self.station_edit.text().strip()),
            station_name=self.name_edit.text().strip(),
            start=self.start_edit.dateTime().toPython(),
            end=self.end_edit.dateTime().toPython(),
            counts_only=self.counts_radio.isChecked(),
            gap_seconds=self.gap_spin.value(),
            max_part_seconds=float(self.part_spin.value()),
            open_station=self.open_check.isChecked(),
        )

    def _problem(self) -> str | None:
        request = self.request()
        if not self.snb_edit.text().strip() or not request.snb_folder.is_dir():
            return "Choisissez le dossier des fichiers SNB."
        if request.counts_only and (request.ssm_path is None or not request.ssm_path.exists()):
            return "Choisissez le dossier ou le fichier des comptages SSM."
        if request.ssm_path is not None and not request.ssm_path.exists():
            return "Le dossier ou fichier des comptages SSM est introuvable."
        if not request.station_name:
            return "Donnez un nom à la station."
        if not self.station_edit.text().strip():
            return "Choisissez le dossier de la station."
        if request.station_folder.resolve() == request.snb_folder.resolve():
            return "Le dossier de la station doit être différent de celui des SNB."
        if request.end <= request.start:
            return "La fin de la période doit être après son début."
        return None

    def accept(self) -> None:
        problem = self._problem()
        if problem:
            QMessageBox.warning(self, self.windowTitle(), problem)
            return
        request = self.request()
        values = {
            "snb_folder": str(request.snb_folder),
            "ssm_path": str(request.ssm_path or ""),
            "station_folder": str(request.station_folder),
            "station_name": request.station_name,
            "counts_only": "true" if request.counts_only else "false",
            "gap_seconds": str(request.gap_seconds),
            "max_part_seconds": str(request.max_part_seconds),
            "open_station": "true" if request.open_station else "false",
        }
        for key, value in values.items():
            self._settings.setValue(SETTINGS_PREFIX + key, value)
        super().accept()
