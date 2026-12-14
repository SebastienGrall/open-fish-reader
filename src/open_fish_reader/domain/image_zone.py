from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

REGION_OF_INTEREST = "region_of_interest"
EXCLUSION = "exclusion"
IMAGE_ZONE_KINDS = (REGION_OF_INTEREST, EXCLUSION)
IMAGE_ZONE_LABELS = {
    REGION_OF_INTEREST: "Zone utile de l'image",
    EXCLUSION: "Zone d'exclusion",
}


@dataclass(frozen=True, slots=True)
class ImageZoneValue:
    """Zone à enregistrer, en pixels de l'image de référence."""

    kind: str
    valid_from: datetime
    valid_to: datetime | None
    x: float
    y: float
    width: float
    height: float
    frame_width: int
    frame_height: int
    comment: str | None = None


@dataclass(frozen=True, slots=True)
class ImageZone:
    id: int
    zone_uuid: str
    station_id: int
    kind: str
    valid_from: datetime
    valid_to: datetime | None
    x: float
    y: float
    width: float
    height: float
    frame_width: int
    frame_height: int
    comment: str | None = None

    def is_valid_at(self, moment: datetime) -> bool:
        return self.valid_from <= moment and (self.valid_to is None or moment < self.valid_to)

    def scaled_to(self, width: int, height: int) -> tuple[float, float, float, float]:
        """Rectangle ramené aux dimensions d'une vidéo (x, y, largeur, hauteur)."""
        scale_x = width / self.frame_width
        scale_y = height / self.frame_height
        return (
            self.x * scale_x,
            self.y * scale_y,
            self.width * scale_x,
            self.height * scale_y,
        )

    def value(self) -> ImageZoneValue:
        return ImageZoneValue(
            self.kind,
            self.valid_from,
            self.valid_to,
            self.x,
            self.y,
            self.width,
            self.height,
            self.frame_width,
            self.frame_height,
            self.comment,
        )


def zones_at(zones: list[ImageZone], moment: datetime) -> tuple[ImageZone | None, list[ImageZone]]:
    """Zone utile et zones d'exclusion en vigueur à un instant donné."""
    active = [zone for zone in zones if zone.is_valid_at(moment)]
    regions = [zone for zone in active if zone.kind == REGION_OF_INTEREST]
    region = max(regions, key=lambda zone: zone.valid_from) if regions else None
    return region, [zone for zone in active if zone.kind == EXCLUSION]
