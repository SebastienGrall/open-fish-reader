"""Périodes d'arrêt ou de dysfonctionnement des dispositifs (une connexion par appel)."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from ..database.connection import open_database
from ..database.repositories.device_period_repository import DevicePeriodRepository
from ..domain.device_period import DevicePeriod, DevicePeriodValue


class DevicePeriodService:
    def list_for_station(self, database_path: Path, station_id: int) -> list[DevicePeriod]:
        connection = open_database(database_path)
        try:
            return DevicePeriodRepository(connection).list_for_station(station_id)
        finally:
            connection.close()

    def create(self, database_path: Path, station_id: int, value: DevicePeriodValue) -> int:
        connection = open_database(database_path)
        try:
            with connection:
                return DevicePeriodRepository(connection).create(
                    station_id, value, datetime.now().astimezone()
                )
        finally:
            connection.close()

    def update(self, database_path: Path, period_id: int, value: DevicePeriodValue) -> None:
        connection = open_database(database_path)
        try:
            with connection:
                DevicePeriodRepository(connection).update(
                    period_id, value, datetime.now().astimezone()
                )
        finally:
            connection.close()

    def delete(self, database_path: Path, period_id: int) -> None:
        connection = open_database(database_path)
        try:
            with connection:
                DevicePeriodRepository(connection).delete(period_id, datetime.now().astimezone())
        finally:
            connection.close()

    def exports(self, database_path: Path, period: DevicePeriod) -> list[dict[str, object]]:
        """Exports de la période vers STACOMI (pour avertir avant une modification)."""
        connection = open_database(database_path)
        try:
            return [
                dict(row) for row in DevicePeriodRepository(connection).exports(period.period_uuid)
            ]
        finally:
            connection.close()

    def list_changed(self, database_path: Path) -> list[dict[str, object]]:
        connection = open_database(database_path)
        try:
            return [dict(row) for row in DevicePeriodRepository(connection).list_changed()]
        finally:
            connection.close()

    def acknowledge(self, database_path: Path, export_ids: list[int]) -> None:
        connection = open_database(database_path)
        try:
            with connection:
                DevicePeriodRepository(connection).acknowledge(export_ids)
        finally:
            connection.close()


def periods_at(periods: list[DevicePeriod], moment: datetime) -> list[DevicePeriod]:
    """Périodes qui couvrent l'instant (une période en cours couvre tout ce qui suit son début)."""
    return [period for period in periods if period.covers(moment)]


def banner_text(periods: list[DevicePeriod], moment: datetime) -> tuple[str, bool] | None:
    """Texte du bandeau affiché près de la vidéo, et s'il signale une période en cours."""
    current = periods_at(periods, moment)
    if not current:
        return None
    lines = []
    for period in current:
        devices = " + ".join(
            name
            for name, used in (
                ("passe", period.on_crossing_device),
                ("comptage", period.on_counting_device),
            )
            if used
        )
        comment = f" – {period.comment}" if period.comment else ""
        start = period.started_at.astimezone()
        if period.is_open:
            lines.append(
                f"⚠ {period.label} ({devices}) en cours depuis le {start:%d/%m/%Y %H:%M:%S}"
                f"{comment} : pensez à terminer la période."
            )
        else:
            end = period.ended_at.astimezone()
            lines.append(
                f"{period.label} ({devices}) du {start:%d/%m/%Y %H:%M:%S} "
                f"au {end:%d/%m/%Y %H:%M:%S}{comment}"
            )
    return "\n".join(lines), any(period.is_open for period in current)
