from __future__ import annotations

import math
from dataclasses import dataclass
from itertools import pairwise

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QContextMenuEvent,
    QImage,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPen,
    QPixmap,
    QWheelEvent,
)
from PySide6.QtWidgets import QSizePolicy, QWidget

from ...video.image_adjustment import ImageAdjustments, adjust_image

MINIMUM_BOX_SIZE_PIXELS = 4.0
MAXIMUM_ZOOM = 8.0
ZOOM_STEP = 1.25  # par cran de molette


# Zones du détecteur du Counter : bleu clair, distinct des annotations.
DETECTION_COLOR = QColor("#64d2ff")


@dataclass(frozen=True, slots=True)
class AnnotationOverlay:
    """Rectangle annoté affiché en surimpression, en pixels image."""

    object_id: int
    rect: QRectF
    color: QColor
    label: str


class VideoWidget(QWidget):
    measurement_changed = Signal(object, float)
    measurement_finished = Signal(object, float)
    measurement_cancelled = Signal()
    # Position globale du clic, identifiant de l'objet visé ou None,
    # point du clic en pixels image (QPointF) ou None hors de l'image.
    context_menu_requested = Signal(QPoint, object, object)
    # Rectangle tracé, en pixels image.
    box_drawn = Signal(QRectF)
    box_drawing_cancelled = Signal()
    zoom_changed = Signal(float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._image: QImage | None = None
        # Image réglée (luminosité, gamma) pour l'affichage seulement.
        self._display_image: QImage | None = None
        self._adjustments: ImageAdjustments | None = None
        self._measurement_active = False
        self._measurement_points: list[QPointF] = []
        self._box_drawing_active = False
        self._box_start: QPointF | None = None
        self._box_end: QPointF | None = None
        self._annotation_overlays: list[AnnotationOverlay] = []
        self._annotations_visible = True
        self._detection_boxes: list[QRectF] = []
        # Zones d'image (zone utile, exclusions) : rectangle et couleur.
        self._zone_overlays: list[tuple[QRectF, QColor]] = []
        # Partie de l'image affichée (rognage), None : image entière.
        self._view_region: QRectF | None = None
        # Zoom à la molette dans la partie affichée ; centre en pixels image.
        self._zoom = 1.0
        self._zoom_center: QPointF | None = None
        self._zoom_enabled = True
        self._max_scale: float | None = None
        self._pan_last: QPointF | None = None
        self.setMinimumSize(0, 180)
        self.setStyleSheet("background-color: #111;")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(
            QSizePolicy.Policy.Ignored,
            QSizePolicy.Policy.Expanding,
        )

    def set_image(self, image: QImage) -> None:
        self._image = image
        self._display_image = None
        self.update()

    @property
    def image_adjustments(self) -> ImageAdjustments | None:
        return self._adjustments

    def set_image_adjustments(self, adjustments: ImageAdjustments | None) -> None:
        """Réglages d'affichage ; mesures et coordonnées restent sur l'image d'origine."""
        if adjustments == self._adjustments:
            return
        self._adjustments = adjustments
        self._display_image = None
        self.update()

    def displayed_image(self) -> QImage | None:
        if self._image is None:
            return None
        if self._display_image is None:
            self._display_image = adjust_image(self._image, self._adjustments)
        return self._display_image

    def clear(self) -> None:
        self.cancel_measurement()
        self.cancel_box_drawing()
        self._annotation_overlays = []
        self._detection_boxes = []
        self._image = None
        self._display_image = None
        self.reset_zoom()
        self.update()

    @property
    def measurement_active(self) -> bool:
        return self._measurement_active

    @property
    def box_drawing_active(self) -> bool:
        return self._box_drawing_active

    @property
    def interaction_active(self) -> bool:
        """Une mesure ou un tracé de rectangle capte la souris et le clavier."""
        return self._measurement_active or self._box_drawing_active

    # ------------------------------------------------------------------
    # Annotation
    # ------------------------------------------------------------------

    @property
    def annotations_visible(self) -> bool:
        return self._annotations_visible

    def set_annotations_visible(self, visible: bool) -> None:
        self._annotations_visible = visible
        self.update()

    def set_annotation_overlays(self, overlays: list[AnnotationOverlay]) -> None:
        self._annotation_overlays = list(overlays)
        self.update()

    @property
    def view_region(self) -> QRectF | None:
        return QRectF(self._view_region) if self._view_region is not None else None

    def set_view_region(self, region: QRectF | None) -> None:
        """Affiche seulement cette partie de l'image (pixels image) ; None : image entière.

        Les coordonnées émises (rectangles, mesures, clic droit) restent celles de
        l'image entière.
        """
        if region is not None and (region.width() <= 0 or region.height() <= 0):
            region = None
        if region == self._view_region:
            return
        self._view_region = QRectF(region) if region is not None else None
        self.reset_zoom()
        self.update()

    def set_max_scale(self, scale: float | None) -> None:
        """Agrandissement maximal de l'image (1.0 = taille réelle) ; None : ajustée au widget.

        Utile pour les vidéos de faible résolution, qui pixellisent une fois agrandies :
        l'image reste centrée avec un fond noir autour. Le zoom à la molette agit
        toujours dans ce cadre.
        """
        scale = scale if scale is not None and scale > 0 else None
        if scale == self._max_scale:
            return
        self._max_scale = scale
        self.update()

    @property
    def max_scale(self) -> float | None:
        return self._max_scale

    @property
    def zoom(self) -> float:
        return self._zoom

    def set_zoom_enabled(self, enabled: bool) -> None:
        """Molette active ou non (ex. seulement à l'arrêt) ; désactiver ramène à l'image entière."""
        self._zoom_enabled = enabled
        if not enabled:
            self.reset_zoom()

    def reset_zoom(self) -> None:
        self._pan_last = None
        if self._zoom == 1.0 and self._zoom_center is None:
            return
        self._zoom = 1.0
        self._zoom_center = None
        self.unsetCursor()
        self.update()
        self.zoom_changed.emit(1.0)

    def zoom_at(self, factor: float, widget_position: QPointF) -> None:
        """Zoome en gardant sous le curseur le point d'image qui s'y trouve."""
        if self._image is None or self._image.isNull():
            return
        target = self._image_target_rect()
        if target.isEmpty():
            return
        anchor = self._clamped_widget_to_image(widget_position)
        zoom = min(MAXIMUM_ZOOM, max(1.0, self._zoom * factor))
        if zoom <= 1.0 + 1e-6:
            self.reset_zoom()
            return
        base = self._base_rect()
        width, height = base.width() / zoom, base.height() / zoom
        x = min(max(widget_position.x(), target.left()), target.right())
        y = min(max(widget_position.y(), target.top()), target.bottom())
        left = anchor.x() - (x - target.left()) / target.width() * width
        top = anchor.y() - (y - target.top()) / target.height() * height
        changed = zoom != self._zoom
        self._zoom = zoom
        self._zoom_center = QPointF(left + width / 2, top + height / 2)
        self.update()
        if changed:
            self.zoom_changed.emit(zoom)

    def set_zone_overlays(self, zones: list[tuple[QRectF, QColor]]) -> None:
        self._zone_overlays = list(zones)
        self.update()

    @property
    def detection_boxes(self) -> list[QRectF]:
        return list(self._detection_boxes)

    def set_detection_boxes(self, boxes: list[QRectF]) -> None:
        """Zones du détecteur du Counter pour l'image affichée (pixels image)."""
        if not boxes and not self._detection_boxes:
            return
        self._detection_boxes = list(boxes)
        self.update()

    def start_box_drawing(self) -> bool:
        if self._image is None or self._measurement_active:
            return False
        self._box_drawing_active = True
        self._box_start = None
        self._box_end = None
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setFocus()
        self.update()
        return True

    def cancel_box_drawing(self) -> None:
        was_active = self._box_drawing_active
        self._box_drawing_active = False
        self._box_start = None
        self._box_end = None
        if was_active:
            self.unsetCursor()
            self.update()
            self.box_drawing_cancelled.emit()

    def overlay_at(self, position: QPointF) -> int | None:
        """Objet le plus petit contenant la position (coordonnées widget)."""
        if not self._annotations_visible:
            return None
        point = self._widget_to_image(position)
        if point is None:
            return None
        candidates = [item for item in self._annotation_overlays if item.rect.contains(point)]
        if not candidates:
            return None
        smallest = min(candidates, key=lambda item: item.rect.width() * item.rect.height())
        return smallest.object_id

    def start_measurement(self) -> bool:
        if self._image is None or self._box_drawing_active:
            return False
        self._measurement_active = True
        self._measurement_points.clear()
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setFocus()
        self.update()
        return True

    def cancel_measurement(self) -> None:
        had_measurement = self._measurement_active or bool(self._measurement_points)
        self._measurement_active = False
        self._measurement_points.clear()
        self.unsetCursor()
        self.update()
        if had_measurement:
            self.measurement_cancelled.emit()

    def undo_measurement_point(self) -> None:
        if self._measurement_active and self._measurement_points:
            self._measurement_points.pop()
            self._emit_changed()
            self.update()

    def finish_measurement(self) -> None:
        if not self._measurement_active or len(self._measurement_points) < 2:
            return

        points = self._serialized_points()
        length_pixels = self._length_pixels()

        self._measurement_active = False
        self._measurement_points.clear()
        self.unsetCursor()
        self.update()

        self.measurement_finished.emit(
            points,
            length_pixels,
        )

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), Qt.GlobalColor.black)
        if self._image is None:
            painter.setPen(Qt.GlobalColor.lightGray)
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Aucune vidéo chargée")
            return
        target = self._image_target_rect()
        source = self._source_rect()
        image = self.displayed_image() or self._image
        if target.width() > source.width():
            # Image agrandie (petites vidéos, zoom) : lissage plutôt que gros pixels.
            # Pas en réduction, pour ne pas alourdir l'affichage des vidéos HD.
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawPixmap(target, QPixmap.fromImage(image), source)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        painter.setClipRect(target)
        if self._zone_overlays:
            self._paint_zone_overlays(painter, target)
        if self._detection_boxes:
            self._paint_detection_boxes(painter, target)
        if self._annotations_visible and self._annotation_overlays:
            self._paint_annotations(painter, target)
        if self._box_start is not None and self._box_end is not None:
            self._paint_drawn_box(painter, target)
        if self._measurement_points:
            self._paint_measurement(painter, target)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if self._box_drawing_active and event.button() == Qt.MouseButton.LeftButton:
            point = self._widget_to_image(event.position())
            if point is not None:
                self._box_start = point
                self._box_end = point
                self.update()
            event.accept()
            return
        if self._can_pan(event):
            self._pan_last = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        if not self._measurement_active or event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        point = self._widget_to_image(event.position())
        if point is None:
            return
        if len(self._measurement_points) >= 100:
            return
        self._measurement_points.append(point)
        self._emit_changed()
        self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._box_drawing_active and self._box_start is not None:
            self._box_end = self._clamped_widget_to_image(event.position())
            self.update()
            event.accept()
            return
        if self._pan_last is not None and self._zoom_center is not None:
            source = self._source_rect()
            target = self._image_target_rect()
            delta = event.position() - self._pan_last
            self._pan_last = event.position()
            self._zoom_center = QPointF(
                self._zoom_center.x() - delta.x() * source.width() / target.width(),
                self._zoom_center.y() - delta.y() * source.height() / target.height(),
            )
            self.update()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if (
            self._box_drawing_active
            and event.button() == Qt.MouseButton.LeftButton
            and self._box_start is not None
        ):
            self._box_end = self._clamped_widget_to_image(event.position())
            rect = QRectF(self._box_start, self._box_end).normalized()
            if rect.width() < MINIMUM_BOX_SIZE_PIXELS or rect.height() < MINIMUM_BOX_SIZE_PIXELS:
                # Clic sans glisser : on attend un vrai tracé.
                self._box_start = None
                self._box_end = None
                self.update()
                event.accept()
                return
            self._box_drawing_active = False
            self._box_start = None
            self._box_end = None
            self.unsetCursor()
            self.update()
            self.box_drawn.emit(rect)
            event.accept()
            return
        if self._pan_last is not None:
            self._pan_last = None
            self._update_zoom_cursor()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event: QWheelEvent) -> None:
        steps = event.angleDelta().y() / 120
        if not self._zoom_enabled or self._image is None or steps == 0:
            super().wheelEvent(event)
            return
        self.zoom_at(ZOOM_STEP**steps, event.position())
        self._update_zoom_cursor()
        event.accept()

    def _can_pan(self, event: QMouseEvent) -> bool:
        if self._zoom <= 1.0 or self.interaction_active:
            return False
        return event.button() in (Qt.MouseButton.LeftButton, Qt.MouseButton.MiddleButton)

    def _update_zoom_cursor(self) -> None:
        if self.interaction_active:
            return
        if self._zoom > 1.0:
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        else:
            self.unsetCursor()

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        if self.interaction_active or self._image is None:
            event.accept()
            return
        object_id = self.overlay_at(QPointF(event.pos()))
        image_point = self._widget_to_image(QPointF(event.pos()))
        self.context_menu_requested.emit(event.globalPos(), object_id, image_point)
        event.accept()

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if self._measurement_active and event.button() == Qt.MouseButton.LeftButton:
            # Le premier clic du double-clic a déjà ajouté le point final.
            self.finish_measurement()
            event.accept()
            return
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self._zoom > 1.0
            and not self.interaction_active
        ):
            self.reset_zoom()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if self._box_drawing_active and event.key() == Qt.Key.Key_Escape:
            self.cancel_box_drawing()
            event.accept()
            return
        if self._measurement_active:
            if event.key() in (Qt.Key.Key_Backspace, Qt.Key.Key_Z) and (
                event.key() == Qt.Key.Key_Backspace
                or event.modifiers() & Qt.KeyboardModifier.ControlModifier
            ):
                self.undo_measurement_point()
                event.accept()
                return
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.finish_measurement()
                event.accept()
                return
            if event.key() == Qt.Key.Key_Escape:
                self.cancel_measurement()
                event.accept()
                return
        super().keyPressEvent(event)

    def _base_rect(self) -> QRectF:
        """Image entière ou zone utile (rognage), en pixels image."""
        if self._image is None or self._image.isNull():
            return QRectF()
        full = QRectF(0, 0, self._image.width(), self._image.height())
        if self._view_region is None:
            return full
        region = self._view_region.intersected(full)
        return region if region.width() > 0 and region.height() > 0 else full

    def _source_rect(self) -> QRectF:
        """Partie de l'image affichée (rognage puis zoom), en pixels image."""
        base = self._base_rect()
        if self._zoom <= 1.0 or self._zoom_center is None or base.isEmpty():
            return base
        width, height = base.width() / self._zoom, base.height() / self._zoom
        # Le centre est ramené dans la zone pour ne jamais sortir de l'image.
        x = min(max(self._zoom_center.x(), base.left() + width / 2), base.right() - width / 2)
        y = min(max(self._zoom_center.y(), base.top() + height / 2), base.bottom() - height / 2)
        self._zoom_center = QPointF(x, y)
        return QRectF(x - width / 2, y - height / 2, width, height)

    def _image_target_rect(self) -> QRectF:
        # Le cadre est calculé sur l'image entière (ou la zone utile) : le zoom
        # agrandit ensuite son contenu sans changer la taille du cadre.
        base = self._base_rect()
        if base.isEmpty():
            return QRectF()
        scale = min(self.width() / base.width(), self.height() / base.height())
        if self._max_scale is not None:
            scale = min(scale, self._max_scale)
        width = base.width() * scale
        height = base.height() * scale
        return QRectF((self.width() - width) / 2, (self.height() - height) / 2, width, height)

    def _widget_to_image(self, position: QPointF) -> QPointF | None:
        if self._image is None:
            return None
        target = self._image_target_rect()
        if not target.contains(position):
            return None
        source = self._source_rect()
        x = source.left() + (position.x() - target.left()) * source.width() / target.width()
        y = source.top() + (position.y() - target.top()) * source.height() / target.height()
        return QPointF(x, y)

    def _image_to_widget(self, point: QPointF, target: QRectF) -> QPointF:
        assert self._image is not None
        source = self._source_rect()
        return QPointF(
            target.left() + (point.x() - source.left()) * target.width() / source.width(),
            target.top() + (point.y() - source.top()) * target.height() / source.height(),
        )

    def _clamped_widget_to_image(self, position: QPointF) -> QPointF:
        assert self._image is not None
        target = self._image_target_rect()
        source = self._source_rect()
        x = min(max(position.x(), target.left()), target.right())
        y = min(max(position.y(), target.top()), target.bottom())
        return QPointF(
            source.left() + (x - target.left()) * source.width() / target.width(),
            source.top() + (y - target.top()) * source.height() / target.height(),
        )

    def _image_rect_to_widget(self, rect: QRectF, target: QRectF) -> QRectF:
        return QRectF(
            self._image_to_widget(rect.topLeft(), target),
            self._image_to_widget(rect.bottomRight(), target),
        )

    def _paint_zone_overlays(self, painter: QPainter, target: QRectF) -> None:
        painter.save()
        for rect, color in self._zone_overlays:
            # Couleur opaque : remplissage léger ; couleur transparente : contour seul.
            fill = QColor(color)
            fill.setAlpha(60 if color.alpha() == 255 else color.alpha())
            outline = QColor(color)
            outline.setAlpha(255)
            painter.setBrush(fill)
            painter.setPen(QPen(outline, 2))
            painter.drawRect(self._image_rect_to_widget(rect, target))
        painter.restore()

    def _paint_detection_boxes(self, painter: QPainter, target: QRectF) -> None:
        pen = QPen(DETECTION_COLOR, 1, Qt.PenStyle.DashLine)
        pen.setCosmetic(True)
        painter.save()
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for rect in self._detection_boxes:
            painter.drawRect(self._image_rect_to_widget(rect, target))
        painter.restore()

    def _paint_annotations(self, painter: QPainter, target: QRectF) -> None:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        metrics = painter.fontMetrics()
        for overlay in self._annotation_overlays:
            rect = self._image_rect_to_widget(overlay.rect, target)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(overlay.color, 2))
            painter.drawRect(rect)
            if not overlay.label:
                continue
            label_width = metrics.horizontalAdvance(overlay.label) + 8
            label_height = metrics.height() + 2
            label_top = rect.top() - label_height
            if label_top < 0:
                label_top = rect.top()
            label_rect = QRectF(rect.left(), label_top, label_width, label_height)
            painter.fillRect(label_rect, overlay.color)
            painter.setPen(QColor("#000000"))
            painter.drawText(label_rect, Qt.AlignmentFlag.AlignCenter, overlay.label)

    def _paint_drawn_box(self, painter: QPainter, target: QRectF) -> None:
        assert self._box_start is not None and self._box_end is not None
        rect = self._image_rect_to_widget(
            QRectF(self._box_start, self._box_end).normalized(), target
        )
        pen = QPen(QColor("#ffd60a"), 2)
        pen.setStyle(Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(rect)

    def _paint_measurement(self, painter: QPainter, target: QRectF) -> None:
        widget_points = [self._image_to_widget(point, target) for point in self._measurement_points]
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("#00e5ff"), 3))
        for first, second in pairwise(widget_points):
            painter.drawLine(first, second)
        painter.setPen(QPen(QColor("#ffffff"), 2))
        painter.setBrush(QColor("#ff3b30"))
        for point in widget_points:
            painter.drawEllipse(point, 5, 5)

    def _length_pixels(self) -> float:
        return sum(
            math.hypot(
                second.x() - first.x(),
                second.y() - first.y(),
            )
            for first, second in pairwise(self._measurement_points)
        )

    def _serialized_points(self) -> tuple[tuple[float, float], ...]:
        return tuple((point.x(), point.y()) for point in self._measurement_points)

    def _emit_changed(self) -> None:
        self.measurement_changed.emit(self._serialized_points(), self._length_pixels())
