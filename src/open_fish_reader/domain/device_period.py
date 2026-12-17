from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

# Codes tar_code de STACOMI (ref.tr_typearretdisp_tar) ; 1 = fonctionnement normal.
STOP_TYPES: dict[str, str] = {
    "2": "Arrêt ponctuel",
    "3": "Arrêt pour maintenance",
    "4": "Dysfonctionnement",
    "5": "Non connu",
}
NORMAL_OPERATION = "1"


@dataclass(frozen=True, slots=True)
class DevicePeriod:
    """Arrêt ou dysfonctionnement d'un dispositif (fin absente : en cours)."""

    id: int
    period_uuid: str
    station_id: int
    stop_type: str
    started_at: datetime
    ended_at: datetime | None
    on_crossing_device: bool  # dispositif de franchissement (passe)
    on_counting_device: bool  # dispositif de comptage (vidéo)
    comment: str | None

    @property
    def label(self) -> str:
        return STOP_TYPES.get(self.stop_type, self.stop_type)

    @property
    def is_open(self) -> bool:
        return self.ended_at is None

    def covers(self, moment: datetime) -> bool:
        return self.started_at <= moment and (self.ended_at is None or moment < self.ended_at)

    def snapshot(self) -> dict[str, object]:
        """Valeurs exportées, pour repérer une modification après l'export."""
        return {
            "stop_type": self.stop_type,
            "started_at": self.started_at.isoformat(timespec="seconds"),
            "ended_at": self.ended_at.isoformat(timespec="seconds") if self.ended_at else None,
            "comment": (self.comment or "").strip(),
        }


@dataclass(frozen=True, slots=True)
class DevicePeriodValue:
    stop_type: str
    started_at: datetime
    ended_at: datetime | None
    on_crossing_device: bool
    on_counting_device: bool
    comment: str | None
