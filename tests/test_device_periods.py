from __future__ import annotations

import os
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from open_fish_reader.domain.device_period import DevicePeriodValue
from open_fish_reader.services.device_period_service import (
    DevicePeriodService,
    banner_text,
)
from open_fish_reader.services.stacomi_export_service import StacomiExportService
from open_fish_reader.stacomi import database as stacomi_db
from open_fish_reader.stacomi.database import StacomiSettings
from open_fish_reader.stacomi.periods import StacomiPeriod, apply_changes, plan_stop

D = datetime(2030, 1, 1)


def at(hours: float) -> datetime:
    return D + timedelta(hours=hours)


def normal(start: float, end: float) -> StacomiPeriod:
    return StacomiPeriod(at(start), at(end), True, "1", "fonctionnement normal")


def test_stop_inside_normal_period_splits_it() -> None:
    result = plan_stop(at(10), at(11), "3", "nettoyage vitre", [normal(0, 24)])
    assert result.conflict is None
    kinds = [(change.kind, change.new.start if change.new else None) for change in result.changes]
    assert kinds == [("set_end", at(0)), ("insert", at(10)), ("insert", at(11))]
    assert result.changes[0].new.end == at(10)
    stop, rest = result.changes[1].new, result.changes[2].new
    assert (stop.working, stop.tar_code, stop.end) == (False, "3", at(11))
    assert (rest.working, rest.end, rest.comment) == (True, at(24), "fonctionnement normal")


def test_stop_over_several_normal_periods_and_gaps() -> None:
    result = plan_stop(at(5), at(15), "4", None, [normal(0, 6), normal(6, 8), normal(12, 20)])
    assert [change.kind for change in result.changes] == [
        "set_end",
        "delete",
        "set_start",
        "insert",
    ]
    assert result.changes[2].new.start == at(15)
    assert plan_stop(at(5), at(6), "2", None, []).changes[0].kind == "insert"  # trou


def test_existing_stop_is_conflict_unless_identical() -> None:
    stop = StacomiPeriod(at(10), at(11), False, "3", "nettoyage")
    assert plan_stop(at(10), at(11), "3", "autre", [stop]).already_present
    conflict = plan_stop(at(10), at(12), "3", None, [stop])
    assert conflict.conflict is not None and conflict.changes == []


def test_gap_filling_hooks_stop_to_known_periods() -> None:
    def spans(result):
        return [
            (
                change.kind,
                change.new.start if change.new else None,
                change.new.end,
                change.new.working,
            )
            for change in result.changes
        ]

    # Dernière période normale finie à 8 h, rien après : prolongée jusqu'à
    # l'arrêt, puis fonctionnement normal jusqu'à la fin de l'export.
    result = plan_stop(at(10), at(11), "4", None, [normal(0, 8)], fill_until=at(24))
    assert spans(result) == [
        ("set_end", at(0), at(10), True),
        ("insert", at(10), at(11), False),
        ("insert", at(11), at(24), True),
    ]
    # Arrêt précédent puis trou ; période normale plus loin : avancée à la fin.
    stop = StacomiPeriod(at(2), at(4), False, "3", None)
    result = plan_stop(at(10), at(11), "4", None, [stop, normal(15, 20)], fill_until=at(24))
    assert spans(result) == [
        ("insert", at(4), at(10), True),
        ("insert", at(10), at(11), False),
        ("set_start", at(11), at(20), True),
    ]
    # Rien de connu avant : pas d'invention ; sans fill_until : arrêt seul.
    assert [
        c.kind for c in plan_stop(at(10), at(11), "4", None, [], fill_until=at(24)).changes
    ] == [
        "insert",
        "insert",
    ]
    assert len(plan_stop(at(10), at(11), "4", None, [normal(0, 8)]).changes) == 1
    # Arrêt dans une période normale : rien à combler.
    inside = plan_stop(at(10), at(11), "3", None, [normal(0, 24)])
    assert plan_stop(at(10), at(11), "3", None, [normal(0, 24)], fill_until=at(30)) == inside


def test_successive_stops_in_same_normal_period() -> None:
    periods = [normal(0, 24)]
    first = plan_stop(at(10), at(11), "3", None, periods)
    periods = apply_changes(periods, first.changes)
    second = plan_stop(at(15), at(16), "3", None, periods)
    assert second.changes[0].old == normal(11, 24)  # la période déjà découpée
    periods = apply_changes(periods, second.changes)
    assert [(p.start, p.end, p.working) for p in periods] == [
        (at(0), at(10), True),
        (at(10), at(11), False),
        (at(11), at(15), True),
        (at(15), at(16), False),
        (at(16), at(24), True),
    ]
    overlapping = plan_stop(at(10), at(12), "4", None, periods)
    assert overlapping.conflict is not None


def period_value(start: datetime, end: datetime | None, **extra) -> DevicePeriodValue:
    values = {
        "stop_type": "3",
        "started_at": start,
        "ended_at": end,
        "on_crossing_device": True,
        "on_counting_device": True,
        "comment": "nettoyage vitre",
    }
    values.update(extra)
    return DevicePeriodValue(**values)


T = datetime.fromisoformat("2030-01-01T10:00:00+01:00")


def test_periods_banner_and_change_tracking(annotation_database: Path) -> None:
    service = DevicePeriodService()
    period_id = service.create(annotation_database, 1, period_value(T, None))
    periods = service.list_for_station(annotation_database, 1)
    assert banner_text(periods, T - timedelta(seconds=1)) is None
    text, in_progress = banner_text(periods, T + timedelta(hours=5))
    assert in_progress and "en cours" in text and "nettoyage vitre" in text

    with pytest.raises(ValueError):
        service.update(annotation_database, period_id, period_value(T, T))
    service.update(annotation_database, period_id, period_value(T, T + timedelta(minutes=15)))
    periods = service.list_for_station(annotation_database, 1)
    assert banner_text(periods, T + timedelta(minutes=20)) is None
    text, in_progress = banner_text(periods, T + timedelta(minutes=5))
    assert not in_progress and "au 01/01/2030 10:15:00" in text

    # Exportée puis modifiée / supprimée : signalée.
    from open_fish_reader.database.connection import open_database
    from open_fish_reader.database.repositories.device_period_repository import (
        DevicePeriodRepository,
    )

    connection = open_database(annotation_database)
    DevicePeriodRepository(connection).record_export(periods[0], "base", 101, T)
    connection.commit()
    connection.close()
    service.update(
        annotation_database,
        period_id,
        period_value(T, T + timedelta(minutes=20)),
    )
    assert [row["change_kind"] for row in service.list_changed(annotation_database)] == ["modified"]
    service.delete(annotation_database, period_id)
    changed = service.list_changed(annotation_database)
    assert [row["change_kind"] for row in changed] == ["deleted"]
    service.acknowledge(annotation_database, [changed[0]["id"]])
    assert service.list_changed(annotation_database) == []


def _test_settings() -> StacomiSettings | None:
    target = os.environ.get("OFR_TEST_STACOMI")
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


def test_period_export_splits_normal_period_in_postgres(annotation_database: Path) -> None:
    settings = _test_settings()
    if settings is None:
        pytest.skip("OFR_TEST_STACOMI non défini (base STACOMI de test)")
    psycopg = pytest.importorskip("psycopg")
    service = DevicePeriodService()
    service.create(
        annotation_database, 1, period_value(T, T + timedelta(minutes=15))
    )  # passe + comptage
    service.create(annotation_database, 1, period_value(T + timedelta(hours=2), None))  # en cours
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
        assert device.crossing_identifiant == 1
        # Période normale englobante sur le DC (le DF n'a rien : simple ajout).
        connection.execute(
            f"""
            INSERT INTO {settings.schema}.t_periodefonctdispositif_per (per_dis_identifiant,
                per_date_debut, per_date_fin, per_commentaires, per_etat_fonctionnement,
                per_tar_code, per_org_code)
            VALUES (101, '2030-01-01 00:00', '2030-01-02 00:00', 'normal', true, '1', %s)
            """,
            (device.org_code,),
        )
        export = StacomiExportService()
        start = datetime.fromisoformat("2030-01-01T00:00:00+01:00")
        prepared = export.prepare(
            annotation_database, 1, start, start + timedelta(days=1), settings, device, connection
        )
        assert len(prepared.open_periods) == 1
        assert [(item.dis_identifiant, item.exportable) for item in prepared.period_exports] == [
            (1, True),
            (101, True),
        ]
        outcome = export.export(
            annotation_database,
            prepared,
            settings,
            device,
            connection,
            operator="Test",
            organisme="Test",
        )
        assert outcome.periods == 2
        rows = connection.execute(
            f"""
            SELECT per_dis_identifiant, per_date_debut, per_date_fin, per_etat_fonctionnement,
                   per_tar_code
            FROM {settings.schema}.t_periodefonctdispositif_per
            WHERE per_dis_identifiant IN (1, 101) AND per_date_debut >= '2030-01-01'
            ORDER BY 1, 2
            """
        ).fetchall()
        assert rows == [
            (1, datetime(2030, 1, 1, 10), datetime(2030, 1, 1, 10, 15), False, "3"),
            (101, datetime(2030, 1, 1, 0), datetime(2030, 1, 1, 10), True, "1"),
            (101, datetime(2030, 1, 1, 10), datetime(2030, 1, 1, 10, 15), False, "3"),
            (101, datetime(2030, 1, 1, 10, 15), datetime(2030, 1, 2, 0), True, "1"),
        ]
        again = export.prepare(
            annotation_database, 1, start, start + timedelta(days=1), settings, device, connection
        )
        assert again.period_exports == []  # déjà exportées
    finally:
        connection.rollback()
        connection.close()


def test_period_export_fills_gaps_in_postgres(annotation_database: Path) -> None:
    settings = _test_settings()
    if settings is None:
        pytest.skip("OFR_TEST_STACOMI non défini (base STACOMI de test)")
    psycopg = pytest.importorskip("psycopg")
    service = DevicePeriodService()
    for hours in (0, 3):  # deux arrêts le même jour, sur la passe seulement
        service.create(
            annotation_database,
            1,
            period_value(
                T + timedelta(hours=hours),
                T + timedelta(hours=hours, minutes=15),
                on_counting_device=False,
            ),
        )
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
        before = stacomi_db.read_device_periods(connection, settings.schema, 1)
        last = before[-1]
        assert last.end < datetime(2030, 1, 1)
        export = StacomiExportService()
        start = datetime.fromisoformat("2030-01-01T00:00:00+01:00")
        prepared = export.prepare(
            annotation_database, 1, start, start + timedelta(days=1), settings, device, connection
        )
        assert prepared.has_period_gaps
        export.export(
            annotation_database,
            prepared,
            settings,
            device,
            connection,
            operator="Test",
            organisme="Test",
            fill_gaps=True,
        )
        after = stacomi_db.read_device_periods(connection, settings.schema, 1)
        tail = [(p.start, p.end, p.working) for p in after[len(before) - 1 :]]
        hooked = [(at(10), at(10.25), False), (at(10.25), at(13), True)]
        hooked += [(at(13), at(13.25), False), (at(13.25), at(24), True)]
        if last.working:
            assert tail == [(last.start, at(10), True), *hooked]
        else:
            assert tail == [(last.start, last.end, False), (last.end, at(10), True), *hooked]
    finally:
        connection.rollback()
        connection.close()
