"""Export des passages d'une station vers une base STACOMI et suivi de ce qui
a été exporté (table ``stacomi_exports``).

Une connexion SQLite par appel ; la connexion PostgreSQL est fournie par
l'appelant (``stacomi.database.connect``).
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from ..database.connection import open_database
from ..database.repositories.device_period_repository import DevicePeriodRepository
from ..database.repositories.size_calibration_repository import SizeCalibrationRepository
from ..database.repositories.stacomi_export_repository import StacomiExportRepository
from ..domain.device_period import DevicePeriod
from ..stacomi import database as stacomi_db
from ..stacomi.database import CountingDevice, StacomiSettings
from ..stacomi.periods import PeriodPlanResult, StacomiPeriod, apply_changes, plan_stop
from ..stacomi.plan import ExportPassage, ExportPlan, build_plan
from ..stacomi.size_check import ReaderCalibration, SizeCheck, check_sizes, with_stacomi_lengths
from ..version import APP_VERSION

PERIOD_COMMENT_SUFFIX = " (Open Fish Reader)"
NORMAL_PERIOD_COMMENT = "Fonctionnement normal" + PERIOD_COMMENT_SUFFIX


def stacomi_time(moment: datetime) -> datetime:
    """Heure légale locale sans fuseau, à la seconde (convention STACOMI)."""
    return moment.replace(tzinfo=None, microsecond=0)


@dataclass(frozen=True, slots=True)
class PeriodExport:
    """Une période du Reader sur un dispositif STACOMI (passe ou comptage).

    ``result`` insère l'arrêt seul ; ``filled`` le raccroche aussi aux périodes
    connues quand rien n'est saisi autour (voir ``stacomi.periods``)."""

    period: DevicePeriod
    dis_identifiant: int
    dis_code: str
    result: PeriodPlanResult
    filled: PeriodPlanResult | None = None

    @property
    def exportable(self) -> bool:
        return self.result.conflict is None

    @property
    def has_gap(self) -> bool:
        return self.filled is not None and self.filled.changes != self.result.changes

    def plan(self, fill_gaps: bool) -> PeriodPlanResult:
        return self.filled if fill_gaps and self.filled is not None else self.result


@dataclass(slots=True)
class PreparedExport:
    plan: ExportPlan
    already_exported: int  # passages de la période déjà exportés vers cette base
    missing_references: list[str]  # codes absents des référentiels STACOMI
    conflicts: dict[datetime, list[int]]  # seconde → opérations d'autres sources
    reuse: dict[datetime, int]  # seconde → opération déjà écrite par le Reader
    size_check: SizeCheck | None = None  # relation taille / pixel (passages mesurés)
    period_exports: list[PeriodExport] = field(default_factory=list)
    open_periods: list[DevicePeriod] = field(default_factory=list)  # non terminées

    @property
    def exportable_periods(self) -> list[PeriodExport]:
        return [item for item in self.period_exports if item.exportable]

    @property
    def has_period_gaps(self) -> bool:
        """Un arrêt à exporter tombe dans un trou des périodes STACOMI."""
        return any(item.has_gap for item in self.exportable_periods)

    @property
    def has_work(self) -> bool:
        return bool(self.exportable_operations or self.exportable_periods)

    @property
    def exportable_operations(self):
        return [op for op in self.plan.operations if op.start not in self.conflicts]

    @property
    def exportable_passages(self) -> list[ExportPassage]:
        uuids = {uuid for op in self.exportable_operations for uuid in op.passage_uuids}
        return [passage for passage in self.plan.passages if passage.passage_uuid in uuids]

    @property
    def conflict_passages(self) -> int:
        return sum(
            len(op.passage_uuids) for op in self.plan.operations if op.start in self.conflicts
        )


@dataclass(frozen=True, slots=True)
class ExportOutcome:
    operations_created: int
    operations_completed: int
    lots: int
    passages: int
    periods: int = 0


@dataclass(frozen=True, slots=True)
class ExportedPassageInfo:
    ope_identifiant: int
    lot_identifiant: int
    sub_lot_identifiant: int | None
    database_label: str
    exported_at: str


class StacomiExportService:
    def list_passages(
        self,
        database_path: Path,
        station_id: int,
        start_at: datetime,
        end_at: datetime,
        database_label: str,
    ) -> tuple[list[ExportPassage], int]:
        """Passages de la période pas encore exportés vers cette base, et le
        nombre de ceux qui l'ont déjà été."""
        connection = open_database(database_path)
        try:
            repository = StacomiExportRepository(connection)
            exported = repository.exported_uuids(database_label)
            rows = repository.list_passages(station_id, start_at, end_at)
        finally:
            connection.close()
        passages = [_passage(row) for row in rows if row["passage_uuid"] not in exported]
        return passages, len(rows) - len(passages)

    def prepare(
        self,
        database_path: Path,
        station_id: int,
        start_at: datetime,
        end_at: datetime,
        settings: StacomiSettings,
        device: CountingDevice,
        pg_connection,
    ) -> PreparedExport:
        passages, already = self.list_passages(
            database_path, station_id, start_at, end_at, settings.label
        )
        plan = build_plan(passages)
        overlaps = stacomi_db.overlapping_operations(
            pg_connection, settings.schema, device.identifiant, plan.operations
        )
        connection = open_database(database_path)
        try:
            own = StacomiExportRepository(connection).operation_ids(
                settings.label, device.identifiant
            )
            calibrations = {
                item.id: ReaderCalibration(
                    item.id,
                    item.valid_from,
                    item.valid_to,
                    {
                        "P": item.near_mm_per_pixel,
                        "I": item.middle_mm_per_pixel,
                        "L": item.far_mm_per_pixel,
                        "PRE": item.precision_mm,
                    },
                )
                for item in SizeCalibrationRepository(connection).list_for_station(station_id)
            }
        finally:
            connection.close()
        conflicts: dict[datetime, list[int]] = {}
        reuse: dict[datetime, int] = {}
        for start, ope_ids in overlaps.items():
            if len(ope_ids) == 1 and ope_ids[0] in own:
                reuse[start] = ope_ids[0]
            else:
                conflicts[start] = ope_ids
        prepared = PreparedExport(
            plan=plan,
            already_exported=already,
            missing_references=stacomi_db.missing_references(pg_connection, plan),
            conflicts=conflicts,
            reuse=reuse,
        )
        prepared.size_check = check_sizes(
            prepared.exportable_passages,
            calibrations,
            stacomi_db.read_size_coefficients(pg_connection, settings.schema, device.identifiant),
        )
        self._prepare_periods(
            prepared, database_path, station_id, start_at, end_at, settings, device, pg_connection
        )
        return prepared

    @staticmethod
    def _prepare_periods(
        prepared: PreparedExport,
        database_path: Path,
        station_id: int,
        start_at: datetime,
        end_at: datetime,
        settings: StacomiSettings,
        device: CountingDevice,
        pg_connection,
    ) -> None:
        """Périodes d'arrêt de la station qui touchent la période d'export.

        Les arrêts d'un même dispositif sont planifiés l'un après l'autre, sur
        les périodes STACOMI déjà modifiées par les précédents (deux fois : arrêt
        seul, ou raccroché aux périodes connues jusqu'à la fin de l'export)."""
        connection = open_database(database_path)
        try:
            repository = DevicePeriodRepository(connection)
            periods = repository.list_for_station(station_id)
            exported = repository.exported_keys(settings.label)
        finally:
            connection.close()
        fill_until = stacomi_time(end_at)
        known: dict[int, tuple[list[StacomiPeriod], list[StacomiPeriod]]] = {}
        for period in periods:
            if period.started_at >= end_at or (
                period.ended_at is not None and period.ended_at <= start_at
            ):
                continue
            if period.is_open:
                prepared.open_periods.append(period)
                continue
            targets = []
            if period.on_crossing_device and device.crossing_identifiant:
                targets.append((device.crossing_identifiant, device.crossing_code))
            if period.on_counting_device:
                targets.append((device.identifiant, device.code))
            start = stacomi_time(period.started_at)
            end = stacomi_time(period.ended_at)
            comment = (period.comment or period.label) + PERIOD_COMMENT_SUFFIX
            for dis_id, dis_code in targets:
                if (period.period_uuid, dis_id) in exported:
                    continue
                if dis_id not in known:
                    existing = stacomi_db.read_device_periods(
                        pg_connection, settings.schema, dis_id
                    )
                    known[dis_id] = (existing, existing)
                alone, joined = known[dis_id]
                result = plan_stop(start, end, period.stop_type, comment, alone)
                filled = plan_stop(
                    start,
                    end,
                    period.stop_type,
                    comment,
                    joined,
                    fill_until=fill_until,
                    fill_comment=NORMAL_PERIOD_COMMENT,
                )
                known[dis_id] = (
                    apply_changes(alone, result.changes),
                    apply_changes(joined, filled.changes),
                )
                prepared.period_exports.append(
                    PeriodExport(period, dis_id, dis_code, result, filled)
                )

    def export(
        self,
        database_path: Path,
        prepared: PreparedExport,
        settings: StacomiSettings,
        device: CountingDevice,
        pg_connection,
        *,
        operator: str,
        organisme: str,
        size_choice: str | None = None,
        fill_gaps: bool = False,
    ) -> ExportOutcome:
        """Écrit le plan dans STACOMI (une transaction) puis l'enregistre dans la
        base de la station. Les opérations en conflit ne sont pas écrites.

        Si la relation taille / pixel diffère, ``size_choice`` dit laquelle garder :
        ``"reader"`` remplace les coefficients P, I, L du dispositif dans STACOMI,
        ``"stacomi"`` recalcule les tailles exportées avec ceux de STACOMI (la base
        du Reader n'est pas modifiée).

        ``fill_gaps`` raccroche les arrêts aux périodes connues quand rien n'est
        saisi autour dans STACOMI (``PeriodExport.filled``).
        """
        if prepared.missing_references:
            raise ValueError(
                "Codes absents des référentiels STACOMI : " + ", ".join(prepared.missing_references)
            )
        check = prepared.size_check
        differs = check is not None and not check.identical
        if differs and size_choice not in {"reader", "stacomi"}:
            raise ValueError("La relation taille / pixel diffère : choisissez celle à garder.")
        if differs and size_choice == "reader" and not check.can_keep_reader:
            raise ValueError("Plusieurs relations du Reader : impossible de mettre STACOMI à jour.")
        if differs and size_choice == "stacomi" and not check.can_keep_stacomi:
            raise ValueError("Coefficients P, I, L incomplets dans STACOMI.")
        operations = prepared.exportable_operations
        if differs and size_choice == "stacomi":
            adjusted = build_plan(with_stacomi_lengths(prepared.plan.passages, check.stacomi))
            operations = [op for op in adjusted.operations if op.start not in prepared.conflicts]
        with pg_connection.transaction():
            if differs and size_choice == "reader":
                stacomi_db.write_size_coefficients(
                    pg_connection, settings.schema, device, check.reader[0].coefficients
                )
            records = stacomi_db.write_plan(
                pg_connection,
                settings.schema,
                device,
                operations,
                reuse=prepared.reuse,
                operator=operator,
                organisme=organisme,
                comment=f"Open Fish Reader {APP_VERSION}",
            )
            periods = prepared.exportable_periods
            for item in periods:
                stacomi_db.apply_period_changes(
                    pg_connection,
                    settings.schema,
                    item.dis_identifiant,
                    device.org_code,
                    item.plan(fill_gaps).changes,
                )
            # Enregistrement local dans la transaction PostgreSQL : si la base de
            # la station refuse, rien n'est validé côté STACOMI.
            self._record(database_path, settings.label, device.identifiant, records, periods)
        lots = sum(len(op.lots) + sum(len(lot.sub_lots) for lot in op.lots) for op in operations)
        completed = sum(1 for op in operations if op.start in prepared.reuse)
        return ExportOutcome(
            len(operations) - completed, completed, lots, len(records), len(periods)
        )

    @staticmethod
    def _record(
        database_path: Path,
        database_label: str,
        dc_identifiant: int,
        records: list[stacomi_db.ExportRecord],
        periods: list[PeriodExport] = (),
    ) -> None:
        now = datetime.now().astimezone()
        connection = open_database(database_path)
        try:
            with connection:
                period_repository = DevicePeriodRepository(connection)
                for item in periods:
                    period_repository.record_export(
                        item.period, database_label, item.dis_identifiant, now
                    )
                repository = StacomiExportRepository(connection)
                for record in records:
                    snapshot = repository.current_snapshot(record.passage_uuid)
                    if snapshot is None:
                        raise RuntimeError("Un passage exporté a disparu de la base locale.")
                    repository.record(
                        passage_uuid=record.passage_uuid,
                        database_label=database_label,
                        dc_identifiant=dc_identifiant,
                        ope_identifiant=record.ope_identifiant,
                        lot_identifiant=record.lot_identifiant,
                        sub_lot_identifiant=record.sub_lot_identifiant,
                        exported_values=snapshot,
                        now=now,
                    )
        finally:
            connection.close()

    def exports_for_passages(
        self, database_path: Path, passage_ids: list[int]
    ) -> dict[int, list[ExportedPassageInfo]]:
        connection = open_database(database_path)
        try:
            rows = StacomiExportRepository(connection).exports_for_passages(passage_ids)
        finally:
            connection.close()
        result: dict[int, list[ExportedPassageInfo]] = {}
        for row in rows:
            result.setdefault(int(row["passage_id"]), []).append(
                ExportedPassageInfo(
                    int(row["ope_identifiant"]),
                    int(row["lot_identifiant"]),
                    row["sub_lot_identifiant"],
                    row["database_label"],
                    row["exported_at"],
                )
            )
        return result

    def list_changed(self, database_path: Path) -> list[dict[str, object]]:
        connection = open_database(database_path)
        try:
            return [dict(row) for row in StacomiExportRepository(connection).list_changed()]
        finally:
            connection.close()

    def acknowledge(self, database_path: Path, export_ids: list[int]) -> None:
        connection = open_database(database_path)
        try:
            with connection:
                StacomiExportRepository(connection).acknowledge(export_ids)
        finally:
            connection.close()


def mark_passages_modified(connection: sqlite3.Connection, passage_ids: list[int]) -> None:
    """À appeler dans la transaction d'une modification de passages."""
    uuids = _uuids(connection, passage_ids)
    StacomiExportRepository(connection).mark_modified(uuids, datetime.now().astimezone())


def passage_uuids(connection: sqlite3.Connection, passage_ids: list[int]) -> list[str]:
    """Uuids des passages, à lire avant une suppression."""
    return _uuids(connection, passage_ids)


def mark_passages_deleted(connection: sqlite3.Connection, uuids: list[str]) -> None:
    StacomiExportRepository(connection).mark_deleted(uuids, datetime.now().astimezone())


def _uuids(connection: sqlite3.Connection, passage_ids: list[int]) -> list[str]:
    if not passage_ids:
        return []
    placeholders = ", ".join("?" for _ in passage_ids)
    rows = connection.execute(
        f"SELECT passage_uuid FROM passages WHERE id IN ({placeholders})", tuple(passage_ids)
    )
    return [row[0] for row in rows]


def format_export_warning(infos: list[ExportedPassageInfo]) -> str:
    lines = [
        f"opération n° {info.ope_identifiant}, lot n° {info.sub_lot_identifiant or info.lot_identifiant}"
        f" ({info.database_label}, exporté le {info.exported_at[:10]})"
        for info in infos
    ]
    return "\n".join(lines)


def _passage(row: sqlite3.Row) -> ExportPassage:
    return ExportPassage(
        passage_uuid=row["passage_uuid"],
        observed_at=datetime.fromisoformat(row["observed_at"]),
        tax_code=row["tax_code"],
        common_name=row["common_name"],
        sandre_code=row["sandre_code"],
        stage_code=row["stage_code"] or "",
        individual_count=int(row["individual_count"]),
        direction=int(row["direction"]),
        confidence=row["confidence"],
        needs_review=bool(row["needs_review"]),
        length_mm=row["length_mm"],
        comment=row["comment"],
        video_file_name=row["video_file_name"],
        glass_position=row["glass_position"],
        length_pixels=row["length_pixels"],
        calibration_id=row["calibration_id"],
        precision_mm=row["precision_mm"],
    )
