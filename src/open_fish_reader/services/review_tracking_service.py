from __future__ import annotations

import platform
from datetime import datetime
from pathlib import Path

from ..database.connection import open_database
from ..database.repositories.review_tracking_repository import ReviewTrackingRepository
from ..domain.review_tracking import DayReview, DayReviewSummary, ReviewSessionRow


def _now() -> datetime:
    return datetime.now().astimezone()


class ReviewTrackingService:
    """Opérateur, temps de dépouillement et journées traitées."""

    def _run(self, database_path: Path, action):
        connection = open_database(database_path)
        try:
            with connection:
                return action(ReviewTrackingRepository(connection))
        finally:
            connection.close()

    def day_id_for_date(self, database_path: Path, station_id: int, day_date: str) -> int | None:
        return self._run(database_path, lambda repo: repo.day_id_for_date(station_id, day_date))

    def start_session(
        self, database_path: Path, day_id: int, operator: str, now: datetime | None = None
    ) -> int:
        started_at = now or _now()
        return self._run(
            database_path,
            lambda repo: repo.create_session(day_id, operator, platform.node() or None, started_at),
        )

    def save_session(
        self,
        database_path: Path,
        session_id: int,
        active_ms: int,
        playing_ms: int,
        now: datetime | None = None,
    ) -> None:
        ended_at = now or _now()
        self._run(
            database_path,
            lambda repo: repo.update_session(session_id, ended_at, active_ms, playing_ms),
        )

    def finish_session(
        self,
        database_path: Path,
        session_id: int,
        active_ms: int,
        playing_ms: int,
        now: datetime | None = None,
    ) -> None:
        """Enregistre la session ; une session sans temps actif est supprimée."""
        ended_at = now or _now()

        def action(repo: ReviewTrackingRepository) -> None:
            if active_ms <= 0:
                repo.delete_session(session_id)
            else:
                repo.update_session(session_id, ended_at, active_ms, playing_ms)

        self._run(database_path, action)

    def day_active_ms(self, database_path: Path, day_id: int) -> int:
        return self._run(database_path, lambda repo: repo.day_active_ms(day_id))

    def get_day_review(self, database_path: Path, day_id: int) -> DayReview | None:
        return self._run(database_path, lambda repo: repo.get_day_review(day_id))

    def unfinished_part_count(self, database_path: Path, day_id: int) -> int:
        return self._run(database_path, lambda repo: repo.unfinished_part_count(day_id))

    def set_day_completed(
        self,
        database_path: Path,
        day_id: int,
        completed: bool,
        operator: str | None = None,
        now: datetime | None = None,
    ) -> DayReview | None:
        def action(repo: ReviewTrackingRepository) -> DayReview | None:
            if not completed:
                repo.clear_day_completed(day_id)
                return None
            repo.mark_day_completed(day_id, operator or "", now or _now())
            return repo.get_day_review(day_id)

        return self._run(database_path, action)

    def list_day_summaries(
        self, database_path: Path, station_id: int
    ) -> dict[str, DayReviewSummary]:
        return self._run(database_path, lambda repo: repo.list_day_summaries(station_id))

    def list_session_rows(self, database_path: Path, station_id: int) -> list[ReviewSessionRow]:
        return self._run(database_path, lambda repo: repo.list_session_rows(station_id))
