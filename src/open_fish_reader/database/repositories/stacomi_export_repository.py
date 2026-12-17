from __future__ import annotations

import json
import sqlite3
from datetime import datetime

from ...stacomi.plan import passage_snapshot

_PASSAGE_COLUMNS = """
    passages.id, passages.passage_uuid, passages.observed_at, passages.individual_count,
    passages.direction, passages.confidence, passages.needs_review, passages.length_mm,
    passages.comment, passages.glass_position, passages.length_pixels,
    passages.calibration_id, taxa.tax_code, taxa.common_name, taxa.sandre_code, taxa.stage_code,
    video_parts.video_file_name, size_calibrations.precision_mm
"""


class StacomiExportRepository:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection

    def list_passages(
        self, station_id: int, start_at: datetime, end_at: datetime
    ) -> list[sqlite3.Row]:
        return self.connection.execute(
            f"""
            SELECT {_PASSAGE_COLUMNS}
            FROM passages
            JOIN taxa ON taxa.id = passages.taxon_id
            JOIN video_parts ON video_parts.id = passages.video_part_id
            LEFT JOIN size_calibrations ON size_calibrations.id = passages.calibration_id
            WHERE passages.station_id = ? AND passages.observed_at >= ?
              AND passages.observed_at < ?
            ORDER BY passages.observed_at, passages.id
            """,
            (
                station_id,
                start_at.isoformat(timespec="milliseconds"),
                end_at.isoformat(timespec="milliseconds"),
            ),
        ).fetchall()

    def exported_uuids(self, database_label: str) -> set[str]:
        rows = self.connection.execute(
            "SELECT passage_uuid FROM stacomi_exports WHERE database_label = ?",
            (database_label,),
        )
        return {row[0] for row in rows}

    def operation_ids(self, database_label: str, dc_identifiant: int) -> set[int]:
        rows = self.connection.execute(
            """
            SELECT DISTINCT ope_identifiant FROM stacomi_exports
            WHERE database_label = ? AND dc_identifiant = ?
            """,
            (database_label, dc_identifiant),
        )
        return {int(row[0]) for row in rows}

    def record(
        self,
        *,
        passage_uuid: str,
        database_label: str,
        dc_identifiant: int,
        ope_identifiant: int,
        lot_identifiant: int,
        sub_lot_identifiant: int | None,
        exported_values: dict[str, object],
        now: datetime,
    ) -> None:
        self.connection.execute(
            """
            INSERT INTO stacomi_exports (
                passage_uuid, database_label, dc_identifiant, ope_identifiant,
                lot_identifiant, sub_lot_identifiant, exported_values, exported_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                passage_uuid,
                database_label,
                dc_identifiant,
                ope_identifiant,
                lot_identifiant,
                sub_lot_identifiant,
                json.dumps(exported_values, ensure_ascii=False, sort_keys=True),
                now.isoformat(timespec="seconds"),
            ),
        )

    def exports_for_passages(self, passage_ids: list[int]) -> list[sqlite3.Row]:
        if not passage_ids:
            return []
        placeholders = ", ".join("?" for _ in passage_ids)
        return self.connection.execute(
            f"""
            SELECT stacomi_exports.*, passages.id AS passage_id
            FROM stacomi_exports
            JOIN passages ON passages.passage_uuid = stacomi_exports.passage_uuid
            WHERE passages.id IN ({placeholders})
            ORDER BY stacomi_exports.ope_identifiant
            """,
            tuple(passage_ids),
        ).fetchall()

    def current_snapshot(self, passage_uuid: str) -> dict[str, object] | None:
        row = self.connection.execute(
            f"""
            SELECT {_PASSAGE_COLUMNS}
            FROM passages
            JOIN taxa ON taxa.id = passages.taxon_id
            JOIN video_parts ON video_parts.id = passages.video_part_id
            LEFT JOIN size_calibrations ON size_calibrations.id = passages.calibration_id
            WHERE passages.passage_uuid = ?
            """,
            (passage_uuid,),
        ).fetchone()
        if row is None:
            return None
        return passage_snapshot(
            row["observed_at"],
            row["tax_code"],
            row["individual_count"],
            row["direction"],
            row["confidence"],
            bool(row["needs_review"]),
            row["length_mm"],
            row["comment"],
        )

    def mark_modified(self, passage_uuids: list[str], now: datetime) -> None:
        """Après une modification : signale les exports dont les valeurs ont changé
        (et retire le signalement si les valeurs exportées sont revenues)."""
        for passage_uuid in passage_uuids:
            current = self.current_snapshot(passage_uuid)
            rows = self.connection.execute(
                """
                SELECT id, exported_values, change_kind FROM stacomi_exports
                WHERE passage_uuid = ?
                """,
                (passage_uuid,),
            ).fetchall()
            for row in rows:
                changed = current != json.loads(row["exported_values"])
                if changed and row["change_kind"] is None:
                    self.connection.execute(
                        """
                        UPDATE stacomi_exports SET change_kind = 'modified', changed_at = ?
                        WHERE id = ?
                        """,
                        (now.isoformat(timespec="seconds"), row["id"]),
                    )
                elif not changed and row["change_kind"] == "modified":
                    self.connection.execute(
                        """
                        UPDATE stacomi_exports SET change_kind = NULL, changed_at = NULL
                        WHERE id = ?
                        """,
                        (row["id"],),
                    )

    def mark_deleted(self, passage_uuids: list[str], now: datetime) -> None:
        for passage_uuid in passage_uuids:
            self.connection.execute(
                """
                UPDATE stacomi_exports SET change_kind = 'deleted', changed_at = ?
                WHERE passage_uuid = ?
                """,
                (now.isoformat(timespec="seconds"), passage_uuid),
            )

    def list_changed(self) -> list[sqlite3.Row]:
        return self.connection.execute(
            """
            SELECT * FROM stacomi_exports
            WHERE change_kind IS NOT NULL
            ORDER BY changed_at, ope_identifiant
            """
        ).fetchall()

    def acknowledge(self, export_ids: list[int]) -> None:
        """Changement reporté dans STACOMI : les valeurs actuelles deviennent
        les valeurs exportées ; une suppression retire la ligne."""
        for export_id in export_ids:
            row = self.connection.execute(
                "SELECT passage_uuid, change_kind FROM stacomi_exports WHERE id = ?",
                (export_id,),
            ).fetchone()
            if row is None:
                continue
            current = self.current_snapshot(row["passage_uuid"])
            if row["change_kind"] == "deleted" or current is None:
                self.connection.execute("DELETE FROM stacomi_exports WHERE id = ?", (export_id,))
                continue
            self.connection.execute(
                """
                UPDATE stacomi_exports
                SET exported_values = ?, change_kind = NULL, changed_at = NULL
                WHERE id = ?
                """,
                (json.dumps(current, ensure_ascii=False, sort_keys=True), export_id),
            )
