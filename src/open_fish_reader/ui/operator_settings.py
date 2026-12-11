from __future__ import annotations

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QInputDialog, QWidget

OPERATOR_KEY = "review/operator"
RECENT_OPERATORS_KEY = "review/recent_operators"
MAX_RECENT_OPERATORS = 10


class OperatorSettings:
    """Opérateur du poste, mémorisé dans les préférences de l'utilisateur."""

    def __init__(self, settings: QSettings) -> None:
        self._settings = settings

    @property
    def operator(self) -> str:
        return str(self._settings.value(OPERATOR_KEY, "") or "").strip()

    def recent_operators(self) -> list[str]:
        value = self._settings.value(RECENT_OPERATORS_KEY, [])
        if isinstance(value, str):
            value = [value] if value else []
        return [str(item) for item in value or [] if str(item).strip()]

    def set_operator(self, operator: str) -> None:
        cleaned = operator.strip()
        self._settings.setValue(OPERATOR_KEY, cleaned)
        if cleaned:
            recent = [cleaned] + [name for name in self.recent_operators() if name != cleaned]
            self._settings.setValue(RECENT_OPERATORS_KEY, recent[:MAX_RECENT_OPERATORS])

    def ask(self, parent: QWidget | None, reason: str = "") -> str | None:
        """Demande l'opérateur ; renvoie None si l'utilisateur annule."""
        names = self.recent_operators()
        current = self.operator
        if current and current not in names:
            names.insert(0, current)
        label = "Nom ou initiales de la personne qui dépouille :"
        if reason:
            label = f"{reason}\n\n{label}"
        value, accepted = QInputDialog.getItem(
            parent,
            "Opérateur du dépouillement",
            label,
            names,
            names.index(current) if current in names else 0,
            True,
        )
        if not accepted or not value.strip():
            return None
        self.set_operator(value)
        return self.operator
