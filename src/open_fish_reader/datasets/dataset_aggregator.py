"""Agrégation de jeux de données exportés sur plusieurs postes.

Utilisable sans interface graphique :

    python -m open_fish_reader.datasets.dataset_aggregator DESTINATION SOURCE [SOURCE ...]

Règles :
- l'unité de fusion est la séquence (station_name, source_event_id) ;
- des versions identiques d'une même séquence sont fusionnées sans bruit ;
- des versions divergentes sont signalées dans conflicts.csv : la version
  dont l'annotation est la plus récente est conservée, les autres écartées ;
- un jeu agrégé peut lui-même être réagrégé.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from .dataset_format import (
    CONFLICT_COLUMNS,
    CONFLICTS_FILE,
    OBJECT_COLUMN_DEFAULTS,
    OBJECT_COLUMNS,
    OBJECTS_FILE,
    SEQUENCE_COLUMNS,
    SEQUENCES_FILE,
    VIDEO_PART_COLUMNS,
    VIDEO_PARTS_FILE,
    VOLATILE_OBJECT_FIELDS,
    VOLATILE_SEQUENCE_FIELDS,
    DatasetFormatError,
    read_csv,
    read_manifest,
    write_csv,
    write_manifest,
)

ProgressCallback = Callable[[int, int, str], None]
CancelCallback = Callable[[], bool]
SequenceKey = tuple[str, str]


class DatasetAggregationCancelledError(Exception):
    """L'agrégation a été annulée par l'utilisateur."""


@dataclass(slots=True)
class _SourceDataset:
    folder: Path
    manifest: dict
    sequences: list[dict[str, str]]
    parts: dict[SequenceKey, list[dict[str, str]]]
    objects: dict[SequenceKey, list[dict[str, str]]]


@dataclass(slots=True)
class _SequenceVersion:
    source: _SourceDataset
    sequence: dict[str, str]
    parts: list[dict[str, str]]
    objects: list[dict[str, str]]
    fingerprint: str

    @property
    def updated_at(self) -> datetime:
        value = self.sequence.get("annotation_updated_at") or ""
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return datetime.min.replace(tzinfo=datetime.now().astimezone().tzinfo)


@dataclass(slots=True)
class DatasetAggregationResult:
    output_folder: Path
    source_count: int = 0
    sequence_count: int = 0
    object_count: int = 0
    conflict_count: int = 0
    missing_media: list[str] = field(default_factory=list)


def aggregate_datasets(
    sources: list[Path],
    destination: Path,
    progress: ProgressCallback = lambda _current, _total, _label: None,
    is_cancelled: CancelCallback = lambda: False,
) -> DatasetAggregationResult:
    unique_sources = list(dict.fromkeys(path.resolve() for path in sources))
    if not unique_sources:
        raise ValueError("Aucun jeu de données à agréger.")
    destination = destination.resolve()
    if destination in unique_sources:
        raise ValueError("Le dossier de destination ne peut pas être une des sources.")
    if destination.exists() and any(destination.iterdir()):
        raise FileExistsError(f"Le dossier de destination n'est pas vide : {destination}")

    datasets = [_load_source(folder) for folder in unique_sources]

    versions: dict[SequenceKey, list[_SequenceVersion]] = defaultdict(list)
    for dataset in datasets:
        for sequence in dataset.sequences:
            key = (sequence["station_name"], sequence["source_event_id"])
            parts = dataset.parts.get(key, [])
            objects = dataset.objects.get(key, [])
            versions[key].append(
                _SequenceVersion(dataset, sequence, parts, objects, _fingerprint(sequence, objects))
            )

    chosen: list[_SequenceVersion] = []
    conflicts: list[dict[str, object]] = []
    for key in sorted(versions):
        candidates = versions[key]
        kept = max(candidates, key=lambda version: version.updated_at)
        chosen.append(kept)
        if len({version.fingerprint for version in candidates}) > 1:
            conflicts.append(
                {
                    "station_name": key[0],
                    "source_event_id": key[1],
                    "version_count": len(candidates),
                    "kept_export_id": kept.sequence.get("export_id"),
                    "kept_annotation_updated_at": kept.sequence.get("annotation_updated_at"),
                    "discarded_export_ids": "|".join(
                        str(version.sequence.get("export_id"))
                        for version in candidates
                        if version is not kept and version.fingerprint != kept.fingerprint
                    ),
                }
            )

    work_folder = destination.with_name(f".{destination.name}.partial")
    if work_folder.exists():
        shutil.rmtree(work_folder)
    work_folder.mkdir(parents=True)
    result = DatasetAggregationResult(output_folder=destination, source_count=len(datasets))

    try:
        for position, version in enumerate(chosen, start=1):
            if is_cancelled():
                raise DatasetAggregationCancelledError
            progress(position, len(chosen), version.sequence["source_event_id"])
            media = [row.get("video_path", "") for row in version.parts]
            media += [row.get("image_path", "") for row in version.objects]
            for relative in filter(None, dict.fromkeys(media)):
                _copy_media(version.source.folder, work_folder, relative, result)

        result.sequence_count = write_csv(
            work_folder / SEQUENCES_FILE,
            SEQUENCE_COLUMNS,
            (version.sequence for version in chosen),
        )
        write_csv(
            work_folder / VIDEO_PARTS_FILE,
            VIDEO_PART_COLUMNS,
            (part for version in chosen for part in version.parts),
        )
        result.object_count = write_csv(
            work_folder / OBJECTS_FILE,
            OBJECT_COLUMNS,
            (item for version in chosen for item in version.objects),
        )
        result.conflict_count = write_csv(work_folder / CONFLICTS_FILE, CONFLICT_COLUMNS, conflicts)

        write_manifest(work_folder, _manifest(datasets, chosen, result))
        if destination.exists():
            destination.rmdir()
        work_folder.rename(destination)
    except BaseException:
        shutil.rmtree(work_folder, ignore_errors=True)
        raise

    return result


# ----------------------------------------------------------------------


def _load_source(folder: Path) -> _SourceDataset:
    manifest = read_manifest(folder)
    sequences = read_csv(folder / SEQUENCES_FILE, SEQUENCE_COLUMNS)
    parts: dict[SequenceKey, list[dict[str, str]]] = defaultdict(list)
    for row in read_csv(folder / VIDEO_PARTS_FILE, VIDEO_PART_COLUMNS):
        parts[(row["station_name"], row["source_event_id"])].append(row)
    objects: dict[SequenceKey, list[dict[str, str]]] = defaultdict(list)
    for row in read_csv(folder / OBJECTS_FILE, OBJECT_COLUMNS, OBJECT_COLUMN_DEFAULTS):
        objects[(row["station_name"], row["source_event_id"])].append(row)
    return _SourceDataset(folder, manifest, sequences, parts, objects)


def _fingerprint(sequence: dict[str, str], objects: list[dict[str, str]]) -> str:
    content = {
        "sequence": {
            key: value for key, value in sequence.items() if key not in VOLATILE_SEQUENCE_FIELDS
        },
        "objects": sorted(
            (
                {key: value for key, value in item.items() if key not in VOLATILE_OBJECT_FIELDS}
                for item in objects
            ),
            key=lambda item: item.get("object_uuid", ""),
        ),
    }
    encoded = json.dumps(content, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _copy_media(
    source_root: Path, target_root: Path, relative: str, result: DatasetAggregationResult
) -> None:
    source = source_root / relative
    target = target_root / relative
    if not source.is_file():
        result.missing_media.append(f"{source_root.name}/{relative}")
        return
    if target.is_file() and target.stat().st_size == source.stat().st_size:
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)


def _manifest(
    datasets: list[_SourceDataset],
    chosen: list[_SequenceVersion],
    result: DatasetAggregationResult,
) -> dict:
    sources: dict[str, dict] = {}
    stations: dict[str, dict] = {}
    for dataset in datasets:
        for source in dataset.manifest.get("sources", []):
            sources.setdefault(str(source.get("export_id")), source)
        for station in dataset.manifest.get("stations", []):
            stations.setdefault(str(station.get("station_name")), station)

    class_counts = Counter(
        f"{item['category']}:{item['class_code']}" for version in chosen for item in version.objects
    )
    fish_counts = Counter(version.sequence.get("contains_fish", "") for version in chosen)
    return {
        "kind": "aggregate",
        "aggregate_id": str(uuid4()),
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "stations": sorted(stations.values(), key=lambda item: str(item.get("station_name"))),
        "sources": sorted(sources.values(), key=lambda item: str(item.get("export_id"))),
        "input_folders": [dataset.folder.name for dataset in datasets],
        "counts": {
            "sequences": result.sequence_count,
            "sequences_with_fish": fish_counts.get("1", 0),
            "sequences_without_fish": fish_counts.get("0", 0),
            "sequences_uncertain": fish_counts.get("", 0),
            "objects": result.object_count,
            "conflicts": result.conflict_count,
        },
        "classes": dict(sorted(class_counts.items())),
        "warnings": [f"Média manquant : {item}" for item in result.missing_media],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Agrège des jeux de données d'annotation Open Fish Reader."
    )
    parser.add_argument("destination", type=Path, help="Dossier à créer (vide ou inexistant)")
    parser.add_argument("sources", type=Path, nargs="+", help="Jeux de données à agréger")
    arguments = parser.parse_args(argv)
    try:
        result = aggregate_datasets(arguments.sources, arguments.destination)
    except (DatasetFormatError, OSError, ValueError) as error:
        print(f"Erreur : {error}", file=sys.stderr)
        return 1
    print(
        f"{result.sequence_count} séquences, {result.object_count} objets, "
        f"{result.conflict_count} conflit(s), {len(result.missing_media)} média(s) manquant(s) "
        f"-> {result.output_folder}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
