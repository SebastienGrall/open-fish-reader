from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from uuid import uuid4

from ...domain.device_period import STOP_TYPES, DevicePeriod, DevicePeriodValue


def _iso(moment: datetime | None) -> str | None:
    return moment.isoformat(timespec="milliseconds") if moment is not None else None


class DevicePeriodRepository:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection

    def list_for_station(self, station_id: int) -> list[DevicePeriod]:
        rows = self.connection.execute(
            "SELECT * FROM device_periods WHERE station_id = ? ORDER BY started_at, id",
            (station_id,),
        ).fetchall()
        return [self._from_row(row) for row in rows]

    def get(self, period_id: int) -> DevicePeriod | None:
        row = self.connection.execute(
            "SELECT * FROM device_periods WHERE id = ?", (period_id,)
        ).fetchone()
        return self._from_row(row) if row is not None else None

    def create(self, station_id: int, value: DevicePeriodValue, now: datetime) -> int:
        self._validate(value)
        timestamp = now.isoformat(timespec="milliseconds")
        cursor = self.connection.execute(
            """
            INSERT INTO device_periods (
                period_uuid, station_id, stop_type, started_at, ended_at,
                on_crossing_device, on_counting_device, comment, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(uuid4()),
                station_id,
                value.stop_type,
                _iso(value.started_at),
                _iso(value.ended_at),
                int(value.on_crossing_device),
                int(value.on_counting_device),
                value.comment,
                timestamp,
                timestamp,
            ),
        )
        return int(cursor.lastrowid)

    def update(self, period_id: int, value: DevicePeriodValue, now: datetime) -> None:
        self._validate(value)
        cursor = self.connection.execute(
            """
            UPDATE device_periods
            SET stop_type = ?, started_at = ?, ended_at = ?, on_crossing_device = ?,
                on_counting_device = ?, comment = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                value.stop_type,
                _iso(value.started_at),
                _iso(value.ended_at),
                int(value.on_crossing_device),
                int(value.on_counting_device),
                value.comment,
                now.isoformat(timespec="milliseconds"),
                period_id,
            ),
        )
        if cursor.rowcount != 1:
            raise ValueError("La période est introuvable.")
        self._mark_modified(period_id, now)

    def delete(self, period_id: int, now: datetime) -> None:
        period = self.get(period_id)
        if period is None:
            return
        self.connection.execute("DELETE FROM device_periods WHERE id = ?", (period_id,))
        self.connection.execute(
            """
            UPDATE device_period_exports SET change_kind = 'deleted', changed_at = ?
            WHERE period_uuid = ?
            """,
            (now.isoformat(timespec="seconds"), period.period_uuid),
        )

    @staticmethod
    def _validate(value: DevicePeriodValue) -> None:
        if value.stop_type not in STOP_TYPES:
            raise ValueError("Type d'arrêt inconnu.")
        if value.ended_at is not None and value.ended_at <= value.started_at:
            raise ValueError("La fin de la période doit suivre son début.")
        if not (value.on_crossing_device or value.on_counting_device):
            raise ValueError("Choisissez au moins un dispositif (franchissement ou comptage).")

    # Suivi des exports vers STACOMI ----------------------------------------

    def exports(self, period_uuid: str) -> list[sqlite3.Row]:
        return self.connection.execute(
            "SELECT * FROM device_period_exports WHERE period_uuid = ? ORDER BY dis_identifiant",
            (period_uuid,),
        ).fetchall()

    def exported_keys(self, database_label: str) -> set[tuple[str, int]]:
        rows = self.connection.execute(
            """
            SELECT period_uuid, dis_identifiant FROM device_period_exports
            WHERE database_label = ?
            """,
            (database_label,),
        )
        return {(row[0], int(row[1])) for row in rows}

    def record_export(
        self,
        period: DevicePeriod,
        database_label: str,
        dis_identifiant: int,
        now: datetime,
    ) -> None:
        self.connection.execute(
            """
            INSERT INTO device_period_exports (
                period_uuid, database_label, dis_identifiant, exported_values, exported_at
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (
                period.period_uuid,
                database_label,
                dis_identifiant,
                json.dumps(period.snapshot(), ensure_ascii=False, sort_keys=True),
                now.isoformat(timespec="seconds"),
            ),
        )

    def _mark_modified(self, period_id: int, now: datetime) -> None:
        period = self.get(period_id)
        if period is None:
            return
        current = period.snapshot()
        for row in self.exports(period.period_uuid):
            changed = current != json.loads(row["exported_values"])
            if changed and row["change_kind"] is None:
                self.connection.execute(
                    """
                    UPDATE device_period_exports SET change_kind = 'modified', changed_at = ?
                    WHERE id = ?
                    """,
                    (now.isoformat(timespec="seconds"), row["id"]),
                )
            elif not changed and row["change_kind"] == "modified":
                self.connection.execute(
                    """
                    UPDATE device_period_exports SET change_kind = NULL, changed_at = NULL
                    WHERE id = ?
                    """,
                    (row["id"],),
                )

    def list_changed(self) -> list[sqlite3.Row]:
        return self.connection.execute(
            """
            SELECT * FROM device_period_exports
            WHERE change_kind IS NOT NULL ORDER BY changed_at
            """
        ).fetchall()

    def acknowledge(self, export_ids: list[int]) -> None:
        for export_id in export_ids:
            row = self.connection.execute(
                "SELECT period_uuid, change_kind FROM device_period_exports WHERE id = ?",
                (export_id,),
            ).fetchone()
            if row is None:
                continue
            period_row = self.connection.execute(
                "SELECT * FROM device_periods WHERE period_uuid = ?", (row["period_uuid"],)
            ).fetchone()
            if row["change_kind"] == "deleted" or period_row is None:
                self.connection.execute(
                    "DELETE FROM device_period_exports WHERE id = ?", (export_id,)
                )
                continue
            snapshot = self._from_row(period_row).snapshot()
            self.connection.execute(
                """
                UPDATE device_period_exports
                SET exported_values = ?, change_kind = NULL, changed_at = NULL
                WHERE id = ?
                """,
                (json.dumps(snapshot, ensure_ascii=False, sort_keys=True), export_id),
            )

    @staticmethod
    def _from_row(row: sqlite3.Row) -> DevicePeriod:
        return DevicePeriod(
            id=int(row["id"]),
            period_uuid=str(row["period_uuid"]),
            station_id=int(row["station_id"]),
            stop_type=str(row["stop_type"]),
            started_at=datetime.fromisoformat(row["started_at"]),
            ended_at=datetime.fromisoformat(row["ended_at"]) if row["ended_at"] else None,
            on_crossing_device=bool(row["on_crossing_device"]),
            on_counting_device=bool(row["on_counting_device"]),
            comment=row["comment"],
        )
