from __future__ import annotations


def test_theme_switch_updates_widgets_with_style_sheets(qapp) -> None:
    from PySide6.QtGui import QPalette
    from PySide6.QtWidgets import QCheckBox, QLabel, QVBoxLayout, QWidget

    from open_fish_reader.core.theme_manager import ThemeManager

    previous_palette = QPalette(qapp.palette())
    previous_style = qapp.style().name()
    manager = ThemeManager(qapp)
    try:
        manager.apply("light")
        # Comme l'en-tête du lecteur : feuille de style sur le parent.
        parent = QWidget()
        parent.setStyleSheet("QLabel { padding: 1px; }")
        layout = QVBoxLayout(parent)
        checkbox = QCheckBox("Journée traitée")
        bold = QLabel("Espèce")
        bold.setStyleSheet("font-weight: 600;")
        layout.addWidget(checkbox)
        layout.addWidget(bold)
        parent.show()

        def text_color(widget: QWidget) -> str:
            return widget.palette().color(QPalette.ColorRole.WindowText).name()

        light = text_color(checkbox)
        manager.apply("dark")
        assert text_color(checkbox) == text_color(bold) == "#e8eaed"
        manager.apply("light")
        assert text_color(checkbox) == text_color(bold) == light
        parent.close()
        parent.deleteLater()
    finally:
        qapp.setStyle(previous_style)
        qapp.setPalette(previous_palette)


def test_dark_check_box_has_visible_outline(qapp) -> None:
    from PySide6.QtCore import QRect
    from PySide6.QtGui import QColor, QImage, QPainter, QPalette
    from PySide6.QtWidgets import QStyle, QStyleOptionButton

    from open_fish_reader.core.theme_manager import ReaderStyle, create_dark_palette

    style = ReaderStyle()
    image = QImage(20, 20, QImage.Format.Format_RGB32)
    image.fill(QColor("#202124"))
    option = QStyleOptionButton()
    option.rect = QRect(2, 2, 14, 14)
    option.palette = create_dark_palette()
    option.state = QStyle.StateFlag.State_Enabled | QStyle.StateFlag.State_Off
    painter = QPainter(image)
    style.drawPrimitive(QStyle.PrimitiveElement.PE_IndicatorCheckBox, option, painter)
    painter.end()
    # Le bord de la case ressort nettement du fond de la fenêtre.
    edge = image.pixelColor(9, 2)
    assert edge.lightness() - QColor("#202124").lightness() > 60
    assert option.palette.color(QPalette.ColorRole.Window).lightness() < 128
