from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QImage, QKeyEvent, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ...domain.annotation import NonFishClass
from ...domain.taxon import Taxon
from ...services.annotation_service import AnnotationObjectValue

CONFIDENCE_LABELS = {
    "certain": "Certaine",
    "probable": "Probable",
    "uncertain": "Incertaine",
}
DIRECTION_KEYS = {
    Qt.Key.Key_Plus: 1,
    Qt.Key.Key_Minus: -1,
    Qt.Key.Key_0: 0,
}
# QButtonGroup renvoie -1 sans bouton coché : les identifiants des boutons
# ne peuvent donc pas être les sens eux-mêmes.
DIRECTION_BUTTON_IDS = {1: 1, -1: 2, 0: 3}
DIRECTION_FROM_BUTTON_ID = {
    button_id: direction for direction, button_id in DIRECTION_BUTTON_IDS.items()
}
PREVIEW_SIZE = 220

# Données portées par les lignes de la liste : ("taxon" | "non_fish", id)
CLASS_ROLE = Qt.ItemDataRole.UserRole


class AnnotationObjectDialog(QDialog):
    """Choix de la classe, du sens et de la confiance d'un objet entouré.

    Clavier : raccourci d'un taxon pour le sélectionner, +, - ou 0 pour le
    sens, Entrée pour valider, Échap pour annuler.
    """

    def __init__(
        self,
        taxa: list[Taxon],
        non_fish_classes: list[NonFishClass],
        preview: QImage | None,
        initial_value: AnnotationObjectValue | None = None,
        parent: QWidget | None = None,
        *,
        preselect_direction: bool = True,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Objet annoté")
        self.resize(420, 620)
        self._taxa_by_shortcut = {
            taxon.keyboard_shortcut.upper(): taxon.id for taxon in taxa if taxon.keyboard_shortcut
        }

        preview_label = QLabel()
        preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        preview_label.setMinimumHeight(PREVIEW_SIZE // 2)
        preview_label.setStyleSheet("background-color: #111;")
        if preview is not None and not preview.isNull():
            preview_label.setPixmap(
                QPixmap.fromImage(preview).scaled(
                    PREVIEW_SIZE,
                    PREVIEW_SIZE,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )

        self.class_list = QListWidget()
        self.class_list.installEventFilter(self)
        self._add_header("Poissons")
        for taxon in taxa:
            shortcut = f"   [{taxon.keyboard_shortcut.upper()}]" if taxon.keyboard_shortcut else ""
            self._add_class(
                f"{taxon.tax_code} — {taxon.common_name}{shortcut}", ("taxon", taxon.id)
            )
        self._add_header("Autres objets")
        for item in non_fish_classes:
            self._add_class(f"{item.code} — {item.label}", ("non_fish", item.id))
        self.class_list.itemDoubleClicked.connect(lambda _item: self._validate_and_accept())

        self.direction_group = QButtonGroup(self)
        direction_layout = QHBoxLayout()
        for direction, label in (
            (1, "Montaison (+)"),
            (-1, "Dévalaison (−)"),
            (0, "Indéterminé (0)"),
        ):
            button = QPushButton(label)
            button.setCheckable(True)
            self.direction_group.addButton(button, DIRECTION_BUTTON_IDS[direction])
            direction_layout.addWidget(button)

        self.confidence_combo = QComboBox()
        for code, label in CONFIDENCE_LABELS.items():
            self.confidence_combo.addItem(label, code)

        self.comment_edit = QLineEdit()

        form = QFormLayout()
        form.addRow("Sens *", direction_layout)
        form.addRow("Confiance", self.confidence_combo)
        form.addRow("Commentaire", self.comment_edit)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("Enregistrer")
        buttons.accepted.connect(self._validate_and_accept)
        buttons.rejected.connect(self.reject)

        hint = QLabel("Raccourci d'espèce, puis + / − / 0 pour le sens, Entrée pour valider.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: gray;")

        layout = QVBoxLayout(self)
        layout.addWidget(preview_label)
        layout.addWidget(QLabel("Classe *"))
        layout.addWidget(self.class_list, stretch=1)
        layout.addLayout(form)
        layout.addWidget(hint)
        layout.addWidget(buttons)

        if initial_value is not None:
            self._apply_initial_value(initial_value, preselect_direction)
        self.class_list.setFocus()

    # ------------------------------------------------------------------

    def value(self) -> AnnotationObjectValue:
        selected = self._selected_class()
        if selected is None:
            raise ValueError("Aucune classe sélectionnée.")
        kind, class_id = selected
        return AnnotationObjectValue(
            taxon_id=class_id if kind == "taxon" else None,
            non_fish_class_id=class_id if kind == "non_fish" else None,
            migration_direction=DIRECTION_FROM_BUTTON_ID[self.direction_group.checkedId()],
            confidence=str(self.confidence_combo.currentData()),
            comment=self.comment_edit.text().strip() or None,
        )

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if (
            watched is self.class_list
            and event.type() == QEvent.Type.KeyPress
            and self._handle_shortcut(event)
        ):
            return True
        return super().eventFilter(watched, event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if not self.comment_edit.hasFocus() and self._handle_shortcut(event):
            return
        super().keyPressEvent(event)

    # ------------------------------------------------------------------

    def _handle_shortcut(self, event: QKeyEvent) -> bool:
        if event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier:
            return False
        key = event.key()
        if key in DIRECTION_KEYS:
            self.direction_group.button(DIRECTION_BUTTON_IDS[DIRECTION_KEYS[key]]).setChecked(True)
            return True
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._validate_and_accept()
            return True
        taxon_id = self._taxa_by_shortcut.get(event.text().strip().upper())
        if taxon_id is not None:
            self._select_class(("taxon", taxon_id))
            return True
        return False

    def _add_header(self, label: str) -> None:
        item = QListWidgetItem(label)
        item.setFlags(Qt.ItemFlag.NoItemFlags)
        font = item.font()
        font.setBold(True)
        item.setFont(font)
        self.class_list.addItem(item)

    def _add_class(self, label: str, data: tuple[str, int]) -> None:
        item = QListWidgetItem(label)
        item.setData(CLASS_ROLE, data)
        self.class_list.addItem(item)

    def _selected_class(self) -> tuple[str, int] | None:
        item = self.class_list.currentItem()
        if item is None or not item.isSelected():
            return None
        data = item.data(CLASS_ROLE)
        return tuple(data) if data else None

    def _select_class(self, data: tuple[str, int]) -> None:
        for row in range(self.class_list.count()):
            item = self.class_list.item(row)
            stored = item.data(CLASS_ROLE)
            if stored and tuple(stored) == data:
                self.class_list.setCurrentItem(item)
                self.class_list.scrollToItem(item)
                return

    def _apply_initial_value(self, value: AnnotationObjectValue, preselect_direction: bool) -> None:
        if value.taxon_id is not None:
            self._select_class(("taxon", value.taxon_id))
        elif value.non_fish_class_id is not None:
            self._select_class(("non_fish", value.non_fish_class_id))
        if preselect_direction:
            button = self.direction_group.button(DIRECTION_BUTTON_IDS[value.migration_direction])
            if button is not None:
                button.setChecked(True)
        index = self.confidence_combo.findData(value.confidence)
        if index >= 0:
            self.confidence_combo.setCurrentIndex(index)
        self.comment_edit.setText(value.comment or "")

    def _validate_and_accept(self) -> None:
        if self._selected_class() is None:
            QMessageBox.information(self, "Classe manquante", "Choisissez une classe.")
            return
        if self.direction_group.checkedId() not in DIRECTION_FROM_BUTTON_ID:
            QMessageBox.information(self, "Sens manquant", "Choisissez un sens (+, − ou 0).")
            return
        self.accept()
