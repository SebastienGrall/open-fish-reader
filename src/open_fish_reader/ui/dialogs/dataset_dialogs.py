from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ...datasets.dataset_exporter import DatasetExportOptions, DatasetExportPreview
from ...datasets.dataset_format import MANIFEST_FILE

SETTINGS_EXPORT_FOLDER = "datasets/export_folder"
SETTINGS_ANNOTATOR = "datasets/annotator"
OPERATOR_KEY = "review/operator"
SETTINGS_AGGREGATION_FOLDER = "datasets/aggregation_folder"


def _folder_row(edit: QLineEdit, browse: QPushButton) -> QHBoxLayout:
    row = QHBoxLayout()
    row.addWidget(edit, stretch=1)
    row.addWidget(browse)
    return row


class DatasetExportDialog(QDialog):
    def __init__(
        self,
        station_name: str,
        preview: DatasetExportPreview,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Exporter le jeu de données d'annotation")
        self.resize(560, 320)
        self._settings = QSettings()
        self._preview = preview

        title = QLabel(f"Station : {station_name}")
        title.setStyleSheet("font-size: 15px; font-weight: 600;")

        self.folder_edit = QLineEdit(str(self._settings.value(SETTINGS_EXPORT_FOLDER, "", str)))
        browse = QPushButton("Parcourir…")
        browse.clicked.connect(self._browse)

        annotator = str(self._settings.value(SETTINGS_ANNOTATOR, "", str)) or str(
            self._settings.value(OPERATOR_KEY, "", str)
        )
        self.annotator_edit = QLineEdit(annotator)
        self.annotator_edit.setPlaceholderText(
            "Nom ou initiales, enregistré dans le jeu de données"
        )

        self.completed_only_check = QCheckBox("Séquences terminées uniquement (recommandé)")
        self.completed_only_check.setChecked(True)
        self.images_check = QCheckBox("Extraire les images annotées (PNG)")
        self.images_check.setChecked(True)
        self.videos_check = QCheckBox("Copier les vidéos des séquences exportées")
        self.videos_check.setChecked(True)
        self.videos_check.setToolTip(
            "Indispensable pour entraîner un classifieur de séquences et pour agréger "
            "sur un poste qui n'a pas accès aux vidéos sources."
        )

        self.summary_label = QLabel()
        self.summary_label.setWordWrap(True)
        self.completed_only_check.toggled.connect(self._update_summary)

        form = QFormLayout()
        form.addRow("Dossier de destination *", _folder_row(self.folder_edit, browse))
        form.addRow("Annotateur", self.annotator_edit)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Exporter")
        self.buttons.accepted.connect(self._validate_and_accept)
        self.buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(title)
        layout.addLayout(form)
        layout.addWidget(self.completed_only_check)
        layout.addWidget(self.images_check)
        layout.addWidget(self.videos_check)
        layout.addWidget(self.summary_label)
        layout.addStretch()
        layout.addWidget(self.buttons)
        self._update_summary()

    def options(self) -> DatasetExportOptions:
        return DatasetExportOptions(
            destination_parent=Path(self.folder_edit.text().strip()),
            completed_only=self.completed_only_check.isChecked(),
            include_images=self.images_check.isChecked(),
            include_videos=self.videos_check.isChecked(),
            annotator=self.annotator_edit.text().strip() or None,
        )

    def _sequence_count(self) -> int:
        count = self._preview.completed_count
        if not self.completed_only_check.isChecked():
            count += self._preview.in_progress_count
        return count

    def _update_summary(self) -> None:
        preview = self._preview
        self.summary_label.setText(
            f"{preview.completed_count} séquence(s) terminée(s), "
            f"{preview.in_progress_count} en cours, {preview.object_count} objet(s) annoté(s). "
            f"Séquences exportées : {self._sequence_count()}."
        )
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(
            self._sequence_count() > 0
        )

    def _browse(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, "Dossier de destination", self.folder_edit.text()
        )
        if folder:
            self.folder_edit.setText(folder)

    def _validate_and_accept(self) -> None:
        if not self.folder_edit.text().strip():
            QMessageBox.information(self, "Destination manquante", "Choisissez un dossier.")
            return
        self._settings.setValue(SETTINGS_EXPORT_FOLDER, self.folder_edit.text().strip())
        self._settings.setValue(SETTINGS_ANNOTATOR, self.annotator_edit.text().strip())
        self.accept()


class DatasetAggregationDialog(QDialog):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Agréger des jeux de données")
        self.resize(640, 420)
        self._settings = QSettings()

        description = QLabel(
            "Ajoutez les dossiers exportés sur les différents postes (ou des jeux déjà "
            "agrégés). Une séquence annotée différemment sur deux postes est signalée dans "
            "conflicts.csv ; la version la plus récente est conservée."
        )
        description.setWordWrap(True)

        self.source_list = QListWidget()
        add_button = QPushButton("Ajouter un dossier…")
        add_button.clicked.connect(self._add_source)
        remove_button = QPushButton("Retirer")
        remove_button.clicked.connect(self._remove_source)
        source_buttons = QHBoxLayout()
        source_buttons.addWidget(add_button)
        source_buttons.addWidget(remove_button)
        source_buttons.addStretch()

        self.destination_edit = QLineEdit()
        self.destination_edit.setPlaceholderText("Nouveau dossier, vide ou inexistant")
        browse = QPushButton("Parcourir…")
        browse.clicked.connect(self._browse_destination)

        form = QFormLayout()
        form.addRow("Destination *", _folder_row(self.destination_edit, browse))

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Agréger")
        buttons.accepted.connect(self._validate_and_accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(description)
        layout.addWidget(QLabel("Jeux de données sources"))
        layout.addWidget(self.source_list, stretch=1)
        layout.addLayout(source_buttons)
        layout.addLayout(form)
        layout.addWidget(buttons)

    def sources(self) -> list[Path]:
        return [Path(self.source_list.item(row).text()) for row in range(self.source_list.count())]

    def destination(self) -> Path:
        return Path(self.destination_edit.text().strip())

    def _start_folder(self) -> str:
        return str(self._settings.value(SETTINGS_AGGREGATION_FOLDER, "", str))

    def _add_source(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Jeu de données", self._start_folder())
        if not folder:
            return
        if not (Path(folder) / MANIFEST_FILE).is_file():
            QMessageBox.warning(
                self,
                "Dossier invalide",
                f"Ce dossier ne contient pas de {MANIFEST_FILE} : ce n'est pas un jeu de "
                "données exporté par Open Fish Reader.",
            )
            return
        existing = {str(path) for path in self.sources()}
        if folder not in existing:
            self.source_list.addItem(folder)
        self._settings.setValue(SETTINGS_AGGREGATION_FOLDER, str(Path(folder).parent))

    def _remove_source(self) -> None:
        for item in self.source_list.selectedItems():
            self.source_list.takeItem(self.source_list.row(item))

    def _browse_destination(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, "Dossier de destination", self._start_folder()
        )
        if folder:
            self.destination_edit.setText(folder)

    def _validate_and_accept(self) -> None:
        if self.source_list.count() == 0:
            QMessageBox.information(self, "Aucune source", "Ajoutez au moins un jeu de données.")
            return
        if not self.destination_edit.text().strip():
            QMessageBox.information(self, "Destination manquante", "Choisissez un dossier.")
            return
        self.accept()
