from __future__ import annotations

import json
import struct
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

from open_fish_reader.indexing.json_parser import parse_video_part_json
from open_fish_reader.indexing.station_scanner import scan_station_identity
from open_fish_reader.sysipap.snb_decoder import decode_frame, read_snb
from open_fish_reader.sysipap.snb_importer import (
    SysipapImporter,
    SysipapImportOptions,
    station_offset,
)
from open_fish_reader.sysipap.ssm_reader import parse_ssm_line, read_ssm_files

# Codes de Huffman DC standard (catégorie -> code) et fin de bloc AC.
DC_CODES = {0: "00", 1: "010", 2: "011", 3: "100", 4: "101", 5: "110", 6: "1110", 7: "11110"}
END_OF_BLOCK = "1010"


def flat_scan(gray: int) -> bytes:
    """Flux Sysipap d'une image unie : DC de chaque rangée, puis blocs identiques."""
    dc = (gray - 128) // 2  # DC quantifié (table qualité 50 : 16 ; IDCT : DC × 16 / 8)
    size = abs(dc).bit_length()
    extra = format(dc if dc >= 0 else dc + (1 << size) - 1, f"0{size}b") if size else ""
    first = DC_CODES[size] + extra + END_OF_BLOCK
    other = DC_CODES[0] + END_OF_BLOCK
    bits = (first + other * 31) * 32
    bits += "1" * (-len(bits) % 8)
    return int(bits, 2).to_bytes(len(bits) // 8, "big")


def record(moment: datetime, scan: bytes, previous_size: int) -> bytes:
    header = struct.pack(
        "<HBhBBBBHBBH4H",
        23,
        2,
        0,
        moment.minute,
        moment.hour,
        moment.microsecond // 10000,
        moment.second,
        moment.year,
        moment.day,
        moment.month,
        len(scan),
        0,
        255,
        0,
        255,
    )
    size = 8 + len(header) + len(scan)
    return struct.pack("<II", previous_size, size) + header + scan


def write_snb(path: Path, frames: list[tuple[datetime, int]]) -> None:
    data = b""
    previous = 0
    for moment, gray in frames:
        chunk = record(moment, flat_scan(gray), previous)
        previous = len(chunk)
        data += chunk
    path.write_bytes(data)


def burst(
    start: datetime, count: int, gray: int = 160, step: float = 0.1
) -> list[tuple[datetime, int]]:
    return [(start + timedelta(seconds=step * k), gray) for k in range(count)]


T0 = datetime(2025, 3, 10, 8, 0, 0)


@pytest.fixture
def snb_folder(tmp_path: Path) -> Path:
    folder = tmp_path / "snb"
    folder.mkdir()
    # Séquence 1 (3 s), séquence 2 à cheval sur deux fichiers, séquence 3.
    write_snb(
        folder / "PO25-00001.SNB", burst(T0, 30) + burst(T0 + timedelta(seconds=20), 20, gray=96)
    )
    write_snb(
        folder / "PO25-00002.SNB",
        burst(T0 + timedelta(seconds=22), 20, gray=96)
        + burst(T0 + timedelta(seconds=60), 15, gray=200),
    )
    return folder


def test_decoder_reads_headers_and_flat_images(snb_folder: Path) -> None:
    frames, damaged = read_snb((snb_folder / "PO25-00001.SNB").read_bytes())
    assert damaged == 0
    assert len(frames) == 50
    assert frames[1].timestamp == T0 + timedelta(seconds=0.1)
    assert frames[0].region == (0, 255, 0, 255)
    image = frames[0].decode()
    assert image.shape == (256, 256)
    assert np.abs(image.astype(int) - 160).max() <= 1
    assert np.abs(frames[-1].decode().astype(int) - 96).max() <= 1


def test_decoder_tolerates_truncated_stream() -> None:
    scan = flat_scan(160)
    image = decode_frame(scan[: len(scan) // 2])  # moitié des blocs : le reste à 128
    assert image.shape == (256, 256)
    assert abs(int(image[0, 0]) - 160) <= 1
    assert int(image[-1, -1]) == 128


def test_fast_decoder_matches_python_reference() -> None:
    from open_fish_reader.sysipap import snb_decoder

    if not snb_decoder.fast_decoder_available():
        pytest.skip("module compilé ofr_snb_fast absent")
    rng = np.random.default_rng(7)
    scans = [flat_scan(160), flat_scan(40), flat_scan(160)[:100], b"", b"\xff" * 64]
    scans += [rng.integers(0, 256, 3000, dtype=np.uint8).tobytes() for _ in range(5)]
    for scan in scans:
        np.testing.assert_array_equal(
            snb_decoder.decode_coefficients(scan), snb_decoder._decode_coefficients_python(scan)
        )
        for quality in (50, 75):
            table = snb_decoder.quantization_table(quality)
            np.testing.assert_array_equal(
                snb_decoder.decode_frame(scan, table),
                snb_decoder._decode_frame_python(scan, table),
            )


def test_damaged_record_is_skipped_but_numbering_kept(tmp_path: Path) -> None:
    path = tmp_path / "PO25-00009.SNB"
    write_snb(path, burst(T0, 3))
    data = bytearray(path.read_bytes())
    size = struct.unpack_from("<I", data, 4)[0]
    data[size + 17 : size + 19] = b"\x00\x00"  # année 0 dans la 2e image
    frames, damaged = read_snb(bytes(data))
    assert damaged == 1
    assert [frame.index for frame in frames] == [0, 2]


def test_ssm_lines_and_duplicates(tmp_path: Path) -> None:
    count = parse_ssm_line('PO25-00001 1 lpm -1 10/03/2025 08:00:02 21 I 81 ""')
    assert count is not None
    assert (count.species, count.direction, count.image, count.frame_index) == ("lpm", -1, 21, 20)
    assert count.measured
    assert parse_ssm_line("") is None
    assert parse_ssm_line("illisible") is None
    (tmp_path / "PO25-00001.SSM").write_text(
        'PO25-00001 1 lpm -1 10/03/2025 08:00:02 21 I 81 ""\r\n'
    )
    (tmp_path / "concat.SSM").write_text(
        'PO25-00001 1 lpm -1 10/03/2025 08:00:02 21 I 81 ""\r\nPO25-00002 1 bre +1 10/03/2025 08:01:00 25 I 0 ""\r\n',
        encoding="cp1252",
    )
    counts, unreadable = read_ssm_files([tmp_path])
    assert unreadable == 0
    assert [(c.snb_name, c.number) for c in counts] == [("PO25-00001", 1), ("PO25-00002", 1)]


def test_period_import_creates_reader_station_and_resumes(snb_folder: Path, tmp_path: Path) -> None:
    station = tmp_path / "station"
    options = SysipapImportOptions(snb_folder, station, "Essai Sysipap", max_part_seconds=2.0)
    result = SysipapImporter(options).run()
    assert result.sequences == 3
    # Parties de 2 s au plus : séquence 1 (2,9 s) -> 2, séquence 2 (3,9 s) -> 2, séquence 3 -> 1.
    assert result.parts_written == 5
    assert not result.open_sequence_skipped  # dernière image ancienne : séquence close

    assert scan_station_identity(station).name == "Essai Sysipap"
    parts = sorted(
        (parse_video_part_json(path) for path in station.glob("*/videos/*.json")),
        key=lambda part: (part.video_start_time, part.part_number),
    )
    assert len(parts) == 5
    crossing = [part for part in parts if part.source_event_id.endswith("080020_000")]
    assert sum(part.frame_count for part in crossing) == 40  # 20 + 20 images, deux fichiers
    assert all(part.video_path.exists() for part in parts)
    assert parts[0].video_start_time.utcoffset() == timedelta(hours=1)  # heure d'hiver

    # Relance : rien n'est refait.
    again = SysipapImporter(options).run()
    assert again.parts_written == 0
    assert again.parts_existing == 5


def test_period_limits_and_counts_attached(snb_folder: Path, tmp_path: Path) -> None:
    (tmp_path / "c.SSM").write_text('PO25-00002 1 sat +1 10/03/2025 08:01:00 25 P 95 ""\r\n')
    counts, _ = read_ssm_files([tmp_path / "c.SSM"])
    options = SysipapImportOptions(
        snb_folder,
        tmp_path / "station",
        "Essai",
        start=T0 + timedelta(seconds=50),
        end=T0 + timedelta(minutes=5),
        counts=tuple(counts),
    )
    result = SysipapImporter(options).run()
    assert result.sequences == 1  # seule la 3e séquence est dans la période
    assert result.counts_attached == 1
    data = json.loads(
        next((tmp_path / "station").glob("*/videos/*.json")).read_text(encoding="utf-8")
    )
    # Image 25 du fichier 2 = 5e image de la 3e séquence (les 20 premières sont la séquence 2).
    assert data["sysipap"]["counts"][0]["image_dans_video"] == 5
    assert data["sysipap"]["counts"][0]["espece"] == "sat"
    assert result.report_path is not None and result.report_path.exists()


def test_counts_only_import_with_previous_sequence(snb_folder: Path, tmp_path: Path) -> None:
    lines = [
        'PO25-00002 1 bre +1 10/03/2025 08:01:00 25 I 0 ""',  # non mesuré : + séquence précédente
        'PO25-00009 1 bre +1 10/03/2025 09:00:00 3 I 0 ""',  # fichier absent
        'PO25-00001 1 bre +1 10/03/2025 08:00:00 999 I 0 ""',  # image hors du fichier
    ]
    (tmp_path / "c.SSM").write_text("\r\n".join(lines))
    counts, _ = read_ssm_files([tmp_path / "c.SSM"])
    station = tmp_path / "station"
    options = SysipapImportOptions(
        snb_folder, station, "Essai", counts=tuple(counts), counts_only=True
    )
    result = SysipapImporter(options).run()
    # Séquence du comptage (3e) et la précédente (2e, finie 36 s avant : trop loin -> non).
    assert result.sequences == 1
    assert result.counts_attached == 1
    assert result.counts_missing == 2
    report = result.report_path.read_text(encoding="utf-8-sig")
    assert "SNB absent" in report and "image hors du fichier" in report


def test_station_offset_follows_french_legal_time() -> None:
    assert station_offset(datetime(2025, 3, 30, 1, 59)).utcoffset(None) == timedelta(hours=1)
    assert station_offset(datetime(2025, 3, 30, 3, 0)).utcoffset(None) == timedelta(hours=2)
    assert station_offset(datetime(2025, 10, 26, 2, 59)).utcoffset(None) == timedelta(hours=2)
    assert station_offset(datetime(2025, 10, 26, 3, 0)).utcoffset(None) == timedelta(hours=1)


def test_parallel_encoding_gives_same_station(snb_folder: Path, tmp_path: Path) -> None:
    station = tmp_path / "station"
    options = SysipapImportOptions(snb_folder, station, "Essai", workers=2)
    result = SysipapImporter(options).run()
    assert result.parts_written == 3
    assert not result.warnings
    assert len(list(station.glob("*/videos/*.mp4"))) == 3


def test_import_dialog_checks_inputs(qapp, snb_folder: Path, tmp_path: Path, monkeypatch) -> None:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QMessageBox

    from open_fish_reader.ui.dialogs.sysipap_import_dialog import SysipapImportDialog

    previous = qapp.organizationName()
    qapp.setOrganizationName("OFR-test-sysipap")
    QSettings().clear()
    warnings: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[2]))
    dialog = SysipapImportDialog()
    try:
        dialog.accept()
        assert warnings[-1] == "Choisissez le dossier des fichiers SNB."
        dialog.snb_edit.setText(str(snb_folder))
        dialog.counts_radio.setChecked(True)
        dialog.accept()
        assert "comptages SSM" in warnings[-1]
        dialog.period_radio.setChecked(True)
        dialog.name_edit.setText("Essai")
        dialog.station_edit.setText(str(tmp_path / "station"))
        dialog.accept()
        assert dialog.result() == dialog.DialogCode.Accepted
        request = dialog.request()
        assert request.station_name == "Essai" and not request.counts_only
        assert QSettings().value("sysipap/station_name") == "Essai"
    finally:
        dialog.deleteLater()
        QSettings().clear()
        qapp.setOrganizationName(previous)


def test_sysipap_species_codes_map_to_reader_taxa() -> None:
    from open_fish_reader.sysipap.ssm_reader import reader_taxon_code

    assert reader_taxon_code("ide", 1) == "IDE"
    assert reader_taxon_code("muc", 1) == "MUG"
    assert reader_taxon_code("ang", 1) == "AGJ"
    assert reader_taxon_code("ang", -1) == "AGG"
    assert reader_taxon_code("bre", 1) == "BRE"
    assert reader_taxon_code("!?!", 1) == ""
