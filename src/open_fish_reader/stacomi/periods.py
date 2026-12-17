"""Insertion d'une période d'arrêt dans les périodes de fonctionnement STACOMI
(``t_periodefonctdispositif_per``), sans base de données.

Les périodes d'un dispositif se suivent sans se chevaucher (trigger STACOMI).
Une période d'arrêt qui tombe dans une période « fonctionnement normal » la
découpe : la période normale est raccourcie (ou supprimée si elle est entièrement
couverte) et reprend après l'arrêt. Une autre période d'arrêt déjà présente sur
le même intervalle est un conflit, sauf si elle est identique.

Si rien n'est saisi juste avant ou juste après l'arrêt (trou dans les périodes),
``fill_until`` raccroche l'arrêt aux périodes connues : la période normale
précédente est prolongée jusqu'au début de l'arrêt (ou une période normale
comble le trou après une période d'arrêt), et le fonctionnement normal reprend
après l'arrêt jusqu'à la période suivante, ou jusqu'à ``fill_until`` s'il n'y en
a pas.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime

NORMAL_TAR_CODE = "1"


@dataclass(frozen=True, slots=True)
class StacomiPeriod:
    start: datetime
    end: datetime
    working: bool  # per_etat_fonctionnement
    tar_code: str | None
    comment: str | None

    def overlaps(self, start: datetime, end: datetime) -> bool:
        return self.start < end and start < self.end


@dataclass(frozen=True, slots=True)
class PeriodChange:
    """``set_end`` / ``set_start`` : période existante raccourcie ; ``delete`` :
    supprimée ; ``insert`` : nouvelle période."""

    kind: str
    old: StacomiPeriod | None
    new: StacomiPeriod | None

    def describe(self) -> str:
        def span(period: StacomiPeriod) -> str:
            state = "normal" if period.working else f"arrêt {period.tar_code}"
            return f"{period.start:%d/%m/%Y %H:%M:%S} → {period.end:%d/%m/%Y %H:%M:%S} ({state})"

        if self.kind == "insert":
            return f"ajout {span(self.new)}"
        if self.kind == "delete":
            return f"suppression {span(self.old)}"
        return f"période {span(self.old)} modifiée en {span(self.new)}"


@dataclass(frozen=True, slots=True)
class PeriodPlanResult:
    changes: list[PeriodChange]
    conflict: str | None = None
    already_present: bool = False


def plan_stop(
    start: datetime,
    end: datetime,
    tar_code: str,
    comment: str | None,
    existing: list[StacomiPeriod],
    *,
    fill_until: datetime | None = None,
    fill_comment: str | None = None,
) -> PeriodPlanResult:
    """Modifications à faire pour insérer l'arrêt [start, end[ (heures locales).

    ``existing`` peut contenir toutes les périodes du dispositif ; avec
    ``fill_until``, les trous autour de l'arrêt sont comblés (voir le module).
    """
    stop = StacomiPeriod(start, end, False, tar_code, comment)
    overlapping = sorted(
        (period for period in existing if period.overlaps(start, end)), key=lambda p: p.start
    )
    for period in overlapping:
        if not period.working:
            if (period.start, period.end, period.tar_code) == (start, end, tar_code):
                return PeriodPlanResult([], already_present=True)
            return PeriodPlanResult(
                [],
                conflict=(
                    f"arrêt déjà saisi du {period.start:%d/%m/%Y %H:%M:%S} "
                    f"au {period.end:%d/%m/%Y %H:%M:%S} (type {period.tar_code})"
                ),
            )
    changes: list[PeriodChange] = []
    remainders: list[PeriodChange] = []
    for period in overlapping:
        if period.start < start:
            shortened = StacomiPeriod(period.start, start, True, period.tar_code, period.comment)
            changes.append(PeriodChange("set_end", period, shortened))
            if period.end > end:
                remainders.append(
                    PeriodChange(
                        "insert",
                        None,
                        StacomiPeriod(end, period.end, True, period.tar_code, period.comment),
                    )
                )
        elif period.end > end:
            moved = StacomiPeriod(end, period.end, True, period.tar_code, period.comment)
            changes.append(PeriodChange("set_start", period, moved))
        else:
            changes.append(PeriodChange("delete", period, None))
    if fill_until is not None:
        before, after = _fill_gaps(start, end, existing, fill_until, fill_comment)
        changes += before
        remainders += after
    return PeriodPlanResult([*changes, PeriodChange("insert", None, stop), *remainders])


def _fill_gaps(
    start: datetime,
    end: datetime,
    existing: list[StacomiPeriod],
    fill_until: datetime,
    comment: str | None,
) -> tuple[list[PeriodChange], list[PeriodChange]]:
    """Raccordements avant et après l'arrêt quand rien n'y est saisi."""

    def normal(begin: datetime, finish: datetime) -> PeriodChange:
        return PeriodChange(
            "insert", None, StacomiPeriod(begin, finish, True, NORMAL_TAR_CODE, comment)
        )

    before: list[PeriodChange] = []
    if not any(period.start < start <= period.end for period in existing):
        previous = max(
            (period for period in existing if period.end <= start),
            key=lambda period: period.end,
            default=None,
        )
        if previous is not None:
            if previous.working:
                before.append(PeriodChange("set_end", previous, replace(previous, end=start)))
            else:
                before.append(normal(previous.end, start))
    after: list[PeriodChange] = []
    if not any(period.start <= end < period.end for period in existing):
        following = min(
            (period for period in existing if period.start >= end),
            key=lambda period: period.start,
            default=None,
        )
        if following is None:
            if fill_until > end:
                after.append(normal(end, fill_until))
        elif following.working:
            after.append(PeriodChange("set_start", following, replace(following, start=end)))
        else:
            after.append(normal(end, following.start))
    return before, after


def apply_changes(periods: list[StacomiPeriod], changes: list[PeriodChange]) -> list[StacomiPeriod]:
    """Périodes du dispositif après les modifications (pour planifier l'arrêt suivant)."""
    result = list(periods)
    for change in changes:
        if change.old is not None:
            result.remove(change.old)
        if change.new is not None:
            result.append(change.new)
    return sorted(result, key=lambda period: period.start)
