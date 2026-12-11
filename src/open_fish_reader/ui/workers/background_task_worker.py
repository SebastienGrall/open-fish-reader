from __future__ import annotations

import logging
from collections.abc import Callable

from PySide6.QtCore import QObject, Signal, Slot

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[int, int, str], None]
CancelCallback = Callable[[], bool]
Task = Callable[[ProgressCallback, CancelCallback], object]


class BackgroundTaskWorker(QObject):
    """Exécute une tâche longue dans un QThread, avec progression et annulation.

    La tâche reçoit un rappel de progression et une fonction indiquant si
    l'annulation est demandée ; elle lève l'une des exceptions d'annulation
    fournies pour s'interrompre.
    """

    progress = Signal(int, int, str)
    completed = Signal(object)
    failed = Signal(str)
    cancelled = Signal()
    finished = Signal()

    def __init__(
        self,
        task: Task,
        cancellation_errors: tuple[type[BaseException], ...] = (),
    ) -> None:
        super().__init__()
        self._task = task
        self._cancellation_errors = cancellation_errors
        self._cancel_requested = False

    @Slot()
    def run(self) -> None:
        try:
            result = self._task(self.progress.emit, lambda: self._cancel_requested)
            self.completed.emit(result)
        except Exception as error:
            if self._cancellation_errors and isinstance(error, self._cancellation_errors):
                self.cancelled.emit()
            else:
                logger.exception("Échec de la tâche en arrière-plan")
                self.failed.emit(str(error))
        finally:
            self.finished.emit()

    @Slot()
    def cancel(self) -> None:
        self._cancel_requested = True
