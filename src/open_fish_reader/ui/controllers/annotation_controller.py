from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QObject, QPoint, QPointF, QRectF, QSettings, Signal, Slot
from PySide6.QtGui import QAction, QColor
from PySide6.QtWidgets import QDialog, QMenu, QMessageBox, QWidget

from ...domain.annotation import AnnotationObject, BoxGeometry, EventAnnotation, NonFishClass
from ...domain.indexed_video_part import IndexedVideoPart
from ...domain.taxon import Taxon
from ...services.annotation_service import AnnotationObjectValue, AnnotationService
from ...video.frame import DecodedFrame
from ...video.motion_trace import (
    DetectionBlob,
    MotionTrace,
    MotionTraceError,
    load_motion_trace,
    trace_path_for,
)
from ..dialogs.annotation_object_dialog import AnnotationObjectDialog
from ..widgets.video_widget import AnnotationOverlay, VideoWidget

logger = logging.getLogger(__name__)

FISH_COLOR = QColor("#30d158")
NON_FISH_COLOR = QColor("#ff9f0a")
DIRECTION_SYMBOLS = {1: "+", -1: "−", 0: "0"}
SETTINGS_SHOW_DETECTIONS = "annotation/show_counter_detections"


@dataclass(slots=True)
class _PendingBox:
    """Image et partie figées au moment où l'opérateur commence le tracé."""

    part: IndexedVideoPart
    frame: DecodedFrame


class AnnotationController(QObject):
    """Annotation pour l'apprentissage, pilotée par le clic droit sur la vidéo.

    Le contrôleur ne connaît de la fenêtre principale que trois rappels :
    mettre la lecture en pause, afficher un message et l'image courante.
    """

    # Identifiant d'événement, statut (None si non annotée), contient un poisson.
    event_annotation_changed = Signal(int, object, object)

    def __init__(
        self,
        parent_widget: QWidget,
        video_widget: VideoWidget,
        pause_playback: Callable[[], None],
        show_message: Callable[[str], None],
    ) -> None:
        super().__init__(parent_widget)
        self._parent_widget = parent_widget
        self._video_widget = video_widget
        self._pause_playback = pause_playback
        self._show_message = show_message
        self._service = AnnotationService()

        self._database_path: Path | None = None
        self._station_id: int | None = None
        self._taxa: list[Taxon] = []
        self._non_fish_classes: list[NonFishClass] = []
        self._current_part: IndexedVideoPart | None = None
        self._current_frame: DecodedFrame | None = None
        self._part_objects: list[AnnotationObject] = []
        self._pending_box: _PendingBox | None = None
        self._last_class: tuple[int | None, int | None] | None = None
        # Trace de détection du Counter de la partie courante.
        self._trace: MotionTrace | None = None
        self._trace_message = ""
        self._detections_visible = bool(
            QSettings().value(SETTINGS_SHOW_DETECTIONS, True, type=bool)
        )
        # Remplaçable par les tests : ouvre le menu de façon modale.
        self.exec_menu: Callable[[QMenu, QPoint], object] = lambda menu, position: menu.exec(
            position
        )

        video_widget.context_menu_requested.connect(self._show_context_menu)
        video_widget.box_drawn.connect(self._box_drawn)
        video_widget.box_drawing_cancelled.connect(self._box_drawing_cancelled)

    # ------------------------------------------------------------------
    # Contexte fourni par la fenêtre principale
    # ------------------------------------------------------------------

    def set_station(self, database_path: Path | None, station_id: int | None) -> None:
        self._database_path = database_path
        self._station_id = station_id
        self._current_part = None
        self._current_frame = None
        self._part_objects = []
        self._pending_box = None
        self._last_class = None
        self._trace = None
        self._trace_message = ""
        self._non_fish_classes = (
            self._service.list_non_fish_classes(database_path) if database_path else []
        )
        self._refresh_overlays()

    def set_taxa(self, taxa: list[Taxon]) -> None:
        self._taxa = list(taxa)
        self._refresh_overlays()

    def set_current_part(self, part: IndexedVideoPart | None) -> None:
        self._video_widget.cancel_box_drawing()
        self._current_part = part
        self._current_frame = None
        self._load_trace(part)
        self._reload_part_objects()

    def set_current_frame(self, frame: DecodedFrame | None) -> None:
        self._current_frame = frame
        self._refresh_overlays()

    @property
    def trace(self) -> MotionTrace | None:
        return self._trace

    @property
    def detections_visible(self) -> bool:
        return self._detections_visible

    def set_detections_visible(self, visible: bool) -> None:
        self._detections_visible = visible
        QSettings().setValue(SETTINGS_SHOW_DETECTIONS, visible)
        self._refresh_detections()

    def _load_trace(self, part: IndexedVideoPart | None) -> None:
        """Trace du Counter voisine de la vidéo ; facultative (Counter ≥ 1.2.0)."""
        self._trace = None
        self._trace_message = ""
        if part is None:
            return
        path = trace_path_for(part.video_path)
        if not path.is_file():
            self._trace_message = "aucune trace pour cette vidéo"
            return
        try:
            self._trace = load_motion_trace(path, part.frame_width, part.frame_height)
        except MotionTraceError as error:
            logger.warning("Trace de détection ignorée : %s", error)
            self._trace_message = "trace illisible (voir le journal)"
            return
        logger.info(
            "Trace de détection chargée : %s (%s image(s) avec zones)",
            path.name,
            self._trace.frames_with_blobs,
        )

    # ------------------------------------------------------------------
    # Menu contextuel
    # ------------------------------------------------------------------

    @Slot(QPoint, object, object)
    def _show_context_menu(
        self,
        global_position: QPoint,
        object_id: int | None,
        image_point: QPointF | None = None,
    ) -> None:
        if self._database_path is None or self._current_part is None:
            return
        if self._current_frame is None:
            return

        self._pause_playback()
        part = self._current_part
        event_annotation = self._service.get_event_annotation(self._database_path, part.event_id)
        event_objects = self._service.list_objects_for_event(self._database_path, part.event_id)
        fish_count = sum(1 for item in event_objects if item.is_fish)
        conditions = self._service.list_conditions(self._database_path)

        menu = QMenu(self._parent_widget)
        header = menu.addAction(self._event_state_label(event_annotation, len(event_objects)))
        header.setEnabled(False)
        menu.addSeparator()

        if object_id is not None:
            menu.addAction("Modifier l'objet…", lambda: self._edit_object(object_id))
            menu.addAction("Supprimer l'objet", lambda: self._delete_object(object_id))
            menu.addSeparator()

        blob = self._blob_at(image_point)
        if blob is not None:
            menu.addAction(
                f"Annoter la zone détectée ({blob.width:.0f} × {blob.height:.0f} px)…",
                lambda: self._annotate_blob(blob),
            )
        menu.addAction("Entourer un objet…", self._start_box)
        menu.addSeparator()

        completed = event_annotation is not None and event_annotation.status == "completed"
        if completed:
            menu.addAction("Reprendre l'annotation de la séquence", self._reopen_event)
        else:
            if fish_count:
                label = f"Terminer la séquence : {fish_count} poisson(s) annoté(s)"
            else:
                label = "Terminer la séquence : sans poisson"
            menu.addAction(label, lambda: self._complete_event(uncertain=False))
            if not fish_count:
                menu.addAction(
                    "Terminer la séquence : présence de poisson incertaine",
                    lambda: self._complete_event(uncertain=True),
                )

        conditions_menu = menu.addMenu("Conditions de la séquence")
        active_codes = set(event_annotation.condition_codes) if event_annotation else set()
        for condition in conditions:
            action = QAction(condition.label, conditions_menu)
            action.setCheckable(True)
            action.setChecked(condition.code in active_codes)
            action.toggled.connect(
                lambda checked, code=condition.code: self._set_condition(code, checked)
            )
            conditions_menu.addAction(action)

        menu.addSeparator()
        visibility = menu.addAction("Afficher les annotations")
        visibility.setCheckable(True)
        visibility.setChecked(self._video_widget.annotations_visible)
        visibility.toggled.connect(self._video_widget.set_annotations_visible)
        if self._trace is not None:
            detections = menu.addAction("Afficher les zones de détection du Counter")
            detections.setCheckable(True)
            detections.setChecked(self._detections_visible)
            detections.toggled.connect(self.set_detections_visible)
        else:
            unavailable = menu.addAction(f"Zones de détection : {self._trace_message}")
            unavailable.setEnabled(False)

        self.exec_menu(menu, global_position)

    @staticmethod
    def _event_state_label(annotation: EventAnnotation | None, object_count: int) -> str:
        if annotation is None:
            return "Séquence non annotée"
        if annotation.status == "in_progress":
            return f"Annotation en cours ({object_count} objet(s))"
        if annotation.contains_fish is True:
            return f"Séquence terminée : avec poisson ({object_count} objet(s))"
        if annotation.contains_fish is False:
            return f"Séquence terminée : sans poisson ({object_count} objet(s))"
        return "Séquence terminée : présence de poisson incertaine"

    # ------------------------------------------------------------------
    # Objets
    # ------------------------------------------------------------------

    def _start_box(self) -> None:
        if self._current_part is None or self._current_frame is None:
            return
        if not self._video_widget.start_box_drawing():
            return
        self._pending_box = _PendingBox(self._current_part, self._current_frame)
        self._show_message(
            "Annotation : tracez un rectangle autour de l'objet (glisser). Échap pour annuler."
        )

    @Slot(QRectF)
    def _box_drawn(self, rect: QRectF) -> None:
        pending = self._pending_box
        self._pending_box = None
        if pending is None:
            return
        self._annotate_rect(pending, rect, "drawn")

    def _blob_at(self, image_point: QPointF | None) -> DetectionBlob | None:
        # Seules les zones affichées sont proposées.
        if not self._detections_visible:
            return None
        if image_point is None or self._trace is None or self._current_frame is None:
            return None
        return self._trace.blob_at(
            self._current_frame.frame_number, image_point.x(), image_point.y()
        )

    def _annotate_blob(self, blob: DetectionBlob) -> None:
        if self._current_part is None or self._current_frame is None:
            return
        pending = _PendingBox(self._current_part, self._current_frame)
        rect = QRectF(blob.x, blob.y, blob.width, blob.height)
        self._annotate_rect(pending, rect, "counter_detector")

    def _annotate_rect(self, pending: _PendingBox, rect: QRectF, geometry_origin: str) -> None:
        """Ouvre la fiche de l'objet puis enregistre l'objet et son rectangle."""
        if self._database_path is None or self._station_id is None:
            return

        initial = None
        if self._last_class is not None:
            initial = AnnotationObjectValue(
                taxon_id=self._last_class[0],
                non_fish_class_id=self._last_class[1],
                migration_direction=0,
                confidence="certain",
                comment=None,
            )
        dialog = AnnotationObjectDialog(
            self._taxa,
            self._non_fish_classes,
            pending.frame.image.copy(rect.toAlignedRect()),
            initial_value=initial,
            parent=self._parent_widget,
            # Le sens n'est jamais présélectionné pour un nouvel objet.
            preselect_direction=False,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            self._show_message("Annotation annulée.")
            return

        value = dialog.value()
        box = BoxGeometry(
            video_part_id=pending.part.id,
            frame_number=pending.frame.frame_number,
            pts=pending.frame.pts,
            x=rect.x(),
            y=rect.y(),
            width=rect.width(),
            height=rect.height(),
            geometry_origin=geometry_origin,
        )
        try:
            result = self._service.create_object(
                self._database_path,
                station_id=self._station_id,
                event_id=pending.part.event_id,
                value=value,
                box=box,
                observed_at=pending.frame.absolute_timestamp,
            )
        except (ValueError, sqlite3.Error) as error:
            logger.exception("Création d'objet annoté impossible")
            QMessageBox.critical(self._parent_widget, "Annotation impossible", str(error))
            return

        self._last_class = (value.taxon_id, value.non_fish_class_id)
        logger.info(
            "Objet annoté : id=%s video_part_id=%s frame=%s taxon=%s non_poisson=%s sens=%s "
            "rectangle=%s",
            result.object_id,
            pending.part.id,
            pending.frame.frame_number,
            value.taxon_id,
            value.non_fish_class_id,
            value.migration_direction,
            geometry_origin,
        )
        self._reload_part_objects()
        self._show_message(self._saved_message(value, result.orientation_known))

    @Slot()
    def _box_drawing_cancelled(self) -> None:
        self._pending_box = None
        self._show_message("Tracé annulé.")

    def _edit_object(self, object_id: int) -> None:
        if self._database_path is None or self._station_id is None:
            return
        item = next((obj for obj in self._part_objects if obj.id == object_id), None)
        if item is None or not item.boxes or self._current_frame is None:
            return
        box = item.boxes[0]
        current = AnnotationObjectValue(
            taxon_id=item.taxon_id,
            non_fish_class_id=item.non_fish_class_id,
            migration_direction=item.migration_direction,
            confidence=item.confidence,
            comment=item.comment,
        )
        preview = self._current_frame.image.copy(
            QRectF(box.x, box.y, box.width, box.height).toAlignedRect()
        )
        dialog = AnnotationObjectDialog(
            self._taxa,
            self._non_fish_classes,
            preview,
            initial_value=current,
            parent=self._parent_widget,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        value = dialog.value()
        try:
            result = self._service.update_object(
                self._database_path,
                station_id=self._station_id,
                object_id=object_id,
                value=value,
                observed_at=self._current_frame.absolute_timestamp,
            )
        except (ValueError, sqlite3.Error) as error:
            logger.exception("Modification d'objet annoté impossible")
            QMessageBox.critical(self._parent_widget, "Modification impossible", str(error))
            return
        self._reload_part_objects()
        self._show_message(self._saved_message(value, result.orientation_known))

    def _delete_object(self, object_id: int) -> None:
        if self._database_path is None:
            return
        answer = QMessageBox.question(
            self._parent_widget,
            "Supprimer l'objet",
            "Supprimer cet objet annoté et son rectangle ?",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self._service.delete_object(self._database_path, object_id)
        except (ValueError, sqlite3.Error) as error:
            QMessageBox.critical(self._parent_widget, "Suppression impossible", str(error))
            return
        self._reload_part_objects()
        self._show_message("Objet annoté supprimé.")

    # ------------------------------------------------------------------
    # Séquence
    # ------------------------------------------------------------------

    def _complete_event(self, *, uncertain: bool) -> None:
        if self._database_path is None or self._current_part is None:
            return
        contains_fish = self._service.complete_event(
            self._database_path,
            self._current_part.event_id,
            fish_presence_uncertain=uncertain,
        )
        labels = {True: "avec poisson", False: "sans poisson", None: "présence incertaine"}
        self._notify_event_changed()
        self._show_message(f"Séquence terminée : {labels[contains_fish]}.")

    def _reopen_event(self) -> None:
        if self._database_path is None or self._current_part is None:
            return
        self._service.reopen_event(self._database_path, self._current_part.event_id)
        self._notify_event_changed()
        self._show_message("Annotation de la séquence reprise.")

    def _set_condition(self, code: str, enabled: bool) -> None:
        if self._database_path is None or self._current_part is None:
            return
        self._service.set_condition(self._database_path, self._current_part.event_id, code, enabled)
        self._notify_event_changed()

    # ------------------------------------------------------------------
    # Surimpression
    # ------------------------------------------------------------------

    def _reload_part_objects(self) -> None:
        if self._database_path is None or self._current_part is None:
            self._part_objects = []
        else:
            self._part_objects = self._service.list_objects_for_video_part(
                self._database_path, self._current_part.id
            )
            self._notify_event_changed()
        self._refresh_overlays()

    def _notify_event_changed(self) -> None:
        """Transmet l'état d'annotation de la séquence courante à la liste."""
        if self._database_path is None or self._current_part is None:
            return
        event_id = self._current_part.event_id
        annotation = self._service.get_event_annotation(self._database_path, event_id)
        self.event_annotation_changed.emit(
            event_id,
            annotation.status if annotation else None,
            annotation.contains_fish if annotation else None,
        )

    def _refresh_detections(self) -> None:
        frame = self._current_frame
        if not self._detections_visible or self._trace is None or frame is None:
            self._video_widget.set_detection_boxes([])
            return
        self._video_widget.set_detection_boxes(
            [
                QRectF(blob.x, blob.y, blob.width, blob.height)
                for blob in self._trace.blobs_at(frame.frame_number)
            ]
        )

    def _refresh_overlays(self) -> None:
        self._refresh_detections()
        part = self._current_part
        frame = self._current_frame
        if part is None or frame is None:
            self._video_widget.set_annotation_overlays([])
            return
        overlays = [
            AnnotationOverlay(
                object_id=item.id,
                rect=QRectF(box.x, box.y, box.width, box.height),
                color=FISH_COLOR if item.is_fish else NON_FISH_COLOR,
                label=f"{self._class_code(item)} {DIRECTION_SYMBOLS[item.migration_direction]}",
            )
            for item in self._part_objects
            for box in item.boxes
            if box.video_part_id == part.id and box.frame_number == frame.frame_number
        ]
        self._video_widget.set_annotation_overlays(overlays)

    def _class_code(self, item: AnnotationObject) -> str:
        if item.taxon_id is not None:
            taxon = next((taxon for taxon in self._taxa if taxon.id == item.taxon_id), None)
            return taxon.tax_code if taxon else f"taxon {item.taxon_id}"
        other = next(
            (cls for cls in self._non_fish_classes if cls.id == item.non_fish_class_id), None
        )
        return other.code if other else "?"

    def _saved_message(self, value: AnnotationObjectValue, orientation_known: bool) -> str:
        message = "Objet annoté enregistré."
        if not orientation_known:
            message += (
                " Orientation de la station non renseignée : sens visuel inconnu "
                "(Configuration > Orientation de la station)."
            )
        return message
