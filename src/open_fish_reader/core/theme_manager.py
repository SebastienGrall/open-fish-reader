from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPalette, QPen
from PySide6.QtWidgets import (
    QApplication,
    QProxyStyle,
    QStyle,
    QStyleFactory,
    QStyleOption,
    QWidget,
)

# Contour des cases à cocher et boutons radio sur fond sombre.
DARK_INDICATOR_BORDER = QColor("#9AA0A6")
DARK_INDICATOR_BORDER_DISABLED = QColor("#5F6368")


class ReaderStyle(QProxyStyle):
    """Fusion, avec un contour lisible pour les cases à cocher en thème sombre.

    Fusion trace le contour des cases un peu plus sombre que le fond de la
    fenêtre : invisible quand ce fond est déjà sombre.
    """

    def __init__(self) -> None:
        super().__init__(QStyleFactory.create("Fusion"))

    def drawPrimitive(
        self,
        element: QStyle.PrimitiveElement,
        option: QStyleOption,
        painter: QPainter,
        widget: QWidget | None = None,
    ) -> None:
        super().drawPrimitive(element, option, painter, widget)
        if element not in (
            QStyle.PrimitiveElement.PE_IndicatorCheckBox,
            QStyle.PrimitiveElement.PE_IndicatorRadioButton,
        ):
            return
        if option.palette.color(QPalette.ColorRole.Window).lightness() >= 128:
            return
        enabled = bool(option.state & QStyle.StateFlag.State_Enabled)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(
            QPen(DARK_INDICATOR_BORDER if enabled else DARK_INDICATOR_BORDER_DISABLED, 1)
        )
        rect = QRectF(option.rect).adjusted(0.5, 0.5, -0.5, -0.5)
        if element == QStyle.PrimitiveElement.PE_IndicatorRadioButton:
            painter.drawEllipse(rect)
        else:
            painter.drawRoundedRect(rect, 1.5, 1.5)
        painter.restore()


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
        self._app.setStyle(ReaderStyle())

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
        refresh_styled_widgets(self._app)


def refresh_styled_widgets(app: QApplication) -> None:
    """Applique la nouvelle palette aux widgets dotés d'une feuille de style.

    Qt fige la palette de ces widgets (et de leurs enfants) quand la feuille de
    style est appliquée : sans cette relecture, un changement de thème en cours
    de session les laisse aux couleurs de l'ancien thème.
    """
    for widget in app.allWidgets():
        style_sheet = widget.styleSheet()
        if style_sheet:
            widget.setStyleSheet("")
            widget.setStyleSheet(style_sheet)
    for widget in app.allWidgets():
        widget.update()
