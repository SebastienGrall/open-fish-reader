"""Format d'échange des jeux de données d'annotation (version 1).

Un jeu de données est un dossier autonome :

    manifest.json        description, version du format, provenance
    sequences.csv        une ligne par séquence (événement) annotée
    video_parts.csv      une ligne par partie vidéo des séquences exportées
    objects.csv          une ligne par rectangle annoté
    conflicts.csv        agrégation uniquement : versions divergentes
    images/<station>/    images annotées (PNG, sans perte)
    videos/<station>/    vidéos des séquences (copie à l'identique)

Les séquences sont identifiées par (station_name, source_event_id), qui sont
stables d'un poste à l'autre, contrairement aux identifiants SQLite. Les
objets sont identifiés par object_uuid. Les chemins sont relatifs à la
racine du jeu de données, avec des barres obliques.

CSV : UTF-8, séparateur virgule, point décimal (format machine).
"""

from __future__ import annotations

import csv
import json
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

FORMAT_NAME = "open-fish-reader-dataset"
FORMAT_VERSION = 1

MANIFEST_FILE = "manifest.json"
SEQUENCES_FILE = "sequences.csv"
VIDEO_PARTS_FILE = "video_parts.csv"
OBJECTS_FILE = "objects.csv"
CONFLICTS_FILE = "conflicts.csv"
IMAGES_FOLDER = "images"
VIDEOS_FOLDER = "videos"

SEQUENCE_COLUMNS = (
    "station_name",
    "station_slug",
    "source_event_id",
    "day",
    "event_start_time",
    "status",
    "contains_fish",
    "conditions",
    "comment",
    "annotation_created_at",
    "annotation_updated_at",
    "export_id",
)

VIDEO_PART_COLUMNS = (
    "station_name",
    "source_event_id",
    "part_number",
    "video_file_name",
    "video_path",
    "video_start_time",
    "video_end_time",
    "frame_count",
    "fps",
    "frame_width",
    "frame_height",
)

OBJECT_COLUMNS = (
    "object_uuid",
    "station_name",
    "source_event_id",
    "category",
    "class_code",
    "class_label",
    "taxon_sandre_code",
    "taxon_scientific_name",
    "migration_direction",
    "visual_direction",
    "confidence",
    "source",
    "geometry_origin",
    "model_version",
    "score",
    "comment",
    "part_number",
    "video_file_name",
    "frame_number",
    "pts",
    "x",
    "y",
    "width",
    "height",
    "frame_width",
    "frame_height",
    "center_x_norm",
    "center_y_norm",
    "width_norm",
    "height_norm",
    "image_path",
    "object_updated_at",
)

# Colonnes ajoutées après la version 0.10.0 : absentes des anciens exports, elles
# prennent cette valeur à la lecture (le format reste en version 1).
OBJECT_COLUMN_DEFAULTS = {"geometry_origin": "drawn"}

CONFLICT_COLUMNS = (
    "station_name",
    "source_event_id",
    "version_count",
    "kept_export_id",
    "kept_annotation_updated_at",
    "discarded_export_ids",
)

# Champs d'une séquence qui dépendent du poste ou de l'export et ne doivent
# pas faire conclure à une divergence d'annotation.
VOLATILE_SEQUENCE_FIELDS = frozenset(
    {"export_id", "annotation_created_at", "annotation_updated_at", "station_slug"}
)
VOLATILE_OBJECT_FIELDS = frozenset({"image_path", "object_updated_at"})


class DatasetFormatError(ValueError):
    """Le dossier n'est pas un jeu de données lisible."""


def write_csv(path: Path, columns: tuple[str, ...], rows: Iterable[Mapping[str, Any]]) -> int:
    count = 0
    with path.open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=columns, extrasaction="raise")
        writer.writeheader()
        for row in rows:
            writer.writerow({column: _to_text(row.get(column)) for column in columns})
            count += 1
    return count


def read_csv(
    path: Path,
    columns: tuple[str, ...],
    defaults: Mapping[str, str] | None = None,
) -> list[dict[str, str]]:
    """Lit un CSV du format ; ``defaults`` complète les colonnes facultatives absentes."""
    defaults = defaults or {}
    if not path.is_file():
        raise DatasetFormatError(f"Fichier manquant : {path.name}")
    with path.open(encoding="utf-8", newline="") as source:
        reader = csv.DictReader(source)
        present = set(reader.fieldnames or ())
        missing = [column for column in columns if column not in present | set(defaults)]
        if missing:
            raise DatasetFormatError(f"{path.name} : colonnes manquantes : {', '.join(missing)}")
        rows = []
        for row in reader:
            values = dict(row)
            for column, value in defaults.items():
                if column not in present:
                    values[column] = value
            rows.append(values)
        return rows


def write_manifest(folder: Path, manifest: Mapping[str, Any]) -> None:
    content = {"format": FORMAT_NAME, "format_version": FORMAT_VERSION, **manifest}
    (folder / MANIFEST_FILE).write_text(
        json.dumps(content, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def read_manifest(folder: Path) -> dict[str, Any]:
    path = folder / MANIFEST_FILE
    if not path.is_file():
        raise DatasetFormatError(f"{folder} ne contient pas de {MANIFEST_FILE}.")
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise DatasetFormatError(f"{MANIFEST_FILE} illisible dans {folder}.") from error
    if manifest.get("format") != FORMAT_NAME:
        raise DatasetFormatError(f"{folder} n'est pas un jeu de données Open Fish Reader.")
    if int(manifest.get("format_version", 0)) > FORMAT_VERSION:
        raise DatasetFormatError(
            f"{folder} utilise le format {manifest.get('format_version')}, "
            f"plus récent que celui pris en charge ({FORMAT_VERSION})."
        )
    return manifest


def _to_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "1" if value else "0"
    return str(value)
