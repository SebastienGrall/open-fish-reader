from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import QModelIndex, Qt, Signal
from PySide6.QtGui import QAction, QActionGroup
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QLabel,
    QListView,
    QMenu,
    QProgressBar,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ...domain.indexed_video_part import IndexedVideoPart
from ..models.video_part_filter import (
    ANALYSIS_FILTERS,
    ANNOTATION_FILTERS,
    REVIEW_FILTERS,
    VideoPartFilterProxyModel,
    VideoPartFilterState,
)
from ..models.video_part_list_item import (
    AnalysisState,
    VideoPartListItem,
    VideoPartStatus,
    annotation_state_from,
    day_review_progress,
)
from ..models.video_part_list_model import VideoPartListModel
from .video_part_delegate import VideoPartDelegate


class VideoPartPanel(QWidget):
    """Liste des séquences de la journée.

    Les numéros de ligne échangés avec la fenêtre principale sont ceux de la
    liste complète de la journée (source). Le filtre ne masque que l'affichage
    et la navigation suit les seules lignes visibles.
    """

    open_requested = Signal(int)
    filters_changed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumWidth(210)
        self.setMaximumWidth(420)
        self.setSizePolicy(
            QSizePolicy.Policy.Preferred,
            QSizePolicy.Policy.Expanding,
        )

        title = QLabel("Séquences")
        title.setObjectName("sequences_title")
        title.setStyleSheet("font-size: 15px; font-weight: 600; padding: 4px;")

        self.filter_button = QToolButton()
        self.filter_button.setText("Filtres")
        self.filter_button.setToolTip("Filtrer les séquences affichées et lues")
        self.filter_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.filter_button.setMenu(self._build_filter_menu())

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.addWidget(title)
        header.addStretch()
        header.addWidget(self.filter_button)

        self.summary_label = QLabel("0 fichier")
        self.summary_label.setStyleSheet("padding: 0 4px 4px 4px;")
        self.summary_label.setObjectName("summary_label")

        # Avancement de la journée : durée des séquences lues / durée totale.
        self.day_progress = QProgressBar()
        self.day_progress.setRange(0, 1000)
        self.day_progress.setTextVisible(True)
        self.day_progress.setMaximumHeight(18)

        self.model = VideoPartListModel(self)
        self.proxy = VideoPartFilterProxyModel(self)
        self.proxy.setSourceModel(self.model)
        self.proxy.rowsInserted.connect(self._update_summary)
        self.proxy.rowsRemoved.connect(self._update_summary)
        self.proxy.modelReset.connect(self._update_summary)
        self.model.modelReset.connect(self._update_day_progress)
        self.model.dataChanged.connect(self._update_day_progress)

        self.list_view = QListView()
        self.list_view.setModel(self.proxy)
        self.list_view.setItemDelegate(VideoPartDelegate(self.list_view))
        self.list_view.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.list_view.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.list_view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list_view.setUniformItemSizes(True)
        self.list_view.setAlternatingRowColors(True)
        self.list_view.doubleClicked.connect(self._emit_open_request)
        self.list_view.activated.connect(self._emit_open_request)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.addLayout(header)
        layout.addWidget(self.summary_label)
        layout.addWidget(self.day_progress)
        layout.addWidget(self.list_view, stretch=1)

    # ------------------------------------------------------------------
    # Données
    # ------------------------------------------------------------------

    def set_parts(self, parts: list[IndexedVideoPart]) -> None:
        self.model.set_items([VideoPartListItem.from_indexed_part(part) for part in parts])
        self._update_summary()
        first = self.first_visible_row()
        if first is not None:
            self.set_current_row(first)

    def set_current_row(self, row: int) -> None:
        if not 0 <= row < self.model.rowCount():
            return
        index = self.proxy.mapFromSource(self.model.index(row, 0))
        if not index.isValid():
            # Séquence masquée par le filtre : aucune ligne à sélectionner.
            self.list_view.clearSelection()
            return
        self.list_view.setCurrentIndex(index)
        self.list_view.scrollTo(index, QAbstractItemView.ScrollHint.EnsureVisible)

    def mark_in_progress(self, row: int) -> None:
        item = self.model.item_at(row)
        if item is None or item.status in (
            VideoPartStatus.ERROR,
            VideoPartStatus.OBSERVED,
            VideoPartStatus.READ,
        ):
            return
        self.model.update_status(row, VideoPartStatus.IN_PROGRESS)

    def mark_read(self, row: int) -> None:
        item = self.model.item_at(row)
        if item is None or item.status in (VideoPartStatus.ERROR, VideoPartStatus.OBSERVED):
            return
        self.model.update_status(row, VideoPartStatus.READ)

    def mark_error(self, row: int, message: str) -> None:
        self.model.update_status(row, VideoPartStatus.ERROR, error_message=message)

    def set_observation_count(self, row: int, count: int) -> None:
        status = VideoPartStatus.OBSERVED if count > 0 else VideoPartStatus.READ
        self.model.update_status(row, status, observation_count=count)

    def set_analysis_states(self, states: dict[int, str]) -> None:
        """Résultats de la dernière analyse, par identifiant d'événement."""
        self.model.set_analysis_states(
            {event_id: AnalysisState(value) for event_id, value in states.items()}
        )
        self._update_summary()

    def set_event_annotation(
        self, event_id: int, status: str | None, contains_fish: bool | None
    ) -> None:
        self.model.update_annotation_state(event_id, annotation_state_from(status, contains_fish))

    # ------------------------------------------------------------------
    # Filtres et navigation
    # ------------------------------------------------------------------

    @property
    def filter_state(self) -> VideoPartFilterState:
        return self.proxy.state

    def set_filter_state(self, state: VideoPartFilterState) -> None:
        if state == self.proxy.state:
            return
        self.proxy.set_state(state)
        self._sync_filter_menu()
        self._update_summary()
        self.filters_changed.emit()

    def is_row_visible(self, row: int) -> bool:
        item = self.model.item_at(row)
        return item is not None and self.proxy.state.matches(item)

    def first_visible_row(self) -> int | None:
        return self.next_visible_row(-1, 1)

    def next_visible_row(self, row: int, step: int) -> int | None:
        """Prochaine séquence visible après (step=1) ou avant (step=-1) la ligne.

        La ligne de départ peut elle-même être masquée par le filtre.
        """
        candidate = row + step
        while 0 <= candidate < self.model.rowCount():
            if self.is_row_visible(candidate):
                return candidate
            candidate += step
        return None

    def visible_count(self) -> int:
        return self.proxy.rowCount()

    def _build_filter_menu(self) -> QMenu:
        menu = QMenu(self)
        self._filter_actions: dict[tuple[str, str], QAction] = {}
        for section, title, options in (
            ("review", "Dépouillement", REVIEW_FILTERS),
            ("annotation", "Annotation", ANNOTATION_FILTERS),
            ("analysis", "Analyse (rejeu de la détection)", ANALYSIS_FILTERS),
        ):
            menu.addSection(title)
            group = QActionGroup(menu)
            group.setExclusive(True)
            for code, label in options.items():
                action = menu.addAction(label)
                action.setCheckable(True)
                action.setChecked(code == "all")
                action.triggered.connect(
                    lambda _checked=False, s=section, c=code: self._filter_chosen(s, c)
                )
                group.addAction(action)
                self._filter_actions[(section, code)] = action

        menu.addSection("Modèle / IA")
        placeholder = menu.addAction("Aucune classification indexée (à venir)")
        placeholder.setEnabled(False)

        menu.addSeparator()
        reset = menu.addAction("Réinitialiser les filtres")
        reset.triggered.connect(lambda: self.set_filter_state(VideoPartFilterState()))
        return menu

    def _filter_chosen(self, section: str, code: str) -> None:
        self.set_filter_state(replace(self.proxy.state, **{section: code}))

    def _sync_filter_menu(self) -> None:
        state = self.proxy.state
        for (section, code), action in self._filter_actions.items():
            action.setChecked(code == getattr(state, section))
        count = state.active_count
        self.filter_button.setText(f"Filtres ({count})" if count else "Filtres")
        self.filter_button.setStyleSheet("font-weight: 600;" if count else "")

    def _update_summary(self, *_args) -> None:
        total = self.model.rowCount()
        label = f"{total} fichier" + ("s" if total != 1 else "")
        if self.proxy.state.is_active:
            label = f"{self.proxy.rowCount()} / {label} affichés"
        self.summary_label.setText(label)

    def _update_day_progress(self, *_args) -> None:
        progress = day_review_progress(self.model.items())
        self.day_progress.setValue(round(progress.percent * 10))
        self.day_progress.setFormat(f"Journée dépouillée : {progress.percent:.0f} %")
        lines = [
            f"{progress.reviewed_count} séquence(s) lue(s) sur {progress.total_count}",
            (
                f"{format_duration_ms(progress.reviewed_ms)} de vidéo lue sur "
                f"{format_duration_ms(progress.total_ms)}"
            ),
        ]
        if progress.unavailable_count:
            lines.append(f"{progress.unavailable_count} fichier(s) introuvable(s), non comptés")
        self.day_progress.setToolTip("\n".join(lines))

    def _emit_open_request(self, index: QModelIndex) -> None:
        if index.isValid():
            self.open_requested.emit(self.proxy.mapToSource(index).row())


def format_duration_ms(milliseconds: int) -> str:
    minutes, seconds = divmod(round(milliseconds / 1000), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes:02d} min" if hours else f"{minutes} min {seconds:02d} s"
