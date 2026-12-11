from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

LEFT_TO_RIGHT = "left_to_right"
RIGHT_TO_LEFT = "right_to_left"
NO_VISUAL_DIRECTION = "none"

UPSTREAM_DIRECTIONS = (LEFT_TO_RIGHT, RIGHT_TO_LEFT)
VISUAL_DIRECTIONS = (LEFT_TO_RIGHT, RIGHT_TO_LEFT, NO_VISUAL_DIRECTION)


@dataclass(frozen=True, slots=True)
class StationOrientation:
    """Sens de la montaison à l'image pendant une période de validité."""

    id: int
    station_id: int
    valid_from: datetime
    valid_to: datetime | None
    upstream_direction: str
    comment: str | None

    def visual_direction_for(self, migration_direction: int) -> str:
        """Convertit un sens de migration (-1/0/+1) en sens visuel."""
        if migration_direction == 0:
            return NO_VISUAL_DIRECTION
        if migration_direction == 1:
            return self.upstream_direction
        if migration_direction == -1:
            return _opposite(self.upstream_direction)
        raise ValueError(f"Sens de migration inconnu : {migration_direction}")

    def migration_direction_for(self, visual_direction: str) -> int:
        """Convertit un sens visuel en sens de migration (-1/0/+1)."""
        if visual_direction == NO_VISUAL_DIRECTION:
            return 0
        if visual_direction == self.upstream_direction:
            return 1
        if visual_direction == _opposite(self.upstream_direction):
            return -1
        raise ValueError(f"Sens visuel inconnu : {visual_direction}")


def _opposite(direction: str) -> str:
    if direction == LEFT_TO_RIGHT:
        return RIGHT_TO_LEFT
    if direction == RIGHT_TO_LEFT:
        return LEFT_TO_RIGHT
    raise ValueError(f"Sens de montaison inconnu : {direction}")
