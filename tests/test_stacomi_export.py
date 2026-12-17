from __future__ import annotations

import os
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from open_fish_reader.database.connection import open_database
from open_fish_reader.domain.passage_edit import PassageEditValue
from open_fish_reader.services.passage_edit_service import PassageEditService
from open_fish_reader.services.passage_query_service import PassageQueryService
from open_fish_reader.services.stacomi_export_service import StacomiExportService
from open_fish_reader.stacomi import database as stacomi_db
from open_fish_reader.stacomi.database import CountingDevice, ExportRecord, StacomiSettings
from open_fish_reader.stacomi.plan import ExportPassage, build_plan

T0 = datetime.fromisoformat("2026-11-08T10:00:00.250+01:00")
LABEL = "localhost:5432/test/schema"


def passage(
    uuid: str,
    seconds: float = 0,
    *,
    tax: str = "TRF",
    sandre: str | None = "2221",
    stage: str = "5",
    count: int = 1,
    direction: int = 1,
    length: int | None = None,
    confidence: str = "certain",
    review: bool = False,
    comment: str | None = None,
) -> ExportPassage:
    return ExportPassage(
        uuid,
        T0 + timedelta(seconds=seconds),
        tax,
        tax,
        sandre,
        stage,
        count,
        direction,
        confidence,
        review,
        length,
        comment,
        "v.mp4",
    )


def test_single_fish_gives_one_lot_with_its_length() -> None:
    plan = build_plan([passage("a", length=450, direction=-1)])
    [operation] = plan.operations
    assert operation.start == datetime(2026, 11, 8, 10, 0, 0)
    assert operation.end == datetime(2026, 11, 8, 10, 0, 1)
    [lot] = operation.lots
    assert (lot.tax_code, lot.std_code, lot.effectif, lot.length_mm) == ("2221", "5", -1, 450)
    assert lot.sub_lots == []
    assert lot.comment == "v.mp4 10:00:00.250"


def test_several_fish_give_net_lot_and_sub_lots_for_measured_ones() -> None:
    plan = build_plan(
        [
            passage("a", 0.1, length=300),
            passage("b", 0.5, direction=-1),
            passage("c", 0.7, count=3, length=280),
            passage("d", 0.2, tax="ABL", sandre="2090"),
        ]
    )
    [operation] = plan.operations  # même seconde : une seule opération
    lots = {lot.tax_code: lot for lot in operation.lots}
    trout = lots["2221"]
    assert trout.effectif == 1 - 1 + 3
    assert trout.length_mm is None
    assert [(sub.passage_uuid, sub.length_mm) for sub in trout.sub_lots] == [
        ("a", 300),
        ("c", 280),
    ]
    assert lots["2090"].effectif == 1 and lots["2090"].sub_lots == []
    assert plan.lot_count == 4
    assert plan.passage_count == 4


def test_mentions_taxon_stage_as_listed_and_unmapped_taxa() -> None:
    plan = build_plan(
        [
            passage(
                "a", tax="AGG", sandre="2038", direction=0, confidence="uncertain", review=True
            ),
            passage("b", 2, tax="XXX", sandre=None),
            passage("c", 4, confidence="probable", comment=" vu deux fois "),
        ]
    )
    first, second = plan.operations
    assert (first.lots[0].std_code, first.lots[0].effectif) == ("5", 0)  # stade de la liste
    assert first.lots[0].comment.endswith("sens indéterminé ; incertain ; À REVOIR")
    assert second.lots[0].comment.endswith("probable ; vu deux fois")
    assert [item.passage_uuid for item in plan.unmapped] == ["b"]
    assert [item.passage_uuid for item in plan.needs_review] == ["a"]


def test_length_summary_and_missing_taxon_fields() -> None:
    from open_fish_reader.stacomi.plan import length_summary, missing_taxon_fields

    summary = length_summary(
        [
            passage("a", length=450),
            passage("b", 1, length=38),
            passage("c", 2),
            passage("d", 3, tax="ABL", sandre="2090", length=120),
        ]
    )
    assert [(s.tax_code, s.measured, s.minimum, s.maximum) for s in summary] == [
        ("ABL", 1, 120, 120),
        ("TRF", 2, 38, 450),
    ]
    assert missing_taxon_fields(passage("e", sandre=None, stage="")) == ["code Sandre", "stade"]
    assert missing_taxon_fields(passage("f", stage="")) == ["stade"]
    plan = build_plan([passage("f", stage=""), passage("g", 1)])
    assert [p.passage_uuid for p in plan.unmapped] == ["f"]
    assert [p.passage_uuid for p in plan.passages] == ["g"]


def add_passages(database: Path) -> None:
    timestamp = "2026-12-11T10:00:00.000+01:00"
    connection = open_database(database)
    connection.execute(
        "UPDATE taxa SET sandre_code = '2221', stage_code = '5' WHERE tax_code = 'TRF'"
    )
    for index, (seconds, length) in enumerate(((0, 420), (30, None)), start=1):
        connection.execute(
            """
            INSERT INTO passages (id, passage_uuid, station_id, video_part_id, taxon_id,
                frame_number, position_ms, observed_at, individual_count, direction,
                length_mm, measurement_method, created_at, updated_at)
            VALUES (?, ?, 1, 1, 1, 0, 0, ?, 1, 1, ?, ?, ?, ?)
            """,
            (
                index,
                f"p{index}",
                (T0 + timedelta(seconds=seconds)).isoformat(timespec="milliseconds"),
                length,
                "manual" if length else "not_measured",
                timestamp,
                timestamp,
            ),
        )
    connection.commit()
    connection.close()


def record_export(database: Path) -> None:
    StacomiExportService._record(
        database,
        LABEL,
        101,
        [ExportRecord("p1", 10, 20, None), ExportRecord("p2", 11, 21, None)],
    )


def test_exported_passages_are_skipped_and_changes_flagged(annotation_database: Path) -> None:
    add_passages(annotation_database)
    service = StacomiExportService()
    day = datetime.fromisoformat("2026-11-08T00:00:00+01:00")
    passages, already = service.list_passages(
        annotation_database, 1, day, day + timedelta(days=1), LABEL
    )
    assert [item.passage_uuid for item in passages] == ["p1", "p2"] and already == 0

    record_export(annotation_database)
    passages, already = service.list_passages(
        annotation_database, 1, day, day + timedelta(days=1), LABEL
    )
    assert passages == [] and already == 2
    infos = service.exports_for_passages(annotation_database, [1, 2])
    assert infos[1][0].ope_identifiant == 10 and infos[2][0].lot_identifiant == 21

    edit = PassageEditValue(
        taxon_id=1,
        individual_count=1,
        direction=-1,
        confidence="certain",
        needs_review=False,
        glass_position="middle",
        comment=None,
    )
    PassageEditService().update(
        annotation_database,
        1,
        edit,
        measurement_method="manual",
        original_glass_position="middle",
    )
    PassageQueryService().delete_many(annotation_database, [2])
    changed = {
        row["passage_uuid"]: row["change_kind"] for row in service.list_changed(annotation_database)
    }
    assert changed == {"p1": "modified", "p2": "deleted"}

    # Retour aux valeurs exportées : plus de signalement.
    PassageEditService().update(
        annotation_database,
        1,
        replace(edit, direction=1),
        measurement_method="manual",
        original_glass_position="middle",
    )
    changed = {row["passage_uuid"]: row["id"] for row in service.list_changed(annotation_database)}
    assert list(changed) == ["p2"]

    service.acknowledge(annotation_database, list(changed.values()))
    assert service.list_changed(annotation_database) == []


def _test_settings() -> StacomiSettings | None:
    target = os.environ.get("OFR_TEST_STACOMI")  # ex. localhost:5432/bd_contmig_test/seinormigr
    if not target:
        return None
    address, dbname, schema = target.split("/")
    host, port = address.split(":")
    return StacomiSettings(
        host,
        int(port),
        dbname,
        os.environ.get("OFR_TEST_STACOMI_USER", "postgres"),
        os.environ.get("OFR_TEST_STACOMI_PASSWORD", "postgres"),
        schema,
    )


def test_export_writes_operations_and_lots_in_postgres(annotation_database: Path) -> None:
    """Écrit réellement dans une base STACOMI de test, puis annule tout."""
    settings = _test_settings()
    if settings is None:
        pytest.skip("OFR_TEST_STACOMI non défini (base STACOMI de test)")
    psycopg = pytest.importorskip("psycopg")
    add_passages(annotation_database)
    connection = psycopg.connect(
        host=settings.host,
        port=settings.port,
        dbname=settings.dbname,
        user=settings.user,
        password=settings.password,
    )
    try:
        connection.execute("SELECT 1")  # transaction englobante, annulée à la fin
        devices = stacomi_db.list_counting_devices(connection, settings.schema)
        device: CountingDevice = next(item for item in devices if item.identifiant == 101)
        service = StacomiExportService()
        start = datetime.fromisoformat("2030-01-01T00:00:00+01:00")
        # Passages déplacés en 2030 : aucune opération existante à cette date.
        connection_local = open_database(annotation_database)
        connection_local.execute(
            "UPDATE passages SET observed_at = replace(observed_at, '2026-11-08', '2030-01-01')"
        )
        connection_local.commit()
        connection_local.close()
        prepared = service.prepare(
            annotation_database,
            1,
            start,
            start + timedelta(days=1),
            settings,
            device,
            connection,
        )
        assert prepared.missing_references == [] and prepared.conflicts == {}
        outcome = service.export(
            annotation_database,
            prepared,
            settings,
            device,
            connection,
            operator="Test",
            organisme="Test",
        )
        assert (outcome.operations_created, outcome.lots, outcome.passages) == (2, 2, 2)
        rows = connection.execute(
            f"""
            SELECT ope.ope_date_debut, lot.lot_tax_code, lot.lot_effectif,
                   car.car_valeur_quantitatif
            FROM {settings.schema}.t_operation_ope ope
            JOIN {settings.schema}.t_lot_lot lot ON lot.lot_ope_identifiant = ope.ope_identifiant
            LEFT JOIN {settings.schema}.tj_caracteristiquelot_car car
              ON car.car_lot_identifiant = lot.lot_identifiant
            WHERE ope.ope_dic_identifiant = 101 AND ope.ope_date_debut >= '2030-01-01'
            ORDER BY 1
            """
        ).fetchall()
        assert rows == [
            (datetime(2030, 1, 1, 10, 0, 0), "2221", 1, 420.0),
            (datetime(2030, 1, 1, 10, 0, 30), "2221", 1, None),
        ]
        # Une nouvelle préparation ne propose plus rien ; l'écriture d'une
        # opération chevauchante est signalée comme conflit.
        again = service.prepare(
            annotation_database, 1, start, start + timedelta(days=1), settings, device, connection
        )
        assert again.plan.operations == [] and again.already_exported == 2
    finally:
        connection.rollback()
        connection.close()


def test_migration_v14_adds_export_table_to_existing_database(tmp_path: Path) -> None:
    from open_fish_reader.database.migration_v14 import migrate_to_v14

    connection = open_database(tmp_path / "old.sqlite")
    migrate_to_v14(connection)
    migrate_to_v14(connection)  # idempotente
    columns = {row[1] for row in connection.execute("PRAGMA table_info(stacomi_exports)")}
    connection.close()
    assert {"passage_uuid", "ope_identifiant", "lot_identifiant", "change_kind"} <= columns


def calibration(identifiant: int, p: float, i: float, l: float):
    from open_fish_reader.stacomi.size_check import ReaderCalibration

    return ReaderCalibration(identifiant, datetime(2026, 1, 1), None, {"P": p, "I": i, "L": l})


def measured(uuid: str, pixels: float, glass: str, calibration_id: int = 1) -> ExportPassage:
    return replace(
        passage(uuid, length=round(pixels * 5)),
        glass_position=glass,
        length_pixels=pixels,
        calibration_id=calibration_id,
    )


def test_size_check_identical_different_and_stacomi_lengths() -> None:
    from open_fish_reader.stacomi.size_check import check_sizes, with_stacomi_lengths

    calibrations = {1: calibration(1, 4.84, 5.26, 5.82), 2: calibration(2, 5.0, 5.5, 6.0)}
    stacomi = {"P": 4.84, "I": 5.26, "L": 5.82, "PRE": 10.0}
    assert check_sizes([passage("a", length=400)], calibrations, stacomi) is None  # saisie
    same = check_sizes([measured("a", 100, "near")], calibrations, {**stacomi, "P": 4.843})
    assert same is not None and same.identical and same.measured_passages == 1

    different = check_sizes([measured("a", 100, "far")], calibrations, {**stacomi, "L": 6.1})
    assert not different.identical
    assert different.differences() == ["relation du 01/01/2026, loin : Reader 5.82, STACOMI L 6.10"]
    assert different.can_keep_reader and different.can_keep_stacomi

    two = check_sizes(
        [measured("a", 100, "near"), measured("b", 50, "middle", 2)], calibrations, {"P": 4.84}
    )
    assert not two.can_keep_reader and not two.can_keep_stacomi
    assert any("absent de STACOMI" in line for line in two.differences())

    adjusted = with_stacomi_lengths(
        [measured("a", 100, "far"), passage("b", 1, length=400)], {**stacomi, "L": 6.1}
    )
    assert [item.length_mm for item in adjusted] == [610, 400]


def add_measured_passage(database: Path, ratios: tuple[float, float, float]) -> None:
    timestamp = "2026-12-11T10:00:00.000+01:00"
    connection = open_database(database)
    connection.execute(
        """
        INSERT INTO size_calibrations (id, calibration_uuid, station_id, valid_from,
            near_mm_per_pixel, middle_mm_per_pixel, far_mm_per_pixel, created_at, updated_at)
        VALUES (1, 'cal-1', 1, '2020-01-01T00:00:00.000+01:00', ?, ?, ?, ?, ?)
        """,
        (*ratios, timestamp, timestamp),
    )
    connection.execute(
        """
        UPDATE passages SET measurement_method = 'polyline_calibration', length_pixels = 100,
            calibration_id = 1, glass_position = 'far', length_mm = ?
        WHERE id = 1
        """,
        (round(100 * ratios[2]),),
    )
    connection.commit()
    connection.close()


@pytest.mark.parametrize("choice", ["reader", "stacomi"])
def test_export_size_choice_in_postgres(annotation_database: Path, choice: str) -> None:
    settings = _test_settings()
    if settings is None:
        pytest.skip("OFR_TEST_STACOMI non défini (base STACOMI de test)")
    psycopg = pytest.importorskip("psycopg")
    add_passages(annotation_database)
    add_measured_passage(annotation_database, (4.84, 5.26, 7.0))  # loin différent
    local = open_database(annotation_database)
    local.execute(
        "UPDATE passages SET observed_at = replace(observed_at, '2026-11-08', '2030-01-01')"
    )
    local.commit()
    local.close()
    connection = psycopg.connect(
        host=settings.host,
        port=settings.port,
        dbname=settings.dbname,
        user=settings.user,
        password=settings.password,
    )
    try:
        connection.execute("SELECT 1")
        device = next(
            item
            for item in stacomi_db.list_counting_devices(connection, settings.schema)
            if item.identifiant == 101
        )
        before = stacomi_db.read_size_coefficients(connection, settings.schema, 101)
        service = StacomiExportService()
        start = datetime.fromisoformat("2030-01-01T00:00:00+01:00")
        prepared = service.prepare(
            annotation_database, 1, start, start + timedelta(days=1), settings, device, connection
        )
        assert prepared.size_check is not None and not prepared.size_check.identical
        with pytest.raises(ValueError, match="choisissez"):
            service.export(
                annotation_database, prepared, settings, device, connection,
                operator="Test", organisme="Test",
            )  # fmt: skip
        service.export(
            annotation_database,
            prepared,
            settings,
            device,
            connection,
            operator="Test",
            organisme="Test",
            size_choice=choice,
        )
        after = stacomi_db.read_size_coefficients(connection, settings.schema, 101)
        length, precision = connection.execute(
            f"""
            SELECT car.car_valeur_quantitatif, car.car_precision
            FROM {settings.schema}.t_operation_ope ope
            JOIN {settings.schema}.t_lot_lot lot ON lot.lot_ope_identifiant = ope.ope_identifiant
            JOIN {settings.schema}.tj_caracteristiquelot_car car
              ON car.car_lot_identifiant = lot.lot_identifiant
            WHERE ope.ope_dic_identifiant = 101 AND ope.ope_date_debut >= '2030-01-01'
            """
        ).fetchone()
        if choice == "reader":  # précision du Reader (1 mm par défaut) écrite dans PRE
            assert after == {**before, "L": 7.0, "PRE": 1.0}
            assert (length, precision) == (700, 1.0)
        else:
            assert after == before
            assert (length, precision) == (round(100 * before["L"]), before["PRE"])
    finally:
        connection.rollback()
        connection.close()


def test_calibration_correction_recomputes_lengths_and_flags_exports(
    annotation_database: Path,
) -> None:
    from open_fish_reader.services.size_calibration_service import SizeCalibrationService
    from open_fish_reader.ui.dialogs.size_calibration_editor_dialog import SizeCalibrationValue

    add_passages(annotation_database)
    add_measured_passage(annotation_database, (4.84, 5.26, 5.82))  # passage 1 : 100 px, loin
    record_export(annotation_database)
    service = SizeCalibrationService()
    assert service.usage(annotation_database, 1) == (1, 1)
    [calibration] = service.list_for_station(annotation_database, 1)
    assert calibration.precision_mm == 1.0  # par défaut

    value = SizeCalibrationValue(
        valid_from=calibration.valid_from,
        near_mm_per_pixel=4.84,
        middle_mm_per_pixel=5.26,
        far_mm_per_pixel=6.0,
        comment="erreur de saisie",
        precision_mm=10.0,
    )
    assert service.update(annotation_database, 1, value) == 1
    [calibration] = service.list_for_station(annotation_database, 1)
    assert (calibration.far_mm_per_pixel, calibration.precision_mm) == (6.0, 10.0)
    connection = open_database(annotation_database)
    length = connection.execute("SELECT length_mm FROM passages WHERE id = 1").fetchone()[0]
    connection.close()
    assert length == 600
    changed = StacomiExportService().list_changed(annotation_database)
    assert [(row["passage_uuid"], row["change_kind"]) for row in changed] == [("p1", "modified")]
    # Même valeurs : aucune taille recalculée.
    assert service.update(annotation_database, 1, value) == 0


def test_migration_v15_adds_precision_to_existing_calibrations(tmp_path: Path) -> None:
    from open_fish_reader.database.migration_v15 import migrate_to_v15

    connection = open_database(tmp_path / "old.sqlite")
    connection.execute(
        "CREATE TABLE size_calibrations (id INTEGER PRIMARY KEY, near_mm_per_pixel REAL)"
    )
    connection.execute("INSERT INTO size_calibrations VALUES (1, 4.84)")
    migrate_to_v15(connection)
    migrate_to_v15(connection)
    assert connection.execute("SELECT precision_mm FROM size_calibrations").fetchone()[0] is None
    from open_fish_reader.database.migration_v16 import migrate_to_v16

    connection.execute("CREATE TABLE stations (id INTEGER PRIMARY KEY)")
    migrate_to_v16(connection)
    precision = connection.execute("SELECT precision_mm FROM size_calibrations").fetchone()[0]
    connection.close()
    assert precision == 1.0  # relations existantes : 1 mm (v16)


def test_size_check_compares_precision_when_set() -> None:
    from open_fish_reader.stacomi.size_check import ReaderCalibration, check_sizes

    reader = ReaderCalibration(
        1, datetime(2026, 1, 1), None, {"P": 4.84, "I": 5.26, "L": 5.82, "PRE": 50.0}
    )
    check = check_sizes(
        [measured("a", 100, "near")], {1: reader}, {"P": 4.84, "I": 5.26, "L": 5.82, "PRE": 10.0}
    )
    assert check.differences() == [
        "relation du 01/01/2026, précision (mm) : Reader 50.00, STACOMI PRE 10.00"
    ]


def test_plan_carries_measurement_precision() -> None:
    single = build_plan([replace(passage("a", length=450), precision_mm=1.0)])
    assert single.operations[0].lots[0].precision_mm == 1.0
    unmeasured = build_plan([replace(passage("a"), precision_mm=1.0)])
    assert unmeasured.operations[0].lots[0].precision_mm is None
    group = build_plan(
        [
            replace(passage("a", 0.1, length=300), precision_mm=2.0),
            passage("b", 0.2, length=280),  # saisie manuelle : précision inconnue
        ]
    )
    lot = group.operations[0].lots[0]
    assert lot.precision_mm is None
    assert [sub.precision_mm for sub in lot.sub_lots] == [2.0, None]
