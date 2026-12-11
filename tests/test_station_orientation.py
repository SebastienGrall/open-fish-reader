from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest

from open_fish_reader.core.exceptions import IgnoredJsonRecordError
from open_fish_reader.database.connection import open_database
from open_fish_reader.database.repositories.station_orientation_repository import (
    StationOrientationRepository,
)
from open_fish_reader.database.schema import create_initial_schema
from open_fish_reader.indexing.json_parser import parse_video_part_json

NOW = datetime.fromisoformat("2026-12-11T10:00:00.000+01:00")


@pytest.fixture
def repository(tmp_path: Path):
    connection = open_database(tmp_path / "orientation.sqlite")
    timestamp = NOW.isoformat(timespec="milliseconds")
    create_initial_schema(connection, "test", timestamp)
    connection.execute(
        """
        INSERT INTO stations (id, station_name, station_slug, source_folder,
            created_at, last_opened_at)
        VALUES (1, 'Station', 'Station', 'C:/station', ?, ?)
        """,
        (timestamp, timestamp),
    )
    yield StationOrientationRepository(connection)
    connection.close()


def test_new_orientation_closes_previous_period(
    repository: StationOrientationRepository,
) -> None:
    repository.create(
        station_id=1,
        valid_from=datetime.fromisoformat("2026-01-01T00:00:00+01:00"),
        upstream_direction="left_to_right",
        comment=None,
        now=NOW,
    )
    repository.create(
        station_id=1,
        valid_from=datetime.fromisoformat("2026-06-01T00:00:00+02:00"),
        upstream_direction="right_to_left",
        comment="caméra retournée",
        now=NOW,
    )

    before = repository.find_for_timestamp(1, datetime.fromisoformat("2026-03-15T12:00:00+01:00"))
    after = repository.find_for_timestamp(1, datetime.fromisoformat("2026-08-15T12:00:00+02:00"))
    assert before is not None and before.upstream_direction == "left_to_right"
    assert before.valid_to is not None
    assert after is not None and after.upstream_direction == "right_to_left"
    assert (
        repository.find_for_timestamp(1, datetime.fromisoformat("2025-12-31T00:00:00+01:00"))
        is None
    )


def test_orientation_must_start_after_existing(repository: StationOrientationRepository) -> None:
    repository.create(
        station_id=1,
        valid_from=datetime.fromisoformat("2026-06-01T00:00:00+02:00"),
        upstream_direction="left_to_right",
        comment=None,
        now=NOW,
    )
    with pytest.raises(ValueError, match="commencer après"):
        repository.create(
            station_id=1,
            valid_from=datetime.fromisoformat("2026-01-01T00:00:00+01:00"),
            upstream_direction="right_to_left",
            comment=None,
            now=NOW,
        )


def test_direction_conversions(repository: StationOrientationRepository) -> None:
    repository.create(
        station_id=1,
        valid_from=datetime.fromisoformat("2026-01-01T00:00:00+01:00"),
        upstream_direction="right_to_left",
        comment=None,
        now=NOW,
    )
    orientation = repository.find_for_timestamp(1, NOW)
    assert orientation is not None

    assert orientation.visual_direction_for(1) == "right_to_left"
    assert orientation.visual_direction_for(-1) == "left_to_right"
    assert orientation.visual_direction_for(0) == "none"
    assert orientation.migration_direction_for("right_to_left") == 1
    assert orientation.migration_direction_for("left_to_right") == -1
    assert orientation.migration_direction_for("none") == 0


def test_other_record_type_is_ignored_whatever_its_schema(tmp_path: Path) -> None:
    path = tmp_path / "part001.classification.json"
    path.write_text(
        json.dumps({"schema_version": 2, "record_type": "classification", "score": 0.9}),
        encoding="utf-8",
    )
    with pytest.raises(IgnoredJsonRecordError):
        parse_video_part_json(path)
