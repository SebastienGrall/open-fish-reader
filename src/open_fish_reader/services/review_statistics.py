from __future__ import annotations

import csv
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

from ..domain.review_tracking import ReviewSessionRow

MONTH_NAMES = (
    "janvier", "février", "mars", "avril", "mai", "juin",
    "juillet", "août", "septembre", "octobre", "novembre", "décembre",
)  # fmt: skip

# Granularités de regroupement.
DAY = "day"
WEEK = "week"
MONTH = "month"
YEAR = "year"
GRANULARITIES = {DAY: "Jour", WEEK: "Semaine", MONTH: "Mois", YEAR: "Année"}

# Date de référence d'une session.
RECORDING_DATE = "recording"  # journée vidéo dépouillée
WORK_DATE = "work"  # jour où le dépouillement a eu lieu
DATE_BASES = {
    RECORDING_DATE: "Date d'enregistrement des vidéos",
    WORK_DATE: "Date du dépouillement",
}


@dataclass(frozen=True, slots=True)
class Period:
    granularity: str
    key: str
    label: str
    start: date
    end: date  # inclus


@dataclass(slots=True)
class PeriodTotals:
    period: Period
    by_operator: dict[str, int] = field(default_factory=dict)

    @property
    def total_ms(self) -> int:
        return sum(self.by_operator.values())

    def add(self, operator: str, milliseconds: int) -> None:
        if milliseconds:
            self.by_operator[operator] = self.by_operator.get(operator, 0) + milliseconds


def period_for(day: date, granularity: str) -> Period:
    if granularity == DAY:
        return Period(DAY, day.isoformat(), day.strftime("%d/%m/%Y"), day, day)
    if granularity == WEEK:
        year, week, _ = day.isocalendar()
        start = day - timedelta(days=day.weekday())
        return Period(
            WEEK,
            f"{year}-W{week:02d}",
            f"Semaine {week} ({start:%d/%m} – {start + timedelta(days=6):%d/%m/%Y})",
            start,
            start + timedelta(days=6),
        )
    if granularity == MONTH:
        start = day.replace(day=1)
        following = (start + timedelta(days=32)).replace(day=1)
        return Period(
            MONTH,
            f"{day.year}-{day.month:02d}",
            f"{MONTH_NAMES[day.month - 1].capitalize()} {day.year}",
            start,
            following - timedelta(days=1),
        )
    if granularity == YEAR:
        return Period(
            YEAR, str(day.year), str(day.year), date(day.year, 1, 1), date(day.year, 12, 31)
        )
    raise ValueError(f"Granularité inconnue : {granularity}")


def _reference_date(row: ReviewSessionRow, basis: str) -> date:
    return row.day_date if basis == RECORDING_DATE else row.started_at.date()


def aggregate_sessions(
    rows: list[ReviewSessionRow], granularity: str, basis: str = RECORDING_DATE
) -> list[PeriodTotals]:
    """Temps actif par période et par opérateur, période la plus récente en premier."""
    totals: dict[str, PeriodTotals] = {}
    for row in rows:
        period = period_for(_reference_date(row, basis), granularity)
        totals.setdefault(period.key, PeriodTotals(period)).add(row.operator, row.active_ms)
    return sorted(
        (item for item in totals.values() if item.total_ms),
        key=lambda item: item.period.start,
        reverse=True,
    )


def operators_of(totals: list[PeriodTotals]) -> list[str]:
    operators: dict[str, int] = defaultdict(int)
    for item in totals:
        for operator, milliseconds in item.by_operator.items():
            operators[operator] += milliseconds
    return sorted(operators, key=lambda name: (-operators[name], name.lower()))


CSV_FIELDS = (
    "regroupement",
    "date_de_reference",
    "periode",
    "date_debut",
    "date_fin",
    "operateur",
    "temps_actif",
    "heures",
)


def _format_hms(milliseconds: int) -> str:
    seconds = max(0, milliseconds) // 1000
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}"


def write_statistics_csv(
    path: Path, totals: list[PeriodTotals], granularity: str, basis: str
) -> int:
    """Une ligne par période et par opérateur, au format des exports de passages.

    Séparateur « ; », UTF-8 avec BOM, heures décimales avec une virgule (Excel français).
    Renvoie le nombre de lignes écrites.
    """
    count = 0
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=CSV_FIELDS, delimiter=";")
        writer.writeheader()
        for item in totals:
            for operator in sorted(item.by_operator, key=str.lower):
                milliseconds = item.by_operator[operator]
                writer.writerow(
                    {
                        "regroupement": GRANULARITIES[granularity],
                        "date_de_reference": DATE_BASES[basis],
                        "periode": item.period.label,
                        "date_debut": item.period.start.isoformat(),
                        "date_fin": item.period.end.isoformat(),
                        "operateur": operator,
                        "temps_actif": _format_hms(milliseconds),
                        "heures": f"{milliseconds / 3_600_000:.2f}".replace(".", ","),
                    }
                )
                count += 1
    return count
