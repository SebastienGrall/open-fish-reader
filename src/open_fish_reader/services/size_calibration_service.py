from __future__ import annotations

from datetime import datetime
from pathlib import Path

from ..database.connection import open_database
from ..database.repositories.size_calibration_repository import SizeCalibrationRepository
from ..database.repositories.stacomi_export_repository import StacomiExportRepository
from ..domain.size_calibration import SizeCalibration
from ..ui.dialogs.size_calibration_editor_dialog import SizeCalibrationValue
from .stacomi_export_service import mark_passages_modified


class SizeCalibrationService:
    def list_for_station(self, database_path: Path, station_id: int) -> list[SizeCalibration]:
        connection = open_database(database_path)
        try:
            return SizeCalibrationRepository(connection).list_for_station(station_id)
        finally:
            connection.close()

    def create(self, database_path: Path, station_id: int, value: SizeCalibrationValue) -> int:
        connection = open_database(database_path)
        try:
            with connection:
                return SizeCalibrationRepository(connection).create(
                    station_id=station_id,
                    valid_from=value.valid_from,
                    near_mm_per_pixel=value.near_mm_per_pixel,
                    middle_mm_per_pixel=value.middle_mm_per_pixel,
                    far_mm_per_pixel=value.far_mm_per_pixel,
                    comment=value.comment,
                    now=datetime.now().astimezone(),
                    precision_mm=value.precision_mm,
                )
        finally:
            connection.close()

    def usage(self, database_path: Path, calibration_id: int) -> tuple[int, int]:
        """(passages mesurés avec la relation, dont exportés vers STACOMI)."""
        connection = open_database(database_path)
        try:
            ids = SizeCalibrationRepository(connection).measured_passage_ids(calibration_id)
            exported = StacomiExportRepository(connection).exports_for_passages(ids)
            return len(ids), len({int(row["passage_id"]) for row in exported})
        finally:
            connection.close()

    def update(self, database_path: Path, calibration_id: int, value: SizeCalibrationValue) -> int:
        """Corrige une relation et recalcule les tailles ; renvoie le nombre de
        passages dont la taille a changé (signalés si déjà exportés vers STACOMI)."""
        connection = open_database(database_path)
        try:
            with connection:
                changed = SizeCalibrationRepository(connection).update_values(
                    calibration_id,
                    near_mm_per_pixel=value.near_mm_per_pixel,
                    middle_mm_per_pixel=value.middle_mm_per_pixel,
                    far_mm_per_pixel=value.far_mm_per_pixel,
                    precision_mm=value.precision_mm,
                    comment=value.comment,
                    now=datetime.now().astimezone(),
                )
                mark_passages_modified(connection, changed)
                return len(changed)
        finally:
            connection.close()

    def update_comment(
        self,
        database_path: Path,
        calibration_id: int,
        comment: str | None,
    ) -> None:
        connection = open_database(database_path)
        try:
            with connection:
                SizeCalibrationRepository(connection).update_comment(
                    calibration_id, comment, datetime.now().astimezone()
                )
        finally:
            connection.close()
