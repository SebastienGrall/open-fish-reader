from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime


@dataclass(frozen=True, slots=True)
class DayReview:
    """Journée déclarée traitée."""

    day_id: int
    operator: str
    completed_at: datetime
    comment: str | None = None


@dataclass(frozen=True, slots=True)
class DayReviewSummary:
    """Synthèse d'une journée pour l'écran de choix des journées."""

    day_date: str
    active_ms: int = 0
    operators: tuple[str, ...] = ()
    completed_by: str | None = None
    completed_at: datetime | None = None

    @property
    def completed(self) -> bool:
        return self.completed_by is not None


@dataclass(frozen=True, slots=True)
class ReviewSessionRow:
    """Session de dépouillement, pour les statistiques de temps."""

    day_date: date
    started_at: datetime
    operator: str
    active_ms: int
