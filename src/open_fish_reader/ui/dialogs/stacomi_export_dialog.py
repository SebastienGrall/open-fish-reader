"""Fenêtre d'export des passages vers une base STACOMI (contrôle des migrations).

Connexion à la base, choix du dispositif de comptage et de la période,
aperçu des opérations et lots, puis écriture en une transaction. La fenêtre
liste aussi les passages modifiés ou supprimés dans le Reader après leur
export, à reporter à la main dans STACOMI. Le mot de passe n'est pas mémorisé.
"""

from __future__ import annotations

import contextlib
from datetime import date, datetime, time, timedelta
from pathlib import Path

from PySide6.QtCore import QDate, QSettings, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...services.device_period_service import DevicePeriodService
from ...services.stacomi_export_service import PreparedExport, StacomiExportService
from ...stacomi import database as stacomi_db
from ...stacomi.database import CountingDevice, StacomiSettings
from ...stacomi.plan import length_summary, missing_taxon_fields
from ...stacomi.size_check import DISTANCE_LABELS, SizeCheck

DATABASE_ERRORS = stacomi_db.database_errors()

SETTINGS_PREFIX = "stacomi/"
CHANGE_LABELS = {"modified": "Modifié", "deleted": "Supprimé"}


def _local(day: date) -> datetime:
    return datetime.combine(day, time()).astimezone()


class StacomiExportDialog(QDialog):
    def __init__(
        self,
        database_path: Path,
        station_id: int,
        station_name: str,
        operator: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Export vers la base STACOMI – {station_name}")
        self.resize(760, 720)
        self.database_path = database_path
        self.station_id = station_id
        self.operator = operator
        self.service = StacomiExportService()
        self.period_service = DevicePeriodService()
        self._settings = QSettings()
        self._station_key = Path(database_path).stem
        self._connection = None
        self._connected_settings: StacomiSettings | None = None
        self._devices: list[CountingDevice] = []
        self._prepared: PreparedExport | None = None

        layout = QVBoxLayout(self)
        layout.addWidget(self._connection_group())
        layout.addWidget(self._export_group(), stretch=1)
        layout.addWidget(self._changes_group())
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._reload_changes()
        self._update_buttons()

    # Construction -----------------------------------------------------------

    def _value(self, key: str, default: str = "") -> str:
        return str(self._settings.value(SETTINGS_PREFIX + key, default) or default)

    def _memory_key(self, settings: StacomiSettings, name: str) -> str:
        """Choix du dernier export de cette station vers cette base (schéma,
        dispositif, organisme)."""
        target = f"{settings.host}_{settings.port}_{settings.dbname}"
        target = "".join(char if char.isalnum() or char in "-_." else "_" for char in target)
        return f"memory/{self._station_key}/{target}/{name}"

    def _connection_group(self) -> QGroupBox:
        group = QGroupBox("Base STACOMI")
        form = QFormLayout(group)
        self.host_edit = QLineEdit(self._value("host", "localhost"))
        self.port_spin = QSpinBox()
        self.port_spin.setRange(1, 65535)
        self.port_spin.setValue(int(self._value("port", "5432")))
        self.dbname_edit = QLineEdit(self._value("dbname", "bd_contmig_nat"))
        self.user_edit = QLineEdit(self._value("user", "postgres"))
        self.password_edit = QLineEdit()
        self.password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.password_edit.setPlaceholderText("non mémorisé")
        self.connect_button = QPushButton("Se connecter")
        self.connect_button.clicked.connect(self._connect)
        address = QHBoxLayout()
        address.addWidget(self.host_edit, stretch=1)
        address.addWidget(QLabel("port"))
        address.addWidget(self.port_spin)
        form.addRow("Serveur", address)
        form.addRow("Base", self.dbname_edit)
        form.addRow("Utilisateur", self.user_edit)
        password = QHBoxLayout()
        password.addWidget(self.password_edit, stretch=1)
        password.addWidget(self.connect_button)
        form.addRow("Mot de passe", password)
        self.connection_status = QLabel()
        self.connection_status.setWordWrap(True)
        form.addRow("État", self.connection_status)
        self._set_connection_status(None)
        self.schema_combo = QComboBox()
        self.schema_combo.setPlaceholderText("choisir le schéma…")
        self.schema_combo.currentTextChanged.connect(self._schema_changed)
        form.addRow("Schéma (organisme)", self.schema_combo)
        self.device_combo = QComboBox()
        self.device_combo.setPlaceholderText("choisir le dispositif…")
        self.device_combo.currentIndexChanged.connect(self._device_changed)
        form.addRow("Dispositif de comptage", self.device_combo)
        return group

    def _export_group(self) -> QGroupBox:
        group = QGroupBox("Passages à exporter")
        layout = QVBoxLayout(group)
        form = QFormLayout()
        today = QDate.currentDate()
        self.start_edit = QDateEdit(today.addDays(-7))
        self.end_edit = QDateEdit(today)
        last_end = self._value(f"last_end/{self._station_key}")
        if last_end:
            self.start_edit.setDate(QDate.fromString(last_end, Qt.DateFormat.ISODate))
        for edit in (self.start_edit, self.end_edit):
            edit.setCalendarPopup(True)
            edit.setDisplayFormat("dd/MM/yyyy")
            edit.dateChanged.connect(self._invalidate)
        period = QHBoxLayout()
        period.addWidget(QLabel("du"))
        period.addWidget(self.start_edit)
        period.addWidget(QLabel("au"))
        period.addWidget(self.end_edit)
        period.addWidget(QLabel("(inclus)"))
        period.addStretch(1)
        form.addRow("Période", period)
        self.organisme_edit = QLineEdit()
        self.organisme_edit.setPlaceholderText("ope_organisme (ex. Seinormigr)")
        form.addRow("Organisme", self.organisme_edit)
        form.addRow("Opérateur", QLabel(self.operator or "(non renseigné)"))
        layout.addLayout(form)
        self.summary = QPlainTextEdit()
        self.summary.setReadOnly(True)
        self.summary.setPlaceholderText(
            "Connectez-vous, choisissez le dispositif et la période, puis « Préparer »."
        )
        layout.addWidget(self.summary, stretch=1)
        actions = QHBoxLayout()
        actions.addStretch(1)
        self.prepare_button = QPushButton("Préparer")
        self.prepare_button.clicked.connect(self._prepare)
        self.export_button = QPushButton("Exporter dans STACOMI")
        self.export_button.clicked.connect(self._export)
        actions.addWidget(self.prepare_button)
        actions.addWidget(self.export_button)
        layout.addLayout(actions)
        return group

    def _changes_group(self) -> QGroupBox:
        group = QGroupBox("Passages et périodes modifiés ou supprimés après leur export")
        layout = QVBoxLayout(group)
        self.changes_table = QTableWidget(0, 6)
        self.changes_table.setHorizontalHeaderLabels(
            ["Changement", "Le", "Opération", "Lot", "Base", "Élément"]
        )
        self.changes_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.changes_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.changes_table.setMaximumHeight(160)
        layout.addWidget(self.changes_table)
        row = QHBoxLayout()
        row.addWidget(
            QLabel("À reporter à la main dans STACOMI, puis marquer comme reporté."), stretch=1
        )
        self.acknowledge_button = QPushButton("Marquer comme reporté")
        self.acknowledge_button.clicked.connect(self._acknowledge)
        row.addWidget(self.acknowledge_button)
        layout.addLayout(row)
        return group

    # Connexion --------------------------------------------------------------

    def _connect(self) -> None:
        self._close_connection()
        settings = self._settings_from_form(schema="")
        try:
            self._connection = stacomi_db.connect(settings)
            schemas = stacomi_db.list_schemas(self._connection)
        except DATABASE_ERRORS as error:  # pilote absent, serveur injoignable, mot de passe…
            self._close_connection()
            self._set_connection_status(False)
            QMessageBox.critical(self, "Connexion impossible", str(error))
            return
        self._set_connection_status(
            True,
            f"{settings.dbname} sur {settings.host}:{settings.port} ({len(schemas)} schéma(s))",
        )
        for key, value in (
            ("host", settings.host),
            ("port", str(settings.port)),
            ("dbname", settings.dbname),
            ("user", settings.user),
        ):
            self._settings.setValue(SETTINGS_PREFIX + key, value)
        self.schema_combo.blockSignals(True)
        self.schema_combo.clear()
        self.schema_combo.addItems(schemas)
        # Pas de choix automatique : seulement celui du dernier export de cette station vers cette base.
        self.schema_combo.setCurrentIndex(-1)
        remembered = self._value(self._memory_key(settings, "schema"))
        if remembered in schemas:
            self.schema_combo.setCurrentText(remembered)
            organisme = self._value(self._memory_key(settings, "organisme"))
            if organisme and not self.organisme_edit.text().strip():
                self.organisme_edit.setText(organisme)
        self.schema_combo.blockSignals(False)
        self._schema_changed(self.schema_combo.currentText())

    def _set_connection_status(self, connected: bool | None, detail: str = "") -> None:
        """None : pas encore connecté ; True : connexion établie ; False : échec."""
        if connected is None:
            text, color = "Non connecté", "#7f8c8d"
        elif connected:
            text, color = f"✔ Connecté à {detail}", "#1e8449"
        else:
            text = "✖ Connexion impossible : vérifiez le serveur, la base, l'utilisateur et le mot de passe."
            color = "#c0392b"
        self.connection_status.setText(text)
        self.connection_status.setStyleSheet(f"color: {color}; font-weight: bold;")

    def _schema_changed(self, schema: str) -> None:
        self._connected_settings = self._settings_from_form(schema=schema)
        self._devices = []
        self.device_combo.blockSignals(True)
        self.device_combo.clear()
        if self._connection is not None and schema:
            try:
                self._devices = stacomi_db.list_counting_devices(self._connection, schema)
            except DATABASE_ERRORS as error:
                QMessageBox.critical(self, "Lecture des dispositifs impossible", str(error))
            for device in self._devices:
                self.device_combo.addItem(device.label, device.identifiant)
            self.device_combo.setCurrentIndex(-1)
            remembered = ""
            memory = self._value(self._memory_key(self._connected_settings, "schema"))
            if memory == schema:  # dispositif mémorisé pour ce schéma seulement
                remembered = self._value(self._memory_key(self._connected_settings, "device"))
            index = self.device_combo.findData(int(remembered)) if remembered.isdigit() else -1
            if index >= 0:
                self.device_combo.setCurrentIndex(index)
        self.device_combo.blockSignals(False)
        self._device_changed()

    def _device_changed(self, *_args) -> None:
        """Organisme proposé d'après le dispositif choisi, s'il n'est pas renseigné."""
        device = self._device()
        if device is not None and not self.organisme_edit.text().strip():
            self.organisme_edit.setText(device.org_code)
        self._invalidate()

    def _settings_from_form(self, schema: str) -> StacomiSettings:
        return StacomiSettings(
            host=self.host_edit.text().strip() or "localhost",
            port=self.port_spin.value(),
            dbname=self.dbname_edit.text().strip(),
            user=self.user_edit.text().strip(),
            password=self.password_edit.text(),
            schema=schema,
        )

    def _device(self) -> CountingDevice | None:
        identifiant = self.device_combo.currentData()
        return next((item for item in self._devices if item.identifiant == identifiant), None)

    def _close_connection(self) -> None:
        if self._connection is not None:
            with contextlib.suppress(*DATABASE_ERRORS):
                self._connection.close()
        self._connection = None

    def done(self, result: int) -> None:
        self._close_connection()
        super().done(result)

    # Préparation et export -------------------------------------------------

    def _period(self) -> tuple[datetime, datetime]:
        start = self.start_edit.date().toPython()
        end = self.end_edit.date().toPython()
        return _local(start), _local(end + timedelta(days=1))

    def _invalidate(self, *_args) -> None:
        self._prepared = None
        self._update_buttons()

    def _update_buttons(self) -> None:
        ready = self._connection is not None and self._device() is not None
        self.prepare_button.setEnabled(ready)
        prepared = self._prepared
        self.export_button.setEnabled(
            ready and prepared is not None and not prepared.missing_references and prepared.has_work
        )

    def _prepare(self) -> None:
        device = self._device()
        settings = self._connected_settings
        if device is None or settings is None or self._connection is None:
            return
        start, end = self._period()
        if end <= start:
            QMessageBox.warning(self, "Période invalide", "La fin précède le début.")
            return
        try:
            self._prepared = self.service.prepare(
                self.database_path,
                self.station_id,
                start,
                end,
                settings,
                device,
                self._connection,
            )
        except DATABASE_ERRORS as error:
            self._prepared = None
            QMessageBox.critical(self, "Préparation impossible", str(error))
            self._update_buttons()
            return
        self.summary.setPlainText(self._summary_text(self._prepared, device))
        self._update_buttons()

    @staticmethod
    def _summary_text(prepared: PreparedExport, device: CountingDevice) -> str:
        plan = prepared.plan
        operations = prepared.exportable_operations
        lots = sum(len(op.lots) + sum(len(lot.sub_lots) for lot in op.lots) for op in operations)
        lines = [
            f"Dispositif : {device.label}",
            (
                f"Passages à exporter : {sum(len(op.passage_uuids) for op in operations)}"
                f" (déjà exportés sur la période : {prepared.already_exported})"
            ),
            (
                f"Opérations : {len(operations)}, dont {len(prepared.reuse)} déjà créées par le Reader"
                f" et complétées ; lots et sous-lots : {lots}"
            ),
        ]
        lengths = length_summary(prepared.exportable_passages)
        if lengths:
            lines.append("\nTailles mesurées (mm) :")
            lines += [
                f"   {item.tax_code} ({item.common_name}) : {item.measured} mesuré(s), "
                f"min {item.minimum}, max {item.maximum}"
                for item in lengths
            ]
        lines += _size_lines(prepared.size_check)
        if plan.needs_review:
            lines.append(
                f"\n⚠ {len(plan.needs_review)} passage(s) « à revoir » : ils seront exportés "
                "avec la mention « À REVOIR » dans le commentaire du lot."
            )
        if plan.unmapped:
            lines.append(
                f"\n⚠ {len(plan.unmapped)} passage(s) non exportés : taxon incomplet dans la "
                "liste des taxons (Configuration > Liste des taxons) :"
            )
            taxa = {}
            for item in plan.unmapped:
                key = (item.tax_code, item.common_name)
                count, missing = taxa.get(key, (0, missing_taxon_fields(item)))
                taxa[key] = (count + 1, missing)
            lines += [
                f"   {tax} ({name}) : {' et '.join(missing)} manquant ; {count} passage(s)"
                for (tax, name), (count, missing) in sorted(taxa.items())
            ]
        if prepared.missing_references:
            lines.append(
                "\n✖ Codes absents des référentiels STACOMI (export impossible) : "
                + ", ".join(prepared.missing_references)
            )
        if prepared.conflicts:
            lines.append(
                f"\n⚠ {prepared.conflict_passages} passage(s) non exportés : une autre opération "
                "du dispositif couvre déjà la même seconde :"
            )
            for start, ope_ids in sorted(prepared.conflicts.items())[:30]:
                ids = ", ".join(str(item) for item in ope_ids)
                lines.append(f"   {start:%d/%m/%Y %H:%M:%S} → opération(s) {ids}")
            if len(prepared.conflicts) > 30:
                lines.append(f"   … et {len(prepared.conflicts) - 30} autre(s)")
        lines += _period_lines(prepared)
        if not prepared.has_work:
            lines.append("\nRien à exporter.")
        return "\n".join(lines)

    def _export(self) -> None:
        prepared = self._prepared
        device = self._device()
        settings = self._connected_settings
        if prepared is None or device is None or settings is None or self._connection is None:
            return
        operations = prepared.exportable_operations
        unmapped = len(prepared.plan.unmapped)
        if unmapped and (
            QMessageBox.warning(
                self,
                "Taxons incomplets",
                f"{unmapped} passage(s) ont un taxon sans code Sandre ou sans stade dans la "
                "liste des taxons : ils ne seront pas exportés.\n\nExporter les autres ?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            != QMessageBox.StandardButton.Yes
        ):
            return
        review = len(prepared.plan.needs_review)
        if review and (
            QMessageBox.warning(
                self,
                "Passages à revoir",
                f"{review} passage(s) sont marqués « à revoir ». Ils seront exportés avec la "
                "mention « À REVOIR » dans le commentaire du lot.\n\nContinuer ?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            != QMessageBox.StandardButton.Yes
        ):
            return
        if (
            QMessageBox.question(
                self,
                "Exporter dans STACOMI",
                f"Écrire {len(operations)} opération(s) et "
                f"{len(prepared.exportable_periods)} période(s) d'arrêt pour le dispositif "
                f"{device.code} dans {settings.label} ?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            != QMessageBox.StandardButton.Yes
        ):
            return
        size_choice = None
        check = prepared.size_check
        if check is not None and not check.identical:
            size_choice = self._ask_size_choice(check)
            if size_choice is None:
                return
        fill_gaps = False
        if prepared.has_period_gaps:
            fill_gaps = self._ask_fill_gaps(prepared)
            if fill_gaps is None:
                return
        organisme = self.organisme_edit.text().strip()
        try:
            outcome = self.service.export(
                self.database_path,
                prepared,
                settings,
                device,
                self._connection,
                operator=self.operator,
                organisme=organisme,
                size_choice=size_choice,
                fill_gaps=fill_gaps,
            )
        except DATABASE_ERRORS as error:
            QMessageBox.critical(
                self,
                "Export impossible",
                f"Rien n'a été écrit dans la base STACOMI.\n\n{error}",
            )
            self._invalidate()
            return
        for name, value in (
            ("schema", settings.schema),
            ("device", str(device.identifiant)),
            ("organisme", organisme),
        ):
            self._settings.setValue(SETTINGS_PREFIX + self._memory_key(settings, name), value)
        self._settings.setValue(
            f"{SETTINGS_PREFIX}last_end/{self._station_key}",
            self.end_edit.date().toString(Qt.DateFormat.ISODate),
        )
        QMessageBox.information(
            self,
            "Export terminé",
            f"{outcome.passages} passage(s) exporté(s) : {outcome.operations_created} "
            f"opération(s) créée(s), {outcome.operations_completed} complétée(s), "
            f"{outcome.lots} lot(s) ; {outcome.periods} période(s) d'arrêt.",
        )
        self._prepare()

    def _ask_fill_gaps(self, prepared: PreparedExport) -> bool | None:
        """Arrêt dans un trou des périodes STACOMI : le raccrocher ? None = annuler."""
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("Périodes de fonctionnement incomplètes")
        lines = []
        for item in prepared.exportable_periods:
            if item.has_gap:
                lines.append(f"{item.period.label} → {item.dis_code} :")
                lines += [f"   {change.describe()}" for change in item.filled.changes]
        box.setText(
            "Rien n'est saisi dans STACOMI juste avant ou juste après certaines périodes "
            "d'arrêt. Les raccrocher aux périodes connues ?"
        )
        box.setInformativeText(
            "Raccrocher : la période normale précédente est prolongée jusqu'à l'arrêt et le "
            "fonctionnement normal reprend après, jusqu'à la période suivante ou la fin de "
            "l'export.\nArrêt seul : seules les périodes d'arrêt sont ajoutées."
        )
        box.setDetailedText("\n".join(lines))
        join = box.addButton("Raccrocher", QMessageBox.ButtonRole.AcceptRole)
        alone = box.addButton("Arrêt seul", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Annuler", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(join)
        box.exec()
        clicked = box.clickedButton()
        if clicked is join:
            return True
        if clicked is alone:
            return False
        return None

    def _ask_size_choice(self, check: SizeCheck) -> str | None:
        """Relation taille / pixel différente : laquelle garder ? None = annuler."""
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Relation taille / pixel différente")
        box.setText(
            "La relation taille / pixel du Reader diffère de celle du dispositif dans STACOMI "
            "(table ts_taillevideo_tav) :\n\n"
            + "\n".join(check.differences())
            + "\n\nLaquelle garder ?"
        )
        box.setInformativeText(
            "Reader : les coefficients P, I, L du dispositif sont remplacés dans STACOMI.\n"
            "STACOMI : les tailles exportées sont recalculées avec les coefficients STACOMI "
            "(la base du Reader n'est pas modifiée)."
        )
        keep_reader = box.addButton("Garder le Reader", QMessageBox.ButtonRole.AcceptRole)
        keep_stacomi = box.addButton("Garder STACOMI", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Annuler", QMessageBox.ButtonRole.RejectRole)
        keep_reader.setEnabled(check.can_keep_reader)
        keep_stacomi.setEnabled(check.can_keep_stacomi)
        if not check.can_keep_reader:
            keep_reader.setToolTip("Plusieurs relations du Reader sur la période.")
        if not check.can_keep_stacomi:
            keep_stacomi.setToolTip("Coefficients P, I, L incomplets dans STACOMI.")
        box.exec()
        clicked = box.clickedButton()
        if clicked is keep_reader:
            return "reader"
        if clicked is keep_stacomi:
            return "stacomi"
        return None

    # Modifications après export ---------------------------------------------

    def _reload_changes(self) -> None:
        entries = []
        for row in self.service.list_changed(self.database_path):
            entries.append(
                (
                    ("passage", int(row["id"])),
                    row,
                    str(row["ope_identifiant"]),
                    str(row["sub_lot_identifiant"] or row["lot_identifiant"]),
                    f"passage {str(row['passage_uuid'])[:8]}",
                )
            )
        for row in self.period_service.list_changed(self.database_path):
            entries.append(
                (
                    ("period", int(row["id"])),
                    row,
                    "",
                    "",
                    f"période d'arrêt (dispositif {row['dis_identifiant']})",
                )
            )
        self.changes_table.setRowCount(len(entries))
        for index, (key, row, operation, lot, element) in enumerate(entries):
            values = [
                CHANGE_LABELS.get(str(row["change_kind"]), str(row["change_kind"])),
                str(row["changed_at"] or "")[:16].replace("T", " "),
                operation,
                lot,
                str(row["database_label"]),
                element,
            ]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setData(Qt.ItemDataRole.UserRole, key)
                self.changes_table.setItem(index, column, item)
        self.changes_table.resizeColumnsToContents()
        self.acknowledge_button.setEnabled(bool(entries))

    def _acknowledge(self) -> None:
        rows = {index.row() for index in self.changes_table.selectionModel().selectedRows()}
        if not rows:
            QMessageBox.information(
                self, "Aucune ligne", "Sélectionnez les changements déjà reportés dans STACOMI."
            )
            return
        keys = [self.changes_table.item(row, 0).data(Qt.ItemDataRole.UserRole) for row in rows]
        self.service.acknowledge(
            self.database_path, [int(key[1]) for key in keys if key[0] == "passage"]
        )
        self.period_service.acknowledge(
            self.database_path, [int(key[1]) for key in keys if key[0] == "period"]
        )
        self._reload_changes()


def _size_lines(check: SizeCheck | None) -> list[str]:
    """Comparaison de la relation taille / pixel pour l'aperçu."""
    if check is None:
        return []
    stacomi = ", ".join(
        f"{DISTANCE_LABELS[key]} {check.stacomi[key]:.2f}"
        for key in ("P", "I", "L", "PRE")
        if key in check.stacomi
    )
    lines = [
        f"\nRelation taille / pixel (mm/pixel, {check.measured_passages} passage(s) mesuré(s)) :",
        f"   STACOMI : {stacomi or 'aucun coefficient pour ce dispositif'}",
    ]
    for calibration in check.reader:
        values = ", ".join(
            f"{DISTANCE_LABELS[key]} {value:.2f}" for key, value in calibration.coefficients.items()
        )
        lines.append(f"   Reader ({calibration.label}) : {values}")
    if check.identical:
        lines.append("   ✓ identiques")
    else:
        lines.append("   ⚠ différentes : le choix de la relation à garder sera demandé à l'export")
    return lines


def _period_lines(prepared: PreparedExport) -> list[str]:
    """Périodes d'arrêt à écrire dans t_periodefonctdispositif_per."""
    lines = []
    if prepared.period_exports:
        lines.append("\nPériodes d'arrêt :")
    for item in prepared.period_exports:
        period = item.period
        head = (
            f"   {period.label} du {period.started_at.astimezone():%d/%m/%Y %H:%M:%S} "
            f"au {period.ended_at.astimezone():%d/%m/%Y %H:%M:%S}"
            f"{' – ' + period.comment if period.comment else ''} → {item.dis_code} "
            f"({item.dis_identifiant})"
        )
        if item.result.conflict:
            lines.append(f"{head} : ✖ non exportée, {item.result.conflict}")
        elif item.result.already_present:
            lines.append(f"{head} : déjà présente dans STACOMI")
        else:
            lines.append(head)
            lines += [f"      {change.describe()}" for change in item.result.changes]
            if item.has_gap:
                lines.append(
                    "      ⚠ rien de saisi autour dans STACOMI ; si raccrochée aux périodes connues :"
                )
                lines += [
                    f"         {change.describe()}"
                    for change in item.filled.changes
                    if change not in item.result.changes
                ]
    if prepared.open_periods:
        lines.append(
            f"\n⚠ {len(prepared.open_periods)} période(s) d'arrêt non terminée(s), non "
            "exportée(s) : terminez-les (bouton « Arrêt / maintenance » du lecteur)."
        )
    return lines
