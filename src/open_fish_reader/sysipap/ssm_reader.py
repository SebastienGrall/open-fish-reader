"""Lecture des comptages Sysipap (fichiers résultats .SSM et leurs concaténations).

Une ligne par poisson, champs séparés par des espaces (texte Windows-1252) :
``fichier numéro espèce sens date heure image distance longueur "remarque"``,
par exemple ``PO25-00003 1 lpm -1 06/01/2025 22:33:40 1438 I 81 ""``.

- sens : +1 montaison, -1 dévalaison ;
- image : numéro de la dernière image du passage dans le fichier SNB, à
  partir de 1 ; il peut être en retard sur le passage réel (dépouillement en
  lecture accélérée), sauf pour les poissons mesurés (longueur > 0), dont
  l'image a été choisie pour la mesure ;
- l'heure du SSM n'est précise qu'à 2 s près : l'image fait foi ;
- deux lignes identiques : deux poissons sur la même image.
"""

from __future__ import annotations

import logging
import shlex
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)

SSM_ENCODING = "cp1252"

# Codes Sysipap sans équivalent direct dans le référentiel du Reader. Les
# autres codes sont repris en majuscules s'ils existent dans le référentiel.
_SPECIAL_CODES = {
    "muc": "MUG",  # mulet indéterminé : Mugilidae
    "lpf": "LPR",  # lamproie fluviatile
    "trt": "SAL",  # truite indéterminée : genre Salmo
    "aad": "AGG",  # anguille adulte dévalante
    "agt": "AGJ",  # anguillette
}


def reader_taxon_code(species: str, direction: int) -> str:
    """Code taxon du Reader proposé pour un code Sysipap ("" si aucun)."""
    from ..database.taxon_reference_seed import TAXON_REFERENCE_SEED

    code = species.lower()
    if code == "ang":
        return "AGJ" if direction > 0 else "AGG"
    if code in _SPECIAL_CODES:
        return _SPECIAL_CODES[code]
    known = {row[1] for row in TAXON_REFERENCE_SEED}
    return code.upper() if code.upper() in known else ""


@dataclass(frozen=True)
class SsmCount:
    snb_name: str  # nom du fichier SNB sans extension, ex. PO25-00003
    number: int  # numéro du comptage dans ce fichier
    species: str  # code Sysipap à 3 lettres
    direction: int  # +1 montaison, -1 dévalaison
    moment: datetime  # heure saisie (précision 2 s)
    image: int  # numéro d'image Sysipap, à partir de 1
    distance: str  # P(rès), I(ntermédiaire), L(oin)
    length: int  # 0 : non mesuré
    remark: str

    @property
    def frame_index(self) -> int:
        """Position de l'image dans le fichier SNB, à partir de 0."""
        return self.image - 1

    @property
    def measured(self) -> bool:
        return self.length > 0

    @property
    def direction_label(self) -> str:
        return "montaison" if self.direction > 0 else "dévalaison"

    def as_dict(self) -> dict[str, object]:
        return {
            "fichier": self.snb_name,
            "numero": self.number,
            "espece": self.species,
            "code_reader": reader_taxon_code(self.species, self.direction),
            "sens": self.direction_label,
            "heure_saisie": self.moment.isoformat(sep=" "),
            "image": self.image,
            "distance": self.distance,
            "longueur": self.length,
            "remarque": self.remark,
        }


def parse_ssm_line(line: str) -> SsmCount | None:
    """Comptage d'une ligne, ou None si la ligne est vide ou illisible."""
    if not line.strip():
        return None
    try:
        fields = shlex.split(line)
    except ValueError:
        return None
    if len(fields) < 9:
        return None
    try:
        return SsmCount(
            snb_name=fields[0].upper(),
            number=int(fields[1]),
            species=fields[2],
            direction=1 if int(fields[3]) > 0 else -1,
            moment=datetime.strptime(f"{fields[4]} {fields[5]}", "%d/%m/%Y %H:%M:%S"),
            image=int(fields[6]),
            distance=fields[7],
            length=int(fields[8]),
            remark=fields[9] if len(fields) > 9 else "",
        )
    except ValueError:
        return None


def find_ssm_files(paths: Iterable[Path]) -> list[Path]:
    """Fichiers .SSM donnés directement ou contenus dans les dossiers donnés."""
    found: list[Path] = []
    for path in paths:
        if path.is_dir():
            found.extend(
                child
                for child in path.iterdir()
                if child.is_file() and child.suffix.upper() == ".SSM"
            )
        elif path.is_file():
            found.append(path)
    return sorted(set(found))


def read_ssm_files(paths: Iterable[Path]) -> tuple[list[SsmCount], int]:
    """Comptages de tous les fichiers (doublons entre fichiers retirés) et lignes illisibles.

    Un même comptage peut se trouver dans le .SSM d'un fichier et dans une
    concaténation : la clé (fichier SNB, numéro) n'est gardée qu'une fois.
    """
    counts: dict[tuple[str, int], SsmCount] = {}
    unreadable = 0
    for path in find_ssm_files(paths):
        try:
            text = path.read_text(encoding=SSM_ENCODING)
        except OSError:
            logger.exception("Lecture impossible : %s", path)
            unreadable += 1
            continue
        for line in text.splitlines():
            count = parse_ssm_line(line)
            if count is None:
                unreadable += bool(line.strip())
                continue
            counts.setdefault((count.snb_name, count.number), count)
    return sorted(counts.values(), key=lambda c: (c.snb_name, c.image, c.number)), unreadable
