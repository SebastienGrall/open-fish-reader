"""Garde les fenêtres dans l'écran (petites résolutions, ex. 1366×768).

Les fenêtres et dialogues fixent une taille d'ouverture confortable ; sur un
petit écran, elle est réduite à la surface disponible (hors barre des tâches)
et la fenêtre est replacée dans l'écran, une seule fois, à sa première
apparition.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QRect, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QWidget

# Place laissée à la barre de titre et aux bords ajoutés par le gestionnaire de fenêtres.
TITLE_BAR_MARGIN = 40
BORDER_MARGIN = 16
_FITTED_PROPERTY = "_ofr_fitted_to_screen"


def fit_rect(size_width: int, size_height: int, position: QRect, area: QRect) -> QRect:
    """Rectangle (contenu de la fenêtre) ramené dans ``area``."""
    width = min(size_width, max(1, area.width() - BORDER_MARGIN))
    height = min(size_height, max(1, area.height() - TITLE_BAR_MARGIN))
    left = min(max(position.left(), area.left()), area.right() - width - BORDER_MARGIN // 2)
    top = min(
        max(position.top(), area.top() + TITLE_BAR_MARGIN - BORDER_MARGIN),
        area.bottom() - height - BORDER_MARGIN // 2,
    )
    return QRect(max(left, area.left()), max(top, area.top()), width, height)


def fit_to_screen(widget: QWidget) -> None:
    screen = widget.screen() or QGuiApplication.primaryScreen()
    if screen is None:
        return
    area = screen.availableGeometry()
    width = max(widget.width(), 1)
    height = max(widget.height(), 1)
    fits = width <= area.width() - BORDER_MARGIN and height <= area.height() - TITLE_BAR_MARGIN
    if fits and area.contains(widget.geometry()):
        return
    target = fit_rect(width, height, widget.geometry(), area)
    widget.resize(
        max(target.width(), widget.minimumWidth()), max(target.height(), widget.minimumHeight())
    )
    widget.move(target.topLeft())


class ScreenFitFilter(QObject):
    """Filtre d'application : chaque fenêtre est ajustée à sa première apparition."""

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if (
            event.type() == QEvent.Type.Show
            and isinstance(watched, QWidget)
            and watched.isWindow()
            and watched.windowType() in (Qt.WindowType.Window, Qt.WindowType.Dialog)
            and not watched.property(_FITTED_PROPERTY)
            and not watched.isFullScreen()
            and not watched.isMaximized()
        ):
            watched.setProperty(_FITTED_PROPERTY, True)
            fit_to_screen(watched)
        return False
