"""Lecture des dispositifs et écriture d'un plan d'export dans une base STACOMI.

Les tables sont celles d'un schéma d'organisme (ex. ``seinormigr``) ; les
référentiels sont dans le schéma ``ref``. Tout le plan est écrit dans une seule
transaction : en cas d'erreur (trigger de chevauchement, clé étrangère…),
rien n'est écrit.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from .plan import LENGTH_PARAMETER, ExportPlan, PlannedOperation

LOT_METHOD = "MESURE"
LOT_FATE = "1"  # relâché au droit de la station


@dataclass(frozen=True, slots=True)
class StacomiSettings:
    host: str
    port: int
    dbname: str
    user: str
    password: str
    schema: str

    @property
    def label(self) -> str:
        """Identifiant de la base cible, gardé avec chaque export."""
        return f"{self.host}:{self.port}/{self.dbname}/{self.schema}"


@dataclass(frozen=True, slots=True)
class CountingDevice:
    identifiant: int
    code: str
    org_code: str
    station_code: str
    description: str  # ouvrage, dispositif de franchissement
    crossing_identifiant: int = 0  # dispositif de franchissement (passe) du DC
    crossing_code: str = ""

    @property
    def label(self) -> str:
        return f"{self.code} ({self.identifiant}) – {self.description}"


@dataclass(frozen=True, slots=True)
class ExportRecord:
    passage_uuid: str
    ope_identifiant: int
    lot_identifiant: int
    sub_lot_identifiant: int | None


def database_errors() -> tuple[type[Exception], ...]:
    """Erreurs attendues d'un échange avec la base (pilote absent, serveur
    injoignable, mot de passe, contrainte ou trigger STACOMI…)."""
    import sqlite3

    errors: tuple[type[Exception], ...] = (
        ImportError,
        OSError,
        ValueError,
        RuntimeError,
        sqlite3.Error,
    )
    try:
        import psycopg
    except ImportError:
        return errors
    return (*errors, psycopg.Error)


def connect(settings: StacomiSettings):  # -> psycopg.Connection
    """Connexion en validation automatique : ``connection.transaction()`` ouvre
    alors une vraie transaction (et non un point de sauvegarde)."""
    import psycopg

    return psycopg.connect(
        host=settings.host,
        port=settings.port,
        dbname=settings.dbname,
        user=settings.user,
        password=settings.password,
        connect_timeout=8,
        application_name="Open Fish Reader",
        autocommit=True,
    )


def list_schemas(connection) -> list[str]:
    """Schémas d'organisme : ceux qui contiennent une table des opérations."""
    rows = connection.execute(
        """
        SELECT table_schema FROM information_schema.tables
        WHERE table_name = 't_operation_ope' AND table_type = 'BASE TABLE'
        ORDER BY table_schema
        """
    ).fetchall()
    return [row[0] for row in rows]


def list_counting_devices(connection, schema: str) -> list[CountingDevice]:
    from psycopg import sql

    query = sql.SQL(
        """
        SELECT dic.dic_dis_identifiant, dic.dic_code, dic.dic_org_code, ouv.ouv_sta_code,
               ouv.ouv_libelle || ' / ' || dif.dif_code, dif.dif_dis_identifiant, dif.dif_code
        FROM {schema}.t_dispositifcomptage_dic dic
        JOIN {schema}.t_dispositiffranchissement_dif dif
          ON dif.dif_dis_identifiant = dic.dic_dif_identifiant
        JOIN {schema}.t_ouvrage_ouv ouv ON ouv.ouv_identifiant = dif.dif_ouv_identifiant
        JOIN {schema}.tg_dispositif_dis dis ON dis.dis_identifiant = dic.dic_dis_identifiant
        WHERE dis.dis_date_suppression IS NULL OR dis.dis_date_suppression > now()
        ORDER BY ouv.ouv_sta_code, dic.dic_code
        """
    ).format(schema=sql.Identifier(schema))
    return [CountingDevice(*row) for row in connection.execute(query).fetchall()]


def missing_references(connection, plan: ExportPlan) -> list[str]:
    """Codes taxon ou stade absents des référentiels STACOMI."""
    taxa = {lot.tax_code for op in plan.operations for lot in op.lots}
    stages = {lot.std_code for op in plan.operations for lot in op.lots}
    missing = []
    if taxa:
        known = {
            row[0]
            for row in connection.execute(
                "SELECT tax_code FROM ref.tr_taxon_tax WHERE tax_code = ANY(%s)", (list(taxa),)
            )
        }
        missing += [f"taxon {code}" for code in sorted(taxa - known)]
    if stages:
        known = {
            row[0]
            for row in connection.execute(
                "SELECT std_code FROM ref.tr_stadedeveloppement_std WHERE std_code = ANY(%s)",
                (list(stages),),
            )
        }
        missing += [f"stade {code}" for code in sorted(stages - known)]
    return missing


def overlapping_operations(
    connection, schema: str, device_id: int, operations: Iterable[PlannedOperation]
) -> dict[datetime, list[int]]:
    """Opérations existantes du dispositif qui chevauchent celles du plan
    (même règle que le trigger STACOMI : ``OVERLAPS``)."""
    from psycopg import sql

    operations = list(operations)
    if not operations:
        return {}
    query = sql.SQL(
        """
        SELECT p.start, ope.ope_identifiant
        FROM unnest(%s::timestamp[], %s::timestamp[]) AS p(start, stop)
        JOIN {schema}.t_operation_ope ope
          ON ope.ope_dic_identifiant = %s
         AND (ope.ope_date_debut, ope.ope_date_fin) OVERLAPS (p.start, p.stop)
        ORDER BY p.start, ope.ope_identifiant
        """
    ).format(schema=sql.Identifier(schema))
    rows = connection.execute(
        query,
        ([op.start for op in operations], [op.end for op in operations], device_id),
    ).fetchall()
    result: dict[datetime, list[int]] = {}
    for start, ope_id in rows:
        result.setdefault(start, []).append(int(ope_id))
    return result


def write_plan(
    connection,
    schema: str,
    device: CountingDevice,
    operations: list[PlannedOperation],
    *,
    reuse: dict[datetime, int],
    operator: str,
    organisme: str,
    comment: str,
) -> list[ExportRecord]:
    """Écrit les opérations et lots (sans valider la transaction).

    ``reuse`` donne, pour une opération du plan, une opération existante (déjà
    écrite par le Reader pour la même seconde) à compléter au lieu d'en créer une.
    """
    from psycopg import sql

    def table(name: str) -> sql.Composed:
        return sql.SQL("{}.{}").format(sql.Identifier(schema), sql.Identifier(name))

    insert_operation = sql.SQL(
        """
        INSERT INTO {} (ope_dic_identifiant, ope_date_debut, ope_date_fin, ope_organisme,
                        ope_operateur, ope_commentaires, ope_org_code)
        VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING ope_identifiant
        """
    ).format(table("t_operation_ope"))
    insert_lot = sql.SQL(
        """
        INSERT INTO {} (lot_ope_identifiant, lot_tax_code, lot_std_code, lot_effectif,
                        lot_methode_obtention, lot_lot_identifiant, lot_dev_code,
                        lot_commentaires, lot_org_code)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING lot_identifiant
        """
    ).format(table("t_lot_lot"))
    insert_length = sql.SQL(
        """
        INSERT INTO {} (car_lot_identifiant, car_par_code, car_methode_obtention,
                        car_valeur_quantitatif, car_precision, car_org_code)
        VALUES (%s, %s, %s, %s, %s, %s)
        """
    ).format(table("tj_caracteristiquelot_car"))

    org = device.org_code
    records: list[ExportRecord] = []
    for operation in operations:
        ope_id = reuse.get(operation.start)
        if ope_id is None:
            ope_id = connection.execute(
                insert_operation,
                (
                    device.identifiant,
                    operation.start,
                    operation.end,
                    organisme or None,
                    operator or None,
                    comment or None,
                    org,
                ),
            ).fetchone()[0]
        for lot in operation.lots:
            lot_id = connection.execute(
                insert_lot,
                (
                    ope_id,
                    lot.tax_code,
                    lot.std_code,
                    lot.effectif,
                    LOT_METHOD,
                    None,
                    LOT_FATE,
                    lot.comment,
                    org,
                ),
            ).fetchone()[0]
            if lot.length_mm is not None:
                connection.execute(
                    insert_length,
                    (lot_id, LENGTH_PARAMETER, LOT_METHOD, lot.length_mm, lot.precision_mm, org),
                )
            sub_lots = {}
            for sub_lot in lot.sub_lots:
                sub_id = connection.execute(
                    insert_lot,
                    (
                        ope_id,
                        lot.tax_code,
                        lot.std_code,
                        1,
                        LOT_METHOD,
                        lot_id,
                        LOT_FATE,
                        sub_lot.comment,
                        org,
                    ),
                ).fetchone()[0]
                connection.execute(
                    insert_length,
                    (
                        sub_id,
                        LENGTH_PARAMETER,
                        LOT_METHOD,
                        sub_lot.length_mm,
                        sub_lot.precision_mm,
                        org,
                    ),
                )
                sub_lots[sub_lot.passage_uuid] = sub_id
            records += [
                ExportRecord(uuid, int(ope_id), int(lot_id), sub_lots.get(uuid))
                for uuid in lot.passage_uuids
            ]
    return records


# Relation taille / pixel (``ts_taillevideo_tav``) : coefficient en mm par pixel
# par distance à la vitre (P proche, I intermédiaire, L lointain) ; la ligne PRE
# est la précision de la mesure (mm).
SIZE_DISTANCES = ("P", "I", "L")
PRECISION_DISTANCE = "PRE"


def read_size_coefficients(connection, schema: str, device_id: int) -> dict[str, float]:
    from psycopg import sql

    query = sql.SQL(
        "SELECT tav_distance, tav_coefconversion FROM {}.ts_taillevideo_tav "
        "WHERE tav_dic_identifiant = %s"
    ).format(sql.Identifier(schema))
    return {
        str(distance).strip().upper(): float(value)
        for distance, value in connection.execute(query, (device_id,)).fetchall()
    }


def write_size_coefficients(
    connection, schema: str, device: CountingDevice, coefficients: dict[str, float]
) -> None:
    """Remplace (ou crée) les coefficients P, I, L (et PRE s'il est fourni) du dispositif."""
    from psycopg import sql

    table = sql.SQL("{}.ts_taillevideo_tav").format(sql.Identifier(schema))
    distances = [
        *SIZE_DISTANCES,
        *([PRECISION_DISTANCE] if PRECISION_DISTANCE in coefficients else []),
    ]
    for distance in distances:
        value = round(coefficients[distance], 2)
        updated = connection.execute(
            sql.SQL(
                "UPDATE {} SET tav_coefconversion = %s "
                "WHERE tav_dic_identifiant = %s AND tav_distance = %s AND tav_org_code = %s"
            ).format(table),
            (value, device.identifiant, distance, device.org_code),
        ).rowcount
        if not updated:
            connection.execute(
                sql.SQL(
                    "INSERT INTO {} (tav_dic_identifiant, tav_coefconversion, tav_distance, "
                    "tav_org_code) VALUES (%s, %s, %s, %s)"
                ).format(table),
                (device.identifiant, value, distance, device.org_code),
            )


# Périodes de fonctionnement (``t_periodefonctdispositif_per``) -----------------


def read_device_periods(connection, schema: str, dis_id: int):
    """Toutes les périodes du dispositif, dans l'ordre."""
    from psycopg import sql

    from .periods import StacomiPeriod

    query = sql.SQL(
        """
        SELECT per_date_debut, per_date_fin, per_etat_fonctionnement, per_tar_code,
               per_commentaires
        FROM {}.t_periodefonctdispositif_per
        WHERE per_dis_identifiant = %s
        ORDER BY per_date_debut
        """
    ).format(sql.Identifier(schema))
    return [
        StacomiPeriod(row[0], row[1], bool(row[2]), row[3], row[4])
        for row in connection.execute(query, (dis_id,)).fetchall()
    ]


def apply_period_changes(connection, schema: str, dis_id: int, org_code: str, changes) -> None:
    """Applique un plan de ``periods.plan_stop`` (raccourcis et suppressions d'abord)."""
    from psycopg import sql

    table = sql.SQL("{}.t_periodefonctdispositif_per").format(sql.Identifier(schema))
    key = "per_dis_identifiant = %s AND per_date_debut = %s AND per_date_fin = %s"
    for change in changes:
        old, new = change.old, change.new
        if change.kind == "set_end":
            connection.execute(
                sql.SQL("UPDATE {} SET per_date_fin = %s WHERE " + key).format(table),
                (new.end, dis_id, old.start, old.end),
            )
        elif change.kind == "set_start":
            connection.execute(
                sql.SQL("UPDATE {} SET per_date_debut = %s WHERE " + key).format(table),
                (new.start, dis_id, old.start, old.end),
            )
        elif change.kind == "delete":
            connection.execute(
                sql.SQL("DELETE FROM {} WHERE " + key).format(table),
                (dis_id, old.start, old.end),
            )
        elif change.kind == "insert":
            connection.execute(
                sql.SQL(
                    """
                    INSERT INTO {} (per_dis_identifiant, per_date_debut, per_date_fin,
                                    per_commentaires, per_etat_fonctionnement, per_tar_code,
                                    per_org_code)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """
                ).format(table),
                (dis_id, new.start, new.end, new.comment, new.working, new.tar_code, org_code),
            )
        else:
            raise ValueError(f"Modification de période inconnue : {change.kind}")
