from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QModelIndex, QSortFilterProxyModel

from .video_part_list_item import (
    AnalysisState,
    AnnotationState,
    VideoPartListItem,
    VideoPartStatus,
)
from .video_part_list_model import VideoPartRoles

# Chaque critère est un choix unique. "all" désactive le critère.
# Format : code -> libellé affiché dans le menu.
REVIEW_FILTERS: dict[str, str] = {
    "all": "Toutes",
    "unread": "Non lues",
    "in_progress": "En cours",
    "read": "Lues sans observation",
    "observed": "Avec observation",
    "error": "En erreur",
}

ANNOTATION_FILTERS: dict[str, str] = {
    "all": "Toutes",
    "to_annotate": "À annoter (non terminées)",
    "not_annotated": "Non annotées",
    "in_progress": "Annotation en cours",
    "completed": "Annotation terminée",
    "with_fish": "Terminées avec poisson",
    "without_fish": "Terminées sans poisson",
    "uncertain": "Présence de poisson incertaine",
}

ANALYSIS_FILTERS: dict[str, str] = {
    "all": "Toutes",
    "kept": "Conservées par l'analyse",
    "discarded": "Écartées par l'analyse",
    "no_trace": "Sans trace de détection",
}

_ANALYSIS_STATES: dict[str, set[AnalysisState]] = {
    "kept": {AnalysisState.KEPT},
    "discarded": {AnalysisState.DISCARDED},
    "no_trace": {AnalysisState.NO_TRACE},
}

_REVIEW_STATUSES: dict[str, set[VideoPartStatus]] = {
    "unread": {VideoPartStatus.UNREAD},
    "in_progress": {VideoPartStatus.IN_PROGRESS},
    "read": {VideoPartStatus.READ},
    "observed": {VideoPartStatus.OBSERVED},
    "error": {VideoPartStatus.ERROR},
}

_ANNOTATION_STATES: dict[str, set[AnnotationState]] = {
    "to_annotate": {AnnotationState.NONE, AnnotationState.IN_PROGRESS},
    "not_annotated": {AnnotationState.NONE},
    "in_progress": {AnnotationState.IN_PROGRESS},
    "completed": {
        AnnotationState.WITH_FISH,
        AnnotationState.WITHOUT_FISH,
        AnnotationState.UNCERTAIN,
    },
    "with_fish": {AnnotationState.WITH_FISH},
    "without_fish": {AnnotationState.WITHOUT_FISH},
    "uncertain": {AnnotationState.UNCERTAIN},
}


@dataclass(frozen=True, slots=True)
class VideoPartFilterState:
    """Filtres de la liste des séquences.

    Un critère "classification par modèle" s'ajoutera ici lorsque les
    scores produits sur le PC d'acquisition seront indexés.
    """

    review: str = "all"
    annotation: str = "all"
    analysis: str = "all"

    def __post_init__(self) -> None:
        if self.review not in REVIEW_FILTERS:
            raise ValueError(f"Filtre de dépouillement inconnu : {self.review}")
        if self.annotation not in ANNOTATION_FILTERS:
            raise ValueError(f"Filtre d'annotation inconnu : {self.annotation}")
        if self.analysis not in ANALYSIS_FILTERS:
            raise ValueError(f"Filtre d'analyse inconnu : {self.analysis}")

    @property
    def active_count(self) -> int:
        return sum(1 for value in (self.review, self.annotation, self.analysis) if value != "all")

    @property
    def is_active(self) -> bool:
        return self.active_count > 0

    def matches(self, item: VideoPartListItem) -> bool:
        if self.review != "all" and item.status not in _REVIEW_STATUSES[self.review]:
            return False
        if (
            self.annotation != "all"
            and item.annotation_state not in _ANNOTATION_STATES[self.annotation]
        ):
            return False
        return not (
            self.analysis != "all" and item.analysis_state not in _ANALYSIS_STATES[self.analysis]
        )


class VideoPartFilterProxyModel(QSortFilterProxyModel):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._state = VideoPartFilterState()
        self.setDynamicSortFilter(True)

    @property
    def state(self) -> VideoPartFilterState:
        return self._state

    def set_state(self, state: VideoPartFilterState) -> None:
        self.beginFilterChange()
        self._state = state
        self.endFilterChange()

    def filterAcceptsRow(self, source_row: int, source_parent: QModelIndex) -> bool:
        model = self.sourceModel()
        if model is None:
            return False
        item = model.index(source_row, 0, source_parent).data(VideoPartRoles.ITEM)
        return isinstance(item, VideoPartListItem) and self._state.matches(item)
