"""Passages du Reader → opérations et lots STACOMI (sans base de données).

Règles :

- une opération d'une seconde par passage (heure légale locale, sans fuseau,
  comme dans STACOMI) ; les passages tombant dans la même seconde partagent
  l'opération, le dispositif interdisant les opérations qui se chevauchent ;
- dans une opération, un lot par taxon et stade : s'il ne représente qu'un
  poisson, ce lot porte directement le sens (effectif +1, -1 ou 0) et la
  taille (caractéristique C001) ; s'il y en a plusieurs, le lot porte
  l'effectif net et chaque poisson mesuré devient un sous-lot d'effectif 1
  avec sa taille ;
- le commentaire du lot reprend la vidéo, l'heure, la confiance, « À REVOIR »
  et le commentaire du passage ;
- taxon et stade sont ceux de la liste des taxons de la station (code Sandre
  et stade), sans conversion : un taxon sans l'un des deux n'est pas exporté.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta

LENGTH_PARAMETER = "C001"  # taille (mm)
CONFIDENCE_MENTIONS = {"probable": "probable", "uncertain": "incertain"}
REVIEW_MENTION = "À REVOIR"
UNKNOWN_DIRECTION_MENTION = "sens indéterminé"


@dataclass(frozen=True, slots=True)
class ExportPassage:
    passage_uuid: str
    observed_at: datetime
    tax_code: str  # code du Reader (ex. AGG)
    common_name: str
    sandre_code: str | None
    stage_code: str
    individual_count: int
    direction: int
    confidence: str
    needs_review: bool
    length_mm: int | None
    comment: str | None
    video_file_name: str
    glass_position: str | None = None  # near / middle / far
    length_pixels: float | None = None  # mesure multipoint
    calibration_id: int | None = None  # relation taille / pixel utilisée
    precision_mm: float | None = None  # précision de la mesure (relation utilisée)

    @property
    def local_time(self) -> datetime:
        """Heure légale de la station, sans fuseau (convention STACOMI)."""
        return self.observed_at.replace(tzinfo=None)


def passage_snapshot(
    observed_at: str,
    tax_code: str,
    individual_count: int,
    direction: int,
    confidence: str,
    needs_review: bool,
    length_mm: int | None,
    comment: str | None,
) -> dict[str, object]:
    """Valeurs exportées d'un passage, pour repérer une modification après l'export."""
    return {
        "observed_at": observed_at,
        "tax_code": tax_code,
        "individual_count": int(individual_count),
        "direction": int(direction),
        "confidence": confidence,
        "needs_review": bool(needs_review),
        "length_mm": None if length_mm is None else int(length_mm),
        "comment": (comment or "").strip(),
    }


def stacomi_taxon(passage: ExportPassage) -> tuple[str, str] | None:
    """(code Sandre, stade) de la liste des taxons, ou None s'il en manque un."""
    if not passage.sandre_code or not passage.stage_code:
        return None
    return passage.sandre_code, passage.stage_code


def missing_taxon_fields(passage: ExportPassage) -> list[str]:
    missing = []
    if not passage.sandre_code:
        missing.append("code Sandre")
    if not passage.stage_code:
        missing.append("stade")
    return missing


@dataclass(frozen=True, slots=True)
class LengthSummary:
    tax_code: str
    common_name: str
    measured: int
    minimum: int
    maximum: int


def length_summary(passages: list[ExportPassage]) -> list[LengthSummary]:
    """Tailles mini et maxi par taxon du Reader, pour repérer une erreur de saisie."""
    lengths: dict[tuple[str, str], list[int]] = defaultdict(list)
    for passage in passages:
        if passage.length_mm is not None:
            lengths[(passage.tax_code, passage.common_name)].append(passage.length_mm)
    return [
        LengthSummary(tax, name, len(values), min(values), max(values))
        for (tax, name), values in sorted(lengths.items())
    ]


@dataclass(slots=True)
class PlannedSubLot:
    passage_uuid: str
    length_mm: int
    comment: str
    precision_mm: float | None = None


@dataclass(slots=True)
class PlannedLot:
    tax_code: str
    std_code: str
    effectif: int
    comment: str
    length_mm: int | None  # lot d'un seul poisson mesuré
    passage_uuids: list[str]
    sub_lots: list[PlannedSubLot] = field(default_factory=list)
    precision_mm: float | None = None  # précision de la taille du lot


@dataclass(slots=True)
class PlannedOperation:
    start: datetime
    end: datetime
    lots: list[PlannedLot]

    @property
    def passage_uuids(self) -> list[str]:
        return [uuid for lot in self.lots for uuid in lot.passage_uuids]


@dataclass(slots=True)
class ExportPlan:
    operations: list[PlannedOperation]
    unmapped: list[ExportPassage]  # sans code Sandre ou stade : non exportés
    needs_review: list[ExportPassage]
    passages: list[ExportPassage] = field(default_factory=list)  # passages exportables

    @property
    def lot_count(self) -> int:
        return sum(
            len(op.lots) + sum(len(lot.sub_lots) for lot in op.lots) for op in self.operations
        )

    @property
    def passage_count(self) -> int:
        return sum(len(op.passage_uuids) for op in self.operations)


def passage_comment(passage: ExportPassage) -> str:
    parts = [f"{passage.video_file_name} {passage.local_time:%H:%M:%S.%f}"[:-3]]
    if passage.direction == 0:
        parts.append(UNKNOWN_DIRECTION_MENTION)
    if passage.confidence in CONFIDENCE_MENTIONS:
        parts.append(CONFIDENCE_MENTIONS[passage.confidence])
    if passage.needs_review:
        parts.append(REVIEW_MENTION)
    if passage.comment and passage.comment.strip():
        parts.append(passage.comment.strip())
    return " ; ".join(parts)


def build_plan(passages: list[ExportPassage]) -> ExportPlan:
    unmapped: list[ExportPassage] = []
    by_second: dict[datetime, list[ExportPassage]] = defaultdict(list)
    for passage in sorted(passages, key=lambda item: (item.observed_at, item.passage_uuid)):
        if stacomi_taxon(passage) is None:
            unmapped.append(passage)
            continue
        by_second[passage.local_time.replace(microsecond=0)].append(passage)

    operations = []
    for start, members in sorted(by_second.items()):
        groups: dict[tuple[str, str], list[ExportPassage]] = defaultdict(list)
        for passage in members:
            taxon = stacomi_taxon(passage)
            assert taxon is not None
            groups[taxon].append(passage)
        lots = [_lot(tax, std, group) for (tax, std), group in groups.items()]
        operations.append(PlannedOperation(start, start + timedelta(seconds=1), lots))
    return ExportPlan(
        operations=operations,
        unmapped=unmapped,
        needs_review=[passage for passage in passages if passage.needs_review],
        passages=[passage for members in by_second.values() for passage in members],
    )


def _lot(tax: str, std: str, group: list[ExportPassage]) -> PlannedLot:
    uuids = [passage.passage_uuid for passage in group]
    if len(group) == 1 and group[0].individual_count == 1:
        passage = group[0]
        return PlannedLot(
            tax,
            std,
            passage.direction,
            passage_comment(passage),
            passage.length_mm,
            uuids,
            precision_mm=passage.precision_mm if passage.length_mm is not None else None,
        )
    effectif = sum(passage.direction * passage.individual_count for passage in group)
    comment = " / ".join(passage_comment(passage) for passage in group)
    sub_lots = [
        PlannedSubLot(
            passage.passage_uuid,
            passage.length_mm,
            passage_comment(passage),
            passage.precision_mm,
        )
        for passage in group
        if passage.length_mm is not None
    ]
    return PlannedLot(tax, std, effectif, comment, None, uuids, sub_lots)
