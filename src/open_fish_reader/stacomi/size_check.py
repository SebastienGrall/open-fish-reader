"""Cohérence de la relation taille / pixel du Reader avec ``ts_taillevideo_tav``.

Le Reader garde, pour chaque passage mesuré à la souris, la relation utilisée
(mm par pixel vitre proche / milieu / loin) et la longueur en pixels. STACOMI
garde un coefficient par dispositif et par distance (P, I, L). Sans Qt ni base.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime

from .plan import ExportPassage

GLASS_TO_DISTANCE = {"near": "P", "middle": "I", "far": "L"}
DISTANCE_LABELS = {"P": "proche", "I": "milieu", "L": "loin", "PRE": "précision (mm)"}
TOLERANCE = 0.005  # STACOMI garde deux décimales


@dataclass(frozen=True, slots=True)
class ReaderCalibration:
    identifiant: int
    valid_from: datetime
    valid_to: datetime | None
    coefficients: dict[str, float]  # P, I, L et PRE (précision) si renseignée

    @property
    def label(self) -> str:
        end = f" au {self.valid_to:%d/%m/%Y}" if self.valid_to else ""
        return f"relation du {self.valid_from:%d/%m/%Y}{end}"


@dataclass(frozen=True, slots=True)
class SizeCheck:
    reader: list[ReaderCalibration]  # relations utilisées par les passages exportés
    stacomi: dict[str, float]
    measured_passages: int

    def differences(self) -> list[str]:
        lines = []
        for calibration in self.reader:
            for distance, value in calibration.coefficients.items():
                other = self.stacomi.get(distance)
                if other is None:
                    lines.append(
                        f"{calibration.label}, {DISTANCE_LABELS[distance]} : Reader {value:.2f}, "
                        f"absent de STACOMI ({distance})"
                    )
                elif abs(value - other) > TOLERANCE:
                    lines.append(
                        f"{calibration.label}, {DISTANCE_LABELS[distance]} : Reader {value:.2f}, "
                        f"STACOMI {distance} {other:.2f}"
                    )
        return lines

    @property
    def identical(self) -> bool:
        return not self.differences()

    @property
    def can_keep_reader(self) -> bool:
        """Une seule relation du Reader : ses valeurs peuvent remplacer celles de STACOMI."""
        return len(self.reader) == 1

    @property
    def can_keep_stacomi(self) -> bool:
        return all(distance in self.stacomi for distance in GLASS_TO_DISTANCE.values())


def calibrated(passage: ExportPassage) -> bool:
    return (
        passage.length_mm is not None
        and passage.length_pixels is not None
        and passage.calibration_id is not None
        and passage.glass_position in GLASS_TO_DISTANCE
    )


def check_sizes(
    passages: list[ExportPassage],
    calibrations: dict[int, ReaderCalibration],
    stacomi: dict[str, float],
) -> SizeCheck | None:
    """None si aucun passage exporté n'a été mesuré avec une relation taille / pixel."""
    measured = [passage for passage in passages if calibrated(passage)]
    if not measured:
        return None
    used = sorted({passage.calibration_id for passage in measured})
    return SizeCheck(
        reader=[calibrations[item] for item in used if item in calibrations],
        stacomi=stacomi,
        measured_passages=len(measured),
    )


def with_stacomi_lengths(
    passages: list[ExportPassage], stacomi: dict[str, float]
) -> list[ExportPassage]:
    """Tailles recalculées avec les coefficients STACOMI (longueur en pixels × coefficient),
    avec la précision STACOMI (PRE) si elle existe."""
    result = []
    for passage in passages:
        if calibrated(passage):
            coefficient = stacomi[GLASS_TO_DISTANCE[str(passage.glass_position)]]
            passage = replace(
                passage,
                length_mm=max(1, round(float(passage.length_pixels) * coefficient)),
                precision_mm=stacomi.get("PRE", passage.precision_mm),
            )
        result.append(passage)
    return result
