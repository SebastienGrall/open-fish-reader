from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

# En pause, le temps compte encore pendant ce délai après la dernière action
# (clic, touche, molette) : saisie d'un passage, mesure ou rectangle.
DEFAULT_IDLE_GRACE_SECONDS = 30.0


@dataclass(frozen=True, slots=True)
class ReviewTime:
    active_ms: int
    playing_ms: int


class ReviewTimeTracker:
    """Chronomètre de dépouillement qui ignore les pauses inactives.

    - rien ne compte avant la première lecture de la session ;
    - en lecture, tout le temps compte ;
    - en pause, seul le temps qui suit une action de l'utilisateur compte,
      dans la limite de ``idle_grace_seconds``.
    Sans interface graphique : l'horloge est injectable pour les tests.
    """

    def __init__(
        self,
        clock: Callable[[], float] = time.monotonic,
        idle_grace_seconds: float = DEFAULT_IDLE_GRACE_SECONDS,
    ) -> None:
        self._clock = clock
        self._grace = idle_grace_seconds
        self._running = False
        self._started = False
        self._playing = False
        self._last_tick = 0.0
        self._last_activity = float("-inf")
        self._active = 0.0
        self._playing_time = 0.0

    @property
    def running(self) -> bool:
        return self._running

    @property
    def started(self) -> bool:
        """Vrai dès la première lecture de la session."""
        return self._running and self._started

    @property
    def idle_grace_seconds(self) -> float:
        return self._grace

    def start(self, playing: bool = False) -> None:
        now = self._clock()
        self._running = True
        self._started = playing
        self._playing = playing
        self._last_tick = now
        self._last_activity = now
        self._active = 0.0
        self._playing_time = 0.0

    def stop(self) -> ReviewTime:
        result = self.snapshot()
        self._running = False
        return result

    def set_playing(self, playing: bool) -> None:
        self._advance()
        if playing and self._running:
            self._started = True
        self._playing = playing
        self._last_activity = self._clock()

    def register_activity(self) -> None:
        self._advance()
        self._last_activity = self._clock()

    def is_counting(self) -> bool:
        if not self.started:
            return False
        return self._playing or self._clock() < self._last_activity + self._grace

    @property
    def playing(self) -> bool:
        return self._playing

    def grace_remaining(self) -> float:
        """Secondes avant l'arrêt du chrono en pause (0 en lecture ou si arrêté)."""
        if not self.started or self._playing:
            return 0.0
        return max(0.0, self._last_activity + self._grace - self._clock())

    def snapshot(self) -> ReviewTime:
        self._advance()
        return ReviewTime(round(self._active * 1000), round(self._playing_time * 1000))

    def _advance(self) -> None:
        now = self._clock()
        if not self.started:
            self._last_tick = now
            return
        start = self._last_tick
        if now > start:
            if self._playing:
                self._active += now - start
                self._playing_time += now - start
            else:
                counted_until = min(now, self._last_activity + self._grace)
                self._active += max(0.0, counted_until - start)
        self._last_tick = now


def format_duration(milliseconds: int) -> str:
    """Durée lisible : 0:05:07, 12:30:00."""
    seconds = max(0, milliseconds) // 1000
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}"
