from __future__ import annotations

from pathlib import Path

import pytest

from open_fish_reader.database.connection import open_database
from open_fish_reader.database.schema import create_initial_schema

ANNOTATION_TIMESTAMP = "2026-12-11T10:00:00.000+01:00"


@pytest.fixture
def annotation_database(tmp_path: Path) -> Path:
    """Base à jour : une station, deux événements d'une partie (640x540) et un taxon TRF."""
    path = tmp_path / "annotation.sqlite"
    timestamp = ANNOTATION_TIMESTAMP
    connection = open_database(path)
    create_initial_schema(connection, "test", timestamp)
    connection.execute(
        """
        INSERT INTO stations (id, station_name, station_slug, source_folder,
            created_at, last_opened_at)
        VALUES (1, 'Station', 'Station', 'C:/station', ?, ?)
        """,
        (timestamp, timestamp),
    )
    connection.execute(
        """
        INSERT INTO days (id, station_id, day_date, relative_folder, last_indexed_at)
        VALUES (1, 1, '2026-11-08', '2026-11-08', ?)
        """,
        (timestamp,),
    )
    for event_id in (1, 2):
        connection.execute(
            """
            INSERT INTO events (id, day_id, source_event_id, station_name,
                event_start_time, event_detection_time, first_video_start_time,
                last_video_end_time, part_count, total_frame_count, total_duration_ms,
                created_at, updated_at)
            VALUES (?, 1, ?, 'Station', ?, ?, ?, ?, 1, 20, 1000, ?, ?)
            """,
            (event_id, f"event_{event_id}", *(timestamp,) * 6),
        )
        connection.execute(
            """
            INSERT INTO video_parts (id, event_id, part_number, video_relative_path,
                json_relative_path, video_file_name, json_file_name, json_schema_version,
                record_type, video_start_time, video_end_time, declared_frame_count,
                declared_fps, frame_width, frame_height, indexed_at)
            VALUES (?, ?, 1, 'v.mp4', 'v.json', 'v.mp4', 'v.json', 1, 'video_part',
                ?, ?, 20, 20.0, 640, 540, ?)
            """,
            (event_id, event_id, timestamp, timestamp, timestamp),
        )
    connection.execute(
        """
        INSERT INTO taxa (id, taxon_uuid, tax_code, common_name, scientific_name,
            source_type, created_at, updated_at)
        VALUES (1, 'uuid-trf', 'TRF', 'Truite fario', 'Salmo trutta', 'custom', ?, ?)
        """,
        (timestamp, timestamp),
    )
    connection.commit()
    connection.close()
    return path
