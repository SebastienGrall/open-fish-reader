from __future__ import annotations

import sqlite3
from datetime import date, datetime

from ...domain.review_tracking import DayReview, DayReviewSummary, ReviewSessionRow


def _clean_operator(operator: str) -> str:
    cleaned = operator.strip()
    if not cleaned:
        raise ValueError("Le nom de l'opérateur est obligatoire.")
    return cleaned


def _timestamp(value: datetime) -> str:
    return value.isoformat(timespec="milliseconds")


class ReviewTrackingRepository:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection

    def day_id_for_date(self, station_id: int, day_date: str) -> int | None:
        row = self.connection.execute(
            "SELECT id FROM days WHERE station_id = ? AND day_date = ?",
            (station_id, day_date),
        ).fetchone()
        return None if row is None else int(row["id"])

    def create_session(
        self, day_id: int, operator: str, host: str | None, started_at: datetime
    ) -> int:
        cursor = self.connection.execute(
            """
            INSERT INTO review_sessions (day_id, operator, host, started_at, ended_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                day_id,
                _clean_operator(operator),
                host,
                _timestamp(started_at),
                _timestamp(started_at),
            ),
        )
        return int(cursor.lastrowid)

    def update_session(
        self, session_id: int, ended_at: datetime, active_ms: int, playing_ms: int
    ) -> None:
        self.connection.execute(
            """
            UPDATE review_sessions
            SET ended_at = ?, active_ms = ?, playing_ms = ?
            WHERE id = ?
            """,
            (_timestamp(ended_at), max(0, active_ms), max(0, playing_ms), session_id),
        )

    def delete_session(self, session_id: int) -> None:
        self.connection.execute("DELETE FROM review_sessions WHERE id = ?", (session_id,))

    def day_active_ms(self, day_id: int) -> int:
        row = self.connection.execute(
            "SELECT COALESCE(SUM(active_ms), 0) AS total FROM review_sessions WHERE day_id = ?",
            (day_id,),
        ).fetchone()
        return int(row["total"])

    def get_day_review(self, day_id: int) -> DayReview | None:
        row = self.connection.execute(
            "SELECT * FROM day_reviews WHERE day_id = ?", (day_id,)
        ).fetchone()
        if row is None:
            return None
        return DayReview(
            day_id=int(row["day_id"]),
            operator=str(row["operator"]),
            completed_at=datetime.fromisoformat(row["completed_at"]),
            comment=row["comment"],
        )

    def mark_day_completed(
        self, day_id: int, operator: str, completed_at: datetime, comment: str | None = None
    ) -> None:
        self.connection.execute(
            """
            INSERT INTO day_reviews (day_id, operator, completed_at, comment)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(day_id) DO UPDATE SET
                operator = excluded.operator,
                completed_at = excluded.completed_at,
                comment = excluded.comment
            """,
            (day_id, _clean_operator(operator), _timestamp(completed_at), comment),
        )

    def clear_day_completed(self, day_id: int) -> None:
        self.connection.execute("DELETE FROM day_reviews WHERE day_id = ?", (day_id,))

    def unfinished_part_count(self, day_id: int) -> int:
        row = self.connection.execute(
            """
            SELECT COUNT(*) AS total
            FROM video_parts
            JOIN events ON events.id = video_parts.event_id
            WHERE events.day_id = ?
              AND video_parts.review_status IN ('unread', 'in_progress')
            """,
            (day_id,),
        ).fetchone()
        return int(row["total"])

    def list_day_summaries(self, station_id: int) -> dict[str, DayReviewSummary]:
        rows = self.connection.execute(
            """
            SELECT days.day_date,
                   day_reviews.operator AS completed_by,
                   day_reviews.completed_at,
                   (SELECT COALESCE(SUM(active_ms), 0) FROM review_sessions
                    WHERE review_sessions.day_id = days.id) AS active_ms,
                   (SELECT GROUP_CONCAT(operator, '|') FROM (
                        SELECT DISTINCT operator FROM review_sessions
                        WHERE review_sessions.day_id = days.id ORDER BY operator
                    )) AS operators
            FROM days
            LEFT JOIN day_reviews ON day_reviews.day_id = days.id
            WHERE days.station_id = ?
            """,
            (station_id,),
        ).fetchall()
        return {
            str(row["day_date"]): DayReviewSummary(
                day_date=str(row["day_date"]),
                active_ms=int(row["active_ms"]),
                operators=tuple(row["operators"].split("|")) if row["operators"] else (),
                completed_by=row["completed_by"],
                completed_at=(
                    datetime.fromisoformat(row["completed_at"]) if row["completed_at"] else None
                ),
            )
            for row in rows
        }

    def list_session_rows(self, station_id: int) -> list[ReviewSessionRow]:
        rows = self.connection.execute(
            """
            SELECT days.day_date, review_sessions.started_at,
                   review_sessions.operator, review_sessions.active_ms
            FROM review_sessions
            JOIN days ON days.id = review_sessions.day_id
            WHERE days.station_id = ? AND review_sessions.active_ms > 0
            """,
            (station_id,),
        ).fetchall()
        return [
            ReviewSessionRow(
                day_date=date.fromisoformat(row["day_date"]),
                started_at=datetime.fromisoformat(row["started_at"]),
                operator=str(row["operator"]),
                active_ms=int(row["active_ms"]),
            )
            for row in rows
        ]
