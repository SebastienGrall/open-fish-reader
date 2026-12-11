from __future__ import annotations

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication


def create_dark_palette() -> QPalette:
    palette = QPalette()

    colors = {
        QPalette.ColorRole.Window: "#202124",
        QPalette.ColorRole.WindowText: "#E8EAED",
        QPalette.ColorRole.Base: "#292B30",
        QPalette.ColorRole.AlternateBase: "#34363C",
        QPalette.ColorRole.Text: "#E8EAED",
        QPalette.ColorRole.Button: "#34363C",
        QPalette.ColorRole.ButtonText: "#E8EAED",
        QPalette.ColorRole.Highlight: "#3978C6",
        QPalette.ColorRole.HighlightedText: "#FFFFFF",
        QPalette.ColorRole.ToolTipBase: "#34363C",
        QPalette.ColorRole.ToolTipText: "#FFFFFF",
        QPalette.ColorRole.Light: "#555861",
        QPalette.ColorRole.Midlight: "#454850",
        QPalette.ColorRole.Mid: "#484B52",
        QPalette.ColorRole.Dark: "#17181B",
        QPalette.ColorRole.Shadow: "#101114",
        QPalette.ColorRole.PlaceholderText: "#A0A4AC",
    }

    for role, color in colors.items():
        palette.setColor(
            role,
            QColor(color),
        )

    palette.setColor(
        QPalette.ColorGroup.Disabled,
        QPalette.ColorRole.Text,
        QColor("#858992"),
    )

    palette.setColor(
        QPalette.ColorGroup.Disabled,
        QPalette.ColorRole.ButtonText,
        QColor("#858992"),
    )

    return palette


class ThemeManager:
    def __init__(
        self,
        app: QApplication,
    ) -> None:
        self._app = app

        # Un seul style Qt pendant toute la session.
        self._app.setStyle("Fusion")

        self._light_palette = QPalette(self._app.style().standardPalette())

        self._dark_palette = create_dark_palette()

        # Palette du système conservée pour le
        # mode Système.
        self._system_palette = QPalette(self._light_palette)

    def apply(
        self,
        theme: str,
    ) -> None:
        if theme == "dark":
            palette = self._dark_palette

        elif theme == "light":
            palette = self._light_palette

        else:
            palette = self._system_palette

        self._app.setPalette(QPalette(palette))
