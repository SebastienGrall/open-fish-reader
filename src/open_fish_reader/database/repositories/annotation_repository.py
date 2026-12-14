from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from datetime import datetime
from uuid import uuid4

from ...domain.annotation import (
    ANNOTATION_CONFIDENCES,
    ANNOTATION_SOURCES,
    ANNOTATION_STATUSES,
    AnnotationBox,
    AnnotationCondition,
    AnnotationObject,
    BoxGeometry,
    EventAnnotation,
    NonFishClass,
)
from ...domain.station_orientation import VISUAL_DIRECTIONS
from ..migration_v11 import GEOMETRY_ORIGINS


class AnnotationRepository:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection

    # ------------------------------------------------------------------
    # Référentiels
    # ------------------------------------------------------------------

    def list_non_fish_classes(self, active_only: bool = True) -> list[NonFishClass]:
        rows = self.connection.execute(
            f"""
            SELECT * FROM annotation_non_fish_classes
            {"WHERE is_active = 1" if active_only else ""}
            ORDER BY display_order, code
            """
        ).fetchall()
        return [
            NonFishClass(
                id=int(row["id"]),
                code=str(row["code"]),
                label=str(row["label"]),
                display_order=int(row["display_order"]),
                is_active=bool(row["is_active"]),
            )
            for row in rows
        ]

    def list_conditions(self) -> list[AnnotationCondition]:
        rows = self.connection.execute(
            """
            SELECT code, label, display_order FROM annotation_conditions
            WHERE is_active = 1
            ORDER BY display_order, code
            """
        ).fetchall()
        return [
            AnnotationCondition(
                code=str(row["code"]),
                label=str(row["label"]),
                display_order=int(row["display_order"]),
            )
            for row in rows
        ]

    # ------------------------------------------------------------------
    # Niveau séquence
    # ------------------------------------------------------------------

    def get_event_annotation(self, event_id: int) -> EventAnnotation | None:
        row = self.connection.execute(
            "SELECT * FROM event_annotations WHERE event_id = ?",
            (event_id,),
        ).fetchone()
        if row is None:
            return None
        codes = tuple(
            str(condition["condition_code"])
            for condition in self.connection.execute(
                """
                SELECT condition_code FROM event_annotation_conditions
                WHERE event_id = ?
                ORDER BY condition_code
                """,
                (event_id,),
            ).fetchall()
        )
        return EventAnnotation(
            event_id=int(row["event_id"]),
            status=str(row["status"]),
            contains_fish=(None if row["contains_fish"] is None else bool(row["contains_fish"])),
            condition_codes=codes,
            comment=(str(row["comment"]) if row["comment"] is not None else None),
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
        )

    def save_event_annotation(
        self,
        *,
        event_id: int,
        status: str,
        contains_fish: bool | None,
        condition_codes: Iterable[str],
        comment: str | None,
        now: datetime,
    ) -> None:
        """Crée ou remplace l'annotation d'une séquence et ses conditions."""
        if status not in ANNOTATION_STATUSES:
            raise ValueError(f"Statut d'annotation inconnu : {status}")
        self._require_event(event_id)

        codes = sorted(set(condition_codes))
        known = {condition.code for condition in self.list_conditions()}
        unknown = [code for code in codes if code not in known]
        if unknown:
            raise ValueError("Condition inconnue : " + ", ".join(unknown))

        timestamp = now.isoformat(timespec="milliseconds")
        self.connection.execute(
            """
            INSERT INTO event_annotations (
                event_id, status, contains_fish, comment, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(event_id) DO UPDATE SET
                status = excluded.status,
                contains_fish = excluded.contains_fish,
                comment = excluded.comment,
                updated_at = excluded.updated_at
            """,
            (
                event_id,
                status,
                None if contains_fish is None else int(contains_fish),
                comment or None,
                timestamp,
                timestamp,
            ),
        )
        self.connection.execute(
            "DELETE FROM event_annotation_conditions WHERE event_id = ?",
            (event_id,),
        )
        self.connection.executemany(
            """
            INSERT INTO event_annotation_conditions (event_id, condition_code)
            VALUES (?, ?)
            """,
            [(event_id, code) for code in codes],
        )

    # ------------------------------------------------------------------
    # Niveau objet et rectangle
    # ------------------------------------------------------------------

    def create_object(
        self,
        *,
        event_id: int,
        taxon_id: int | None,
        non_fish_class_id: int | None,
        migration_direction: int,
        visual_direction: str | None,
        confidence: str,
        comment: str | None,
        box: BoxGeometry,
        now: datetime,
        passage_id: int | None = None,
        source: str = "manual",
        model_version: str | None = None,
        score: float | None = None,
    ) -> int:
        """Crée un objet et son rectangle dans la transaction courante."""
        self._validate_object(
            taxon_id, non_fish_class_id, migration_direction, visual_direction, confidence
        )
        if source not in ANNOTATION_SOURCES:
            raise ValueError(f"Origine d'annotation inconnue : {source}")
        if score is not None and not 0 <= score <= 1:
            raise ValueError("Le score doit être compris entre 0 et 1.")
        self._require_event(event_id)
        frame_width, frame_height = self._validate_box(event_id, box)

        timestamp = now.isoformat(timespec="milliseconds")
        cursor = self.connection.execute(
            """
            INSERT INTO annotation_objects (
                object_uuid, event_id, taxon_id, non_fish_class_id,
                visual_direction, migration_direction, confidence, passage_id,
                source, model_version, score, comment, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(uuid4()),
                event_id,
                taxon_id,
                non_fish_class_id,
                visual_direction,
                migration_direction,
                confidence,
                passage_id,
                source,
                model_version,
                score,
                comment or None,
                timestamp,
                timestamp,
            ),
        )
        object_id = int(cursor.lastrowid)
        self.connection.execute(
            """
            INSERT INTO annotation_boxes (
                object_id, video_part_id, frame_number, pts, x, y, width, height,
                frame_width, frame_height, source, geometry_origin, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                object_id,
                box.video_part_id,
                box.frame_number,
                box.pts,
                box.x,
                box.y,
                box.width,
                box.height,
                frame_width,
                frame_height,
                source,
                box.geometry_origin,
                timestamp,
                timestamp,
            ),
        )
        return object_id

    def update_object(
        self,
        *,
        object_id: int,
        taxon_id: int | None,
        non_fish_class_id: int | None,
        migration_direction: int,
        visual_direction: str | None,
        confidence: str,
        comment: str | None,
        now: datetime,
    ) -> None:
        self._validate_object(
            taxon_id, non_fish_class_id, migration_direction, visual_direction, confidence
        )
        cursor = self.connection.execute(
            """
            UPDATE annotation_objects
            SET taxon_id = ?, non_fish_class_id = ?, migration_direction = ?,
                visual_direction = ?, confidence = ?, comment = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                taxon_id,
                non_fish_class_id,
                migration_direction,
                visual_direction,
                confidence,
                comment or None,
                now.isoformat(timespec="milliseconds"),
                object_id,
            ),
        )
        if cursor.rowcount != 1:
            raise ValueError("L'objet annoté est introuvable.")

    def update_box(self, box_id: int, box: BoxGeometry, now: datetime) -> None:
        row = self.connection.execute(
            """
            SELECT annotation_objects.event_id
            FROM annotation_boxes
            JOIN annotation_objects ON annotation_objects.id = annotation_boxes.object_id
            WHERE annotation_boxes.id = ?
            """,
            (box_id,),
        ).fetchone()
        if row is None:
            raise ValueError("Le rectangle est introuvable.")
        frame_width, frame_height = self._validate_box(int(row["event_id"]), box)
        self.connection.execute(
            """
            UPDATE annotation_boxes
            SET video_part_id = ?, frame_number = ?, pts = ?, x = ?, y = ?,
                width = ?, height = ?, frame_width = ?, frame_height = ?,
                geometry_origin = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                box.video_part_id,
                box.frame_number,
                box.pts,
                box.x,
                box.y,
                box.width,
                box.height,
                frame_width,
                frame_height,
                box.geometry_origin,
                now.isoformat(timespec="milliseconds"),
                box_id,
            ),
        )

    def delete_object(self, object_id: int) -> None:
        cursor = self.connection.execute(
            "DELETE FROM annotation_objects WHERE id = ?",
            (object_id,),
        )
        if cursor.rowcount != 1:
            raise ValueError("L'objet annoté est introuvable.")

    def get_object(self, object_id: int) -> AnnotationObject | None:
        row = self.connection.execute(
            "SELECT * FROM annotation_objects WHERE id = ?",
            (object_id,),
        ).fetchone()
        if row is None:
            return None
        return self._object_from_row(row, self._boxes_for_objects([object_id]))

    def list_objects_for_event(self, event_id: int) -> list[AnnotationObject]:
        rows = self.connection.execute(
            """
            SELECT * FROM annotation_objects
            WHERE event_id = ?
            ORDER BY id
            """,
            (event_id,),
        ).fetchall()
        boxes = self._boxes_for_objects([int(row["id"]) for row in rows])
        return [self._object_from_row(row, boxes) for row in rows]

    def list_objects_for_video_part(self, video_part_id: int) -> list[AnnotationObject]:
        """Objets ayant au moins un rectangle sur cette partie (surimpression)."""
        rows = self.connection.execute(
            """
            SELECT DISTINCT annotation_objects.*
            FROM annotation_objects
            JOIN annotation_boxes ON annotation_boxes.object_id = annotation_objects.id
            WHERE annotation_boxes.video_part_id = ?
            ORDER BY annotation_objects.id
            """,
            (video_part_id,),
        ).fetchall()
        boxes = self._boxes_for_objects([int(row["id"]) for row in rows])
        return [self._object_from_row(row, boxes) for row in rows]

    # ------------------------------------------------------------------
    # Validation
    # ------------------------------------------------------------------

    @staticmethod
    def _validate_object(
        taxon_id: int | None,
        non_fish_class_id: int | None,
        migration_direction: int,
        visual_direction: str | None,
        confidence: str,
    ) -> None:
        if (taxon_id is None) == (non_fish_class_id is None):
            raise ValueError("Un objet doit avoir soit un taxon, soit une classe non-poisson.")
        if migration_direction not in (-1, 0, 1):
            raise ValueError("Le sens de migration doit valoir -1, 0 ou 1.")
        if visual_direction is not None and visual_direction not in VISUAL_DIRECTIONS:
            raise ValueError(f"Sens visuel inconnu : {visual_direction}")
        if confidence not in ANNOTATION_CONFIDENCES:
            raise ValueError("Niveau de confiance inconnu.")

    def _require_event(self, event_id: int) -> None:
        row = self.connection.execute("SELECT 1 FROM events WHERE id = ?", (event_id,)).fetchone()
        if row is None:
            raise ValueError("L'événement est introuvable.")

    def _validate_box(self, event_id: int, box: BoxGeometry) -> tuple[int, int]:
        """Vérifie le rectangle et renvoie les dimensions de l'image."""
        part = self.connection.execute(
            "SELECT event_id, frame_width, frame_height FROM video_parts WHERE id = ?",
            (box.video_part_id,),
        ).fetchone()
        if part is None:
            raise ValueError("La partie vidéo du rectangle est introuvable.")
        if int(part["event_id"]) != event_id:
            raise ValueError("Le rectangle doit être situé sur une partie de son événement.")
        if box.frame_number < 0:
            raise ValueError("Le numéro d'image est invalide.")
        if box.geometry_origin not in GEOMETRY_ORIGINS:
            raise ValueError(f"Origine de rectangle inconnue : {box.geometry_origin}")

        frame_width = int(part["frame_width"])
        frame_height = int(part["frame_height"])
        if box.width <= 0 or box.height <= 0:
            raise ValueError("Le rectangle doit avoir une largeur et une hauteur positives.")
        if (
            box.x < 0
            or box.y < 0
            or box.x + box.width > frame_width
            or box.y + box.height > frame_height
        ):
            raise ValueError("Le rectangle dépasse les limites de l'image.")
        return frame_width, frame_height

    # ------------------------------------------------------------------
    # Conversion
    # ------------------------------------------------------------------

    def _boxes_for_objects(self, object_ids: list[int]) -> dict[int, list[AnnotationBox]]:
        result: dict[int, list[AnnotationBox]] = {object_id: [] for object_id in object_ids}
        if not object_ids:
            return result
        placeholders = ", ".join("?" for _ in object_ids)
        rows = self.connection.execute(
            f"""
            SELECT * FROM annotation_boxes
            WHERE object_id IN ({placeholders})
            ORDER BY object_id, video_part_id, frame_number
            """,
            tuple(object_ids),
        ).fetchall()
        for row in rows:
            result[int(row["object_id"])].append(
                AnnotationBox(
                    id=int(row["id"]),
                    object_id=int(row["object_id"]),
                    video_part_id=int(row["video_part_id"]),
                    frame_number=int(row["frame_number"]),
                    pts=(int(row["pts"]) if row["pts"] is not None else None),
                    x=float(row["x"]),
                    y=float(row["y"]),
                    width=float(row["width"]),
                    height=float(row["height"]),
                    frame_width=int(row["frame_width"]),
                    frame_height=int(row["frame_height"]),
                    source=str(row["source"]),
                    geometry_origin=str(row["geometry_origin"]),
                )
            )
        return result

    @staticmethod
    def _object_from_row(
        row: sqlite3.Row,
        boxes: dict[int, list[AnnotationBox]],
    ) -> AnnotationObject:
        object_id = int(row["id"])
        return AnnotationObject(
            id=object_id,
            object_uuid=str(row["object_uuid"]),
            event_id=int(row["event_id"]),
            taxon_id=(int(row["taxon_id"]) if row["taxon_id"] is not None else None),
            non_fish_class_id=(
                int(row["non_fish_class_id"]) if row["non_fish_class_id"] is not None else None
            ),
            visual_direction=(
                str(row["visual_direction"]) if row["visual_direction"] is not None else None
            ),
            migration_direction=int(row["migration_direction"]),
            confidence=str(row["confidence"]),
            passage_id=(int(row["passage_id"]) if row["passage_id"] is not None else None),
            source=str(row["source"]),
            model_version=(str(row["model_version"]) if row["model_version"] is not None else None),
            score=(float(row["score"]) if row["score"] is not None else None),
            comment=(str(row["comment"]) if row["comment"] is not None else None),
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
            boxes=tuple(boxes.get(object_id, ())),
        )
