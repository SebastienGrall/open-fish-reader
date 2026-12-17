from __future__ import annotations

import logging
import math
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import (
    QRectF,
    QSettings,
    Qt,
    QThread,
    QTimer,
    Slot,
)
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QCloseEvent,
    QIcon,
    QKeyEvent,
    QKeySequence,
    QShortcut,
)
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QSpinBox,
    QSplitter,
    QTextEdit,
    QToolBar,
    QToolButton,
    QWidget,
)

from ..core.exceptions import OpenFishReaderError
from ..core.paths import get_app_paths
from ..core.resources import resource_path
from ..core.system_open import open_folder
from ..database.connection import open_database
from ..database.repositories.size_calibration_repository import (
    SizeCalibrationRepository,
)
from ..datasets.dataset_aggregator import (
    DatasetAggregationCancelledError,
    DatasetAggregationResult,
    aggregate_datasets,
)
from ..datasets.dataset_exporter import (
    DatasetExportCancelledError,
    DatasetExporter,
    DatasetExportResult,
)
from ..domain.device_period import DevicePeriod
from ..domain.image_zone import EXCLUSION, REGION_OF_INTEREST, ImageZone, zones_at
from ..domain.indexed_video_part import IndexedVideoPart
from ..services.database_backup_service import (
    DatabaseBackupService,
)
from ..services.database_information_service import (
    DatabaseInformationService,
)
from ..services.device_period_service import DevicePeriodService, banner_text
from ..services.image_zone_service import ImageZoneService
from ..services.media_export_service import (
    MediaExportService,
)
from ..services.passage_service import (
    PassageInput,
    PassageService,
)
from ..services.playback_queue_service import PlaybackQueueService
from ..services.quick_observation_taxon_service import (
    QuickObservationTaxonService,
)
from ..services.review_time_tracker import ReviewTimeTracker, format_duration
from ..services.review_tracking_service import ReviewTrackingService
from ..services.station_service import OpenedStation, StationService
from ..services.trace_replay_service import (
    ReplayRun,
    TraceReplayCancelledError,
    TraceReplayService,
)
from ..services.video_part_status_service import VideoPartStatusService
from ..sysipap.snb_importer import (
    SysipapImportCancelledError,
    SysipapImporter,
    SysipapImportOptions,
    SysipapImportResult,
    default_workers,
)
from ..sysipap.ssm_reader import read_ssm_files
from ..version import APP_NAME, APP_VERSION
from ..video.cache_policy import decide_full_cache
from ..video.frame import DecodedFrame
from ..video.image_adjustment import ImageAdjustments
from ..video.playback_controller import PlaybackController
from .controllers.annotation_controller import AnnotationController
from .dialogs.about_dialog import AboutDialog
from .dialogs.dataset_dialogs import DatasetAggregationDialog, DatasetExportDialog
from .dialogs.day_selection_dialog import DaySelectionDialog
from .dialogs.device_period_dialogs import (
    DevicePeriodEditorDialog,
    DevicePeriodListDialog,
    confirm_exported_change,
)
from .dialogs.image_adjustment_dialog import ImageAdjustmentDialog
from .dialogs.image_zone_dialogs import ImageZonesDialog
from .dialogs.indexing_progress_dialog import IndexingProgressDialog
from .dialogs.keyboard_shortcuts_dialog import (
    KeyboardShortcutsDialog,
)
from .dialogs.media_export_dialog import (
    MediaExportDialog,
)
from .dialogs.passage_list_dialog import (
    PassageListDialog,
)
from .dialogs.review_statistics_dialog import ReviewStatisticsDialog
from .dialogs.size_calibration_dialog import (
    SizeCalibrationDialog,
)
from .dialogs.stacomi_export_dialog import StacomiExportDialog
from .dialogs.station_orientation_dialog import StationOrientationDialog
from .dialogs.sysipap_import_dialog import SysipapImportDialog, last_end_key
from .dialogs.taxon_configuration_dialog import TaxonConfigurationDialog
from .dialogs.trace_replay_dialogs import (
    SCOPE_DAY,
    SCOPE_SEQUENCE,
    TraceReplayResultsDialog,
    TraceReplaySettingsDialog,
)
from .dialogs.user_guide_dialog import (
    UserGuideDialog,
)
from .operator_settings import OperatorSettings
from .playback_keyboard_filter import (
    PlaybackKeyboardFilter,
)
from .user_activity_filter import UserActivityFilter
from .widgets.detached_video_window import DetachedVideoWindow, VideoPlaceholder
from .widgets.quick_observation_panel import (
    ObservationDraft,
    QuickObservationPanel,
)
from .widgets.reader_widget import ReaderWidget
from .widgets.video_part_panel import VideoPartPanel
from .workers.background_task_worker import BackgroundTaskWorker
from .workers.day_indexing_worker import DayIndexingWorker
from .workers.frame_sequence_worker import FrameSequenceWorker
from .workers.persistent_video_worker import PersistentVideoWorker

logger = logging.getLogger(__name__)

SETTINGS_CROP_TO_REGION = "display/crop_to_region"
# Réglages d'affichage par station (suffixe : nom du fichier de la base).
SETTINGS_IMAGE_ADJUSTMENTS = "display/image_adjustments/"
SETTINGS_VIDEO_DETACHED = "display/video_detached"
SETTINGS_MAX_SCALE = "display/max_scale/"
MAX_SCALE_CHOICES = (
    (None, "Ajustée à la fenêtre"),
    (1.0, "Taille réelle (×1)"),
    (1.5, "×1,5"),
    (2.0, "×2"),
    (3.0, "×3"),
)


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowIcon(QIcon(str(resource_path("icons/open_fish_reader.ico"))))
        self._opened_station: OpenedStation | None = None
        self._station_service = StationService()
        self._passage_service = PassageService()
        self._playback_queue_service = PlaybackQueueService()
        self._decoded_frames: list[DecodedFrame] = []
        self._current_frame_index = -1

        self._database_backup_service = DatabaseBackupService()

        self._database_information_service = DatabaseInformationService()

        self._settings = QSettings()
        self._operator_settings = OperatorSettings(self._settings)
        self._review_service = ReviewTrackingService()
        self._replay_service = TraceReplayService()
        self._replay_run: ReplayRun | None = None
        self._replay_dialog: TraceReplayResultsDialog | None = None
        self._image_zone_service = ImageZoneService()
        self._image_zones: list[ImageZone] = []
        self._image_adjustments = ImageAdjustments()
        self._image_adjustment_dialog: ImageAdjustmentDialog | None = None
        self._review_tracker = ReviewTimeTracker()
        self._review_session_id: int | None = None
        self._review_day_id: int | None = None
        self._review_baseline_ms = 0
        self._review_operator: str | None = None

        self._theme_manager = None
        self._theme_actions = {}

        self._indexing_thread: QThread | None = None
        self._indexing_worker: DayIndexingWorker | None = None
        self._progress_dialog: IndexingProgressDialog | None = None
        self._frame_thread: QThread | None = None
        self._frame_worker: FrameSequenceWorker | None = None
        self._task_thread: QThread | None = None
        self._task_worker: BackgroundTaskWorker | None = None
        self._task_dialog: IndexingProgressDialog | None = None
        self._task_title = ""
        self._task_on_completed = None

        self._persistent_thread: QThread | None = None
        self._persistent_worker: PersistentVideoWorker | None = None
        self._persistent_mode = False
        self._persistent_buffer_ready = False
        self._persistent_total_frames = 0
        self._persistent_waiting_for_frame = False
        self._persistent_resume_after_frame = False
        self._displayed_frame: DecodedFrame | None = None
        self._device_periods: list[DevicePeriod] = []
        self._device_period_service = DevicePeriodService()

        self._current_day_folder: Path | None = None
        self._video_parts: list[IndexedVideoPart] = []
        self._current_part_index = -1
        self._pending_auto_play = False

        self.setWindowTitle(f"{APP_NAME} - {APP_VERSION}")
        self.resize(1200, 800)

        self.reader_widget = ReaderWidget()
        self.video_part_panel = VideoPartPanel()
        self.video_part_panel.open_requested.connect(self._open_part_from_panel)
        self.video_part_panel.filters_changed.connect(self._update_file_navigation)

        self.quick_observation_taxon_service = QuickObservationTaxonService()
        self.quick_observation_panel = QuickObservationPanel()
        self.quick_observation_panel.draft_requested.connect(self._create_passage_from_draft)

        self._passage_shortcuts = self._create_passage_shortcuts(self)
        # Lecteur dans sa propre fenêtre (autre écran, portrait) : voir _set_video_detached.
        self._detached_window: DetachedVideoWindow | None = None
        self._video_placeholder = VideoPlaceholder()
        self._video_placeholder.hide()
        self._video_placeholder.reattach_requested.connect(self._reattach_video)
        self._video_placeholder.show_window_requested.connect(self._show_detached_window)
        self._docked_splitter_sizes: list[int] | None = None

        self.reader_splitter = QSplitter(Qt.Orientation.Horizontal)

        self.reader_splitter.setChildrenCollapsible(False)

        self.reader_splitter.addWidget(self.video_part_panel)
        self.reader_splitter.addWidget(self.reader_widget)
        self.reader_splitter.addWidget(self.quick_observation_panel)

        self.reader_splitter.setStretchFactor(
            0,
            0,
        )
        self.reader_splitter.setStretchFactor(
            1,
            1,
        )
        self.reader_splitter.setStretchFactor(
            2,
            0,
        )

        self.reader_splitter.setCollapsible(
            0,
            False,
        )
        self.reader_splitter.setCollapsible(
            1,
            False,
        )
        self.reader_splitter.setCollapsible(
            2,
            False,
        )

        self.reader_splitter.setSizes(
            [
                220,
                600,
                320,
            ]
        )

        self.setCentralWidget(self.reader_splitter)

        self._playback = PlaybackController(self)

        self._playback_keyboard_filter = PlaybackKeyboardFilter(
            main_window=self,
            toggle_callback=self._playback.toggle,
            measurement_active_callback=(
                lambda: self.reader_widget.video_widget.interaction_active
            ),
            playback_available_callback=(
                lambda: (
                    self.reader_widget.play_pause_button.isEnabled()
                    and not self._persistent_waiting_for_frame
                )
            ),
            taxon_shortcut_callback=(self.quick_observation_panel.select_taxon_by_shortcut),
            extra_windows_callback=self._detached_windows,
        )

        QApplication.instance().installEventFilter(self._playback_keyboard_filter)
        self._user_activity_filter = UserActivityFilter(
            self._review_tracker.register_activity, self
        )
        QApplication.instance().installEventFilter(self._user_activity_filter)
        self._playback.frame_changed.connect(self._playback_frame_changed)
        self._playback.playing_changed.connect(self._playback_state_changed)
        self.reader_widget.video_widget.zoom_changed.connect(self._video_zoom_changed)
        self._playback.speed_changed.connect(self._playback_speed_changed)
        self._playback.sequence_finished.connect(self._playback_sequence_finished)
        self._passage_dialog: PassageListDialog | None = None

        self.reader_widget.play_pause_button.clicked.connect(self._playback.toggle)
        self.reader_widget.speed_control.decrease_requested.connect(self._playback.decrease_speed)
        self.reader_widget.speed_control.increase_requested.connect(self._playback.increase_speed)
        self.reader_widget.speed_control.reset_requested.connect(self._playback.reset_speed)
        self.reader_widget.previous_file_button.clicked.connect(self._open_previous_file)
        self.reader_widget.next_file_button.clicked.connect(self._open_next_file)
        self.reader_widget.previous_frame_button.clicked.connect(self._show_previous_frame)
        self.reader_widget.next_frame_button.clicked.connect(self._show_next_frame)
        self.reader_widget.export_button.clicked.connect(self._open_media_export)
        self.reader_widget.seek_slider.seek_requested.connect(self._seek_to)
        self.reader_widget.seek_slider.sliderReleased.connect(self._seek_finished)
        # Curseur de position : reprise de la lecture au relâchement, dernière
        # position demandée gardée pendant un décodage en cours.
        self._seek_resume = False
        self._pending_seek_index: int | None = None
        self._video_part_status_service = VideoPartStatusService()
        self._requested_initial_frame = 0

        self._measurement_was_playing = False
        self.quick_observation_panel.measurement_requested.connect(self._start_measurement)

        self.reader_widget.video_widget.measurement_finished.connect(self._finish_measurement)

        self.reader_widget.video_widget.measurement_cancelled.connect(self._measurement_cancelled)
        self.reader_widget.video_widget.measurement_changed.connect(self._measurement_progress)
        self.quick_observation_panel.glass_position_combo.currentIndexChanged.connect(
            self._glass_position_changed
        )
        self._measurement_calibration = None  # relation taille / pixel de la mesure
        self._media_export_service = MediaExportService()

        self._annotation_controller = AnnotationController(
            parent_widget=self,
            video_widget=self.reader_widget.video_widget,
            pause_playback=self._playback.pause,
            show_message=self.statusBar().showMessage,
        )
        self._annotation_controller.event_annotation_changed.connect(
            self.video_part_panel.set_event_annotation
        )

        period_menu = QMenu(self.reader_widget.period_button)
        period_menu.addAction(
            "Débuter une période d'arrêt (heure de l'image)…", self._start_device_period
        )
        period_menu.addAction(
            "Terminer la période en cours (heure de l'image)…", self._end_device_period
        )
        period_menu.addSeparator()
        period_menu.addAction("Toutes les périodes…", self._open_device_periods)
        self.reader_widget.period_button.setMenu(period_menu)

        toolbar = QToolBar("Principal", self)
        toolbar.setMovable(False)
        self.addToolBar(toolbar)
        toolbar.addAction("Ouvrir une station", self.open_station)
        toolbar.addAction("Import Sysipap…", self._import_sysipap)
        self.day_action = toolbar.addAction("Choisir une journée", self.choose_day)
        self.day_action.setEnabled(False)
        toolbar.addSeparator()

        toolbar.addAction(
            "Passages",
            self._open_passage_list,
        )

        toolbar.addAction(
            "Export STACOMI…",
            self._export_to_stacomi,
        )

        toolbar.addAction(
            "Temps de dépouillement",
            self._show_review_statistics,
        )

        analysis_button = QToolButton(self)
        analysis_button.setText("Analyse")
        analysis_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        analysis_menu = QMenu(analysis_button)
        analysis_menu.addAction("Rejouer la détection…", self._run_trace_replay)
        self._replay_summary_action = analysis_menu.addAction(
            "Revoir le dernier bilan…", self._show_replay_results
        )
        self._replay_clear_action = analysis_menu.addAction(
            "Effacer le résultat de l'analyse", self._clear_trace_replay
        )
        self._replay_summary_action.setEnabled(False)
        self._replay_clear_action.setEnabled(False)
        analysis_button.setMenu(analysis_menu)
        toolbar.addWidget(analysis_button)

        dataset_button = QToolButton(self)
        dataset_button.setText("Jeux de données")
        dataset_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        dataset_menu = QMenu(dataset_button)
        dataset_menu.addAction(
            "Exporter les annotations de la station…",
            self._export_dataset,
        )
        dataset_menu.addAction(
            "Agréger des jeux de données…",
            self._aggregate_datasets,
        )
        dataset_button.setMenu(dataset_menu)
        toolbar.addWidget(dataset_button)

        configuration_button = QToolButton(self)
        configuration_button.setText("Configuration")
        configuration_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)

        configuration_menu = QMenu(configuration_button)

        configuration_menu.addAction(
            "Liste des taxons…",
            self._open_taxon_configuration,
        )

        self._size_calibration_action = configuration_menu.addAction(
            "Relations taille / pixels…",
            self._open_size_calibrations,
        )

        configuration_menu.addAction(
            "Orientation de la station…",
            self._open_station_orientation,
        )

        configuration_menu.addAction(
            "Zone utile de l'image (rognage)…",
            lambda: self._open_image_zones(REGION_OF_INTEREST),
        )

        configuration_menu.addAction(
            "Zones d'exclusion de l'analyse…",
            lambda: self._open_image_zones(EXCLUSION),
        )

        self._crop_action = configuration_menu.addAction("Recadrer l'affichage sur la zone utile")
        self._crop_action.setCheckable(True)
        self._crop_action.setChecked(
            str(self._settings.value(SETTINGS_CROP_TO_REGION, "true")).lower() == "true"
        )
        self._crop_action.toggled.connect(self._crop_toggled)

        configuration_menu.addAction(
            "Réglages de l'image (luminosité, gamma)…",
            self._open_image_adjustments,
        )

        scale_menu = configuration_menu.addMenu("Agrandissement maximal de la vidéo")
        scale_group = QActionGroup(self)
        scale_group.setExclusive(True)
        self._max_scale_actions: dict[float | None, QAction] = {}
        for value, label in MAX_SCALE_CHOICES:
            action = scale_menu.addAction(label)
            action.setCheckable(True)
            action.setData(value)
            scale_group.addAction(action)
            action.triggered.connect(lambda _checked=False, v=value: self._set_max_scale(v))
            self._max_scale_actions[value] = action
        self._max_scale_actions[None].setChecked(True)

        self._detach_action = configuration_menu.addAction("Vidéo dans une fenêtre séparée")
        self._detach_action.setCheckable(True)
        self._detach_action.toggled.connect(self._set_video_detached)
        if str(self._settings.value(SETTINGS_VIDEO_DETACHED, "false")).lower() == "true":
            # Après l'affichage de la fenêtre principale.
            QTimer.singleShot(0, lambda: self._detach_action.setChecked(True))

        configuration_menu.addAction(
            "Opérateur du dépouillement…",
            self._change_operator,
        )

        configuration_menu.addSeparator()

        appearance_menu = configuration_menu.addMenu("Apparence")

        themes = (
            ("system", "Système"),
            ("light", "Clair"),
            ("dark", "Sombre"),
        )

        for theme_id, label in themes:
            action = appearance_menu.addAction(label)

            action.setCheckable(True)

            action.triggered.connect(
                lambda checked=False, value=theme_id: self._change_theme(value)
            )

            self._theme_actions[theme_id] = action

        configuration_button.setMenu(configuration_menu)

        toolbar.addWidget(configuration_button)

        toolbar.addSeparator()

        toolbar.addAction(
            "Sauvegarder la base…",
            self._backup_database,
        )

        toolbar.addSeparator()

        help_button = QToolButton(self)
        help_button.setText("Aide")
        help_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        help_menu = QMenu(help_button)
        help_menu.addAction(
            "Guide rapide…",
            self._show_user_guide,
        )

        help_menu.addAction(
            "Raccourcis clavier…",
            self._show_keyboard_shortcuts,
        )

        help_menu.addSeparator()

        help_menu.addAction(
            "Ouvrir le dossier des journaux",
            self._open_log_folder,
        )

        help_menu.addSeparator()

        help_menu.addAction(
            "À propos…",
            self._show_about,
        )
        help_button.setMenu(help_menu)
        toolbar.addWidget(help_button)
        toolbar.addSeparator()

        toolbar.addAction(
            "Quitter",
            self.close,
        )

        self._create_review_status_widgets()
        self.statusBar().showMessage("Prêt")

    def open_station(self) -> None:
        selected_folder = QFileDialog.getExistingDirectory(
            self,
            "Ouvrir le dossier d'une station",
        )
        if not selected_folder:
            return
        self.open_station_folder(Path(selected_folder))

    def open_station_folder(self, selected_folder: Path) -> None:
        logger.info(
            "Ouverture de station demandée : %s",
            selected_folder,
        )

        try:
            opened_station = self._station_service.open_station(selected_folder)
        except (OpenFishReaderError, OSError, ValueError) as error:
            logger.exception(
                "Échec de l'ouverture de la station : %s",
                selected_folder,
            )
            QMessageBox.critical(self, "Station invalide", str(error))
            return

        self._playback.pause()
        self._stop_persistent_worker()
        self._stop_frame_worker()
        self._displayed_frame = None
        self._close_opened_station()
        self._opened_station = opened_station
        logger.info(
            ("Station ouverte : %s | base=%s | jours=%s"),
            opened_station.station.name,
            opened_station.database_path,
            opened_station.detected_day_count,
        )
        self._annotation_controller.set_station(
            opened_station.database_path,
            opened_station.station_id,
        )
        self._reload_quick_observation_taxa()
        self._clear_trace_replay()
        self._video_parts = []
        self._current_part_index = -1
        self._current_day_folder = None
        self._reload_image_zones()
        self._load_image_adjustments()
        self._load_max_scale()
        self._reload_device_periods()
        self.reader_widget.period_button.setEnabled(True)
        self.reader_widget.export_button.setEnabled(False)
        self.reader_widget.station_label.setText(f"Station : {opened_station.station.name}")
        self.reader_widget.day_label.setText("Journée : -")
        self.reader_widget.clear_video_information()
        self.reader_widget.set_navigation_enabled(False, False)
        self.day_action.setEnabled(True)
        self.statusBar().showMessage(f"Station ouverte : {opened_station.station.name}")
        self.choose_day()

    def choose_day(self) -> None:
        if self._opened_station is None:
            return
        rows = self._opened_station.connection.execute(
            """
            SELECT day_date, event_count, video_part_count
            FROM days
            ORDER BY day_date
            """
        ).fetchall()
        indexed_days = {
            str(row["day_date"]): (
                int(row["event_count"]),
                int(row["video_part_count"]),
            )
            for row in rows
        }
        dialog = DaySelectionDialog(
            self._opened_station.day_folders,
            indexed_days,
            self,
            summaries=self._review_service.list_day_summaries(
                self._opened_station.database_path,
                self._opened_station.station_id,
            ),
        )
        dialog.day_selected.connect(self._start_day_indexing)
        dialog.exec()

    def _start_day_indexing(self, day_folder: Path, force: bool) -> None:
        if self._opened_station is None or self._indexing_thread is not None:
            return
        self._current_day_folder = day_folder
        self._progress_dialog = IndexingProgressDialog(self)
        self._indexing_thread = QThread(self)
        self._indexing_worker = DayIndexingWorker(
            self._opened_station.database_path,
            self._opened_station.station.source_folder,
            day_folder,
            force,
        )
        self._indexing_worker.moveToThread(self._indexing_thread)
        self._indexing_thread.started.connect(self._indexing_worker.run)
        self._indexing_worker.progress.connect(self._progress_dialog.update_progress)
        self._indexing_worker.completed.connect(self._day_indexed)
        self._indexing_worker.failed.connect(self._indexing_failed)
        self._indexing_worker.cancelled.connect(self._indexing_cancelled)
        self._indexing_worker.finished.connect(self._indexing_thread.quit)
        self._indexing_worker.finished.connect(self._indexing_worker.deleteLater)
        self._indexing_thread.finished.connect(self._indexing_finished)
        self._progress_dialog.cancel_button.clicked.connect(self._indexing_worker.cancel)
        self._progress_dialog.show()
        self._indexing_thread.start()

    @Slot(int, int, int, bool)
    def _day_indexed(
        self,
        event_count: int,
        part_count: int,
        duration_ms: int,
        skipped: bool,
    ) -> None:
        if self._opened_station is None or self._current_day_folder is None:
            return
        day_folder = self._current_day_folder
        self.reader_widget.day_label.setText(f"Journée : {day_folder.name}")
        self._begin_review_session(day_folder.name)
        self._video_parts = self._playback_queue_service.load_day(
            self._opened_station.database_path,
            self._opened_station.station.source_folder,
            day_folder.name,
        )
        self.video_part_panel.set_parts(self._video_parts)
        if self._replay_run is not None:
            self.video_part_panel.set_analysis_states(self._replay_run.outcome_by_event())
        self._current_part_index = -1
        state = (
            "Journée inchangée, index SQLite réutilisé."
            if skipped
            else "Index différentiel mis à jour."
        )
        self.statusBar().showMessage(
            f"{state} {event_count} événements, {part_count} parties, {duration_ms / 1000:.3f} s."
        )
        if not self._video_parts:
            self.reader_widget.clear_video_information()
            self.reader_widget.set_navigation_enabled(False, False)
            QMessageBox.information(
                self,
                "Journée vide",
                "Aucune partie vidéo n'est disponible pour cette journée.",
            )
            return

        if not self._video_parts:
            self.reader_widget.clear_video_information()
            self.video_part_panel.set_parts([])
            self.reader_widget.set_navigation_enabled(
                False,
                False,
            )

            QMessageBox.information(
                self,
                "Journée vide",
                "Aucune partie vidéo valide n'est disponible pour cette journée.",
            )
            return

        first_index = self.video_part_panel.first_visible_row()
        if first_index is None:
            self.reader_widget.clear_video_information()
            self.reader_widget.set_navigation_enabled(False, False)
            self.statusBar().showMessage(
                f"{state} Aucune séquence ne correspond aux filtres actifs."
            )
            return

        self._open_part(first_index)

    @Slot(str)
    def _indexing_failed(self, message: str) -> None:
        QMessageBox.critical(self, "Erreur d'indexation", message)
        self.statusBar().showMessage("Échec de l'indexation")
        logger.error(
            "Échec de l'indexation : %s",
            message,
        )

    @Slot()
    def _indexing_cancelled(self) -> None:
        self.statusBar().showMessage("Indexation annulée")
        logger.info("Indexation annulée")

    @Slot()
    def _indexing_finished(self) -> None:
        if self._progress_dialog is not None:
            self._progress_dialog.close()
        if self._indexing_thread is not None:
            self._indexing_thread.deleteLater()
        self._progress_dialog = None
        self._indexing_thread = None
        self._indexing_worker = None

    def _open_previous_file(self) -> None:
        previous_index = self.video_part_panel.next_visible_row(self._current_part_index, -1)
        if previous_index is None:
            return
        if self.reader_widget.video_widget.interaction_active:
            return

        self._pending_auto_play = self._playback.is_playing
        self._requested_initial_frame = 0

        self._open_part(previous_index)

    def _open_next_file(self) -> None:
        next_index = self.video_part_panel.next_visible_row(self._current_part_index, 1)
        if next_index is None:
            return
        if self.reader_widget.video_widget.interaction_active:
            return

        self._pending_auto_play = self._playback.is_playing
        self._requested_initial_frame = 0

        self._open_part(next_index)

    def _open_part(self, index: int) -> None:
        if self._frame_thread is not None:
            return
        if index < 0 or index >= len(self._video_parts):
            self.reader_widget.export_button.setEnabled(False)
            return
        if self.reader_widget.video_widget.interaction_active:
            return

        self.reader_widget.export_button.setEnabled(False)

        # Sauvegarde de l'ancien fichier avant de
        # changer _current_part_index.
        self._save_current_video_position()

        self._playback.pause()

        if not self._stop_persistent_worker():
            QMessageBox.warning(
                self,
                "Lecteur vidéo occupé",
                "Le fichier vidéo précédent ne peut pas encore être fermé.",
            )
            return
        self._current_part_index = index
        self.video_part_panel.set_current_row(index)
        self.video_part_panel.mark_in_progress(index)
        part = self._video_parts[index]
        self._annotation_controller.set_current_part(part)
        self._apply_view_region()
        self.reader_widget.video_widget.reset_zoom()
        if self._opened_station is not None:
            self._video_part_status_service.mark_opened(
                self._opened_station.database_path,
                part.id,
            )
        self.reader_widget.export_button.setEnabled(part.video_path.is_file())

        self._decoded_frames = []
        self._current_frame_index = -1
        self._pending_seek_index = None
        self._seek_resume = False
        self._persistent_mode = False
        self._persistent_buffer_ready = False
        self._persistent_total_frames = 0
        self._persistent_waiting_for_frame = False
        self._persistent_resume_after_frame = False
        self._persistent_requested_frame_index = None
        self._displayed_frame = None

        self.reader_widget.file_label.setText(f"Fichier : {part.video_path.name}")
        self.reader_widget.event_label.setText(f"Événement : {part.source_event_id}")
        self.reader_widget.part_label.setText(
            f"Partie : {part.part_number}    Fichier {index + 1}/{len(self._video_parts)}"
        )
        self.reader_widget.frame_label.setText("Image : chargement...")
        self.reader_widget.timestamp_label.setText("Horodatage : chargement...")
        self.reader_widget.set_file_navigation_enabled(False, False)
        self.reader_widget.set_frame_navigation_enabled(False, False)
        self.reader_widget.play_pause_button.setEnabled(False)

        cache_decision = decide_full_cache(part)
        if cache_decision.allow_full_cache:
            self._start_full_cache_loading(part)
            return

        self._persistent_mode = True
        self._start_persistent_loading(part)

    def _start_full_cache_loading(self, part: IndexedVideoPart) -> None:
        self._frame_thread = QThread(self)
        self._frame_worker = FrameSequenceWorker(part)
        self._frame_worker.moveToThread(self._frame_thread)
        self._frame_thread.started.connect(self._frame_worker.run)
        self._frame_worker.completed.connect(self._frame_sequence_ready)
        self._frame_worker.failed.connect(self._first_frame_failed)
        self._frame_worker.finished.connect(self._frame_thread.quit)
        self._frame_worker.finished.connect(self._frame_worker.deleteLater)
        self._frame_thread.finished.connect(self._frame_worker_finished)
        self._frame_thread.start()

    def _start_persistent_loading(self, part: IndexedVideoPart) -> None:
        self._persistent_thread = QThread(self)
        self._persistent_worker = PersistentVideoWorker(part)
        self._persistent_worker.moveToThread(self._persistent_thread)
        self._persistent_thread.started.connect(self._persistent_worker.run)
        self._persistent_worker.opened.connect(self._persistent_opened)
        self._persistent_worker.frame_ready.connect(self._persistent_frame_ready)
        self._persistent_worker.buffer_changed.connect(self._persistent_buffer_changed)
        self._persistent_worker.stream_ended.connect(self._persistent_stream_ended)
        self._persistent_worker.failed.connect(self._first_frame_failed)
        self._persistent_worker.finished.connect(
            self._persistent_thread.quit,
            Qt.ConnectionType.DirectConnection,
        )

        self._persistent_thread.finished.connect(self._persistent_worker.deleteLater)

        self._persistent_thread.finished.connect(self._persistent_finished)
        self._persistent_thread.start()

    @Slot(object)
    def _frame_sequence_ready(self, frames: list[DecodedFrame]) -> None:
        if not frames:
            self._first_frame_failed("La vidéo ne contient aucune image.")
            return
        if self._current_part_index < 0 or self._current_part_index >= len(self._video_parts):
            return
        part = self._video_parts[self._current_part_index]
        self._decoded_frames = frames
        self._current_frame_index = -1

        initial_index = min(
            self._requested_initial_frame,
            len(frames) - 1,
        )

        self._playback.load_sequence(
            frame_count=len(frames),
            fps=part.recording_fps,
            initial_index=initial_index,
        )

        self._requested_initial_frame = 0
        self.reader_widget.play_pause_button.setEnabled(len(frames) > 1)
        if self._pending_auto_play:
            self._pending_auto_play = False
            self._playback.play()

    def _show_previous_frame(self) -> None:
        if self._playback.is_playing or self._persistent_waiting_for_frame:
            return

        self._playback.set_current_index(self._current_frame_index - 1)

    def _show_next_frame(self) -> None:
        if self._playback.is_playing or self._persistent_waiting_for_frame:
            return

        self._playback.set_current_index(self._current_frame_index + 1)

    @Slot(int)
    def _playback_frame_changed(self, index: int) -> None:
        self._current_frame_index = index
        self._display_current_frame()

    def _display_current_frame(self) -> None:
        if self._current_frame_index < 0:
            return

        if not self._persistent_mode:
            if self._current_frame_index >= len(self._decoded_frames):
                return

            frame = self._decoded_frames[self._current_frame_index]
            self._show_decoded_frame(frame)
            return

        worker = self._persistent_worker

        if worker is None:
            return

        # Une seule demande distante peut être active.
        if self._persistent_waiting_for_frame:
            return

        cached_frame = worker.buffer.get(self._current_frame_index)

        if cached_frame is not None:
            self._show_decoded_frame(cached_frame)
            worker.set_displayed_index(self._current_frame_index)
            return

        requested_index = self._current_frame_index

        self._persistent_waiting_for_frame = True
        self._persistent_requested_frame_index = requested_index
        self._persistent_resume_after_frame = self._playback.is_playing

        # Empêcher un second déplacement logique pendant
        # le seek.
        self.reader_widget.set_frame_navigation_enabled(
            False,
            False,
        )
        self.reader_widget.play_pause_button.setEnabled(False)

        if self._playback.is_playing:
            self._playback.pause()

        worker.request_frame(requested_index)

    def _show_decoded_frame(self, frame: DecodedFrame) -> None:
        if self._current_part_index < 0 or self._current_part_index >= len(self._video_parts):
            return
        self._displayed_frame = frame
        frame_count = self._frame_count()
        timestamp = frame.absolute_timestamp.isoformat(timespec="milliseconds")
        self.reader_widget.video_widget.set_image(frame.image)
        self._sync_image_adjustment_dialog(frame)
        self._annotation_controller.set_current_frame(frame)
        self.reader_widget.frame_label.setText(f"Image : {frame.frame_number + 1}/{frame_count}")
        self.reader_widget.set_position(
            frame.frame_number,
            frame_count,
            self._video_parts[self._current_part_index].recording_fps,
        )
        self.reader_widget.timestamp_label.setText(f"Horodatage : {timestamp}")
        self._update_period_banner()
        # Après la fin de la journée, le bouton est désactivé : il redevient
        # disponible dès qu'on revient sur une image (flèches, curseur).
        self.reader_widget.play_pause_button.setEnabled(
            frame_count > 1 and (not self._persistent_mode or self._persistent_buffer_ready)
        )
        self.reader_widget.set_frame_navigation_enabled(
            has_previous_frame=(not self._playback.is_playing and frame.frame_number > 0),
            has_next_frame=(not self._playback.is_playing and frame.frame_number + 1 < frame_count),
        )

    @Slot(str)
    def _first_frame_failed(
        self,
        message: str,
    ) -> None:
        self._playback.pause()

        failed_part_index = self._current_part_index
        video_part_id = self._current_video_part_id()

        self._persistent_waiting_for_frame = False
        self._persistent_requested_frame_index = None
        self._persistent_resume_after_frame = False
        self._displayed_frame = None

        self.reader_widget.video_widget.clear()
        self._annotation_controller.set_current_frame(None)
        self.reader_widget.frame_label.setText("Image : erreur")
        self.reader_widget.timestamp_label.setText("Horodatage : -")
        self.reader_widget.set_frame_navigation_enabled(
            False,
            False,
        )
        self.reader_widget.play_pause_button.setEnabled(False)

        if self._opened_station is not None and video_part_id is not None:
            self._video_part_status_service.mark_error(
                self._opened_station.database_path,
                video_part_id,
                message,
            )

        if failed_part_index >= 0:
            self.video_part_panel.mark_error(
                failed_part_index,
                message,
            )

        self._decoded_frames = []
        self._current_frame_index = -1

        QMessageBox.critical(
            self,
            "Erreur vidéo",
            message,
        )
        self.statusBar().showMessage("Échec du décodage vidéo")
        logger.error(
            "Échec du décodage vidéo : %s",
            message,
        )

    @Slot()
    def _frame_worker_finished(self) -> None:
        if self._frame_thread is not None:
            self._frame_thread.deleteLater()
        self._frame_thread = None
        self._frame_worker = None
        self._update_file_navigation()

    def _update_file_navigation(self) -> None:
        # La navigation suit uniquement les séquences visibles avec les filtres.
        panel = self.video_part_panel
        self.reader_widget.set_navigation_enabled(
            has_previous_file=panel.next_visible_row(self._current_part_index, -1) is not None,
            has_next_file=panel.next_visible_row(self._current_part_index, 1) is not None,
        )

    @Slot(bool)
    def _playback_state_changed(self, playing: bool) -> None:
        self.reader_widget.set_playing(playing)
        # Zoom à la molette seulement à l'arrêt ; la lecture repart sur l'image entière.
        self.reader_widget.video_widget.set_zoom_enabled(not playing)
        self._review_tracker.set_playing(playing)
        if playing:
            self._create_review_session_row()
        self._refresh_review_clock()
        frame_count = self._frame_count()
        self.reader_widget.set_frame_navigation_enabled(
            has_previous_frame=(not playing and self._current_frame_index > 0),
            has_next_frame=(not playing and self._current_frame_index + 1 < frame_count),
        )
        if self._persistent_worker is not None:
            self._persistent_worker.set_playing(playing)

    @Slot(float)
    def _video_zoom_changed(self, zoom: float) -> None:
        if zoom > 1.0:
            self.statusBar().showMessage(
                f"Zoom ×{zoom:.1f} : glisser pour se déplacer, double-clic pour l'image entière.",
                4000,
            )
        else:
            self.statusBar().showMessage("Zoom : image entière.", 2000)

    @Slot(float)
    def _playback_speed_changed(self, speed: float) -> None:
        self.reader_widget.speed_control.set_speed(speed)
        if self._persistent_worker is not None:
            self._persistent_worker.set_playback_speed(speed)

    @Slot(int, float)
    def _persistent_opened(self, frame_count: int, fps: float) -> None:
        self._persistent_total_frames = frame_count
        initial_index = min(
            self._requested_initial_frame,
            frame_count - 1,
        )

        self._playback.load_sequence(
            frame_count=frame_count,
            fps=fps,
            initial_index=initial_index,
        )
        self.reader_widget.play_pause_button.setEnabled(False)
        if self._persistent_worker is not None:
            self._persistent_worker.set_playback_speed(self._playback.speed)
            self._persistent_worker.set_playing(False)
            self._persistent_worker.request_frame(initial_index)
        self._requested_initial_frame = 0

    @Slot(int, object)
    def _persistent_frame_ready(
        self,
        frame_index: int,
        frame: DecodedFrame,
    ) -> None:
        if not self._persistent_mode:
            return

        requested_index = self._persistent_requested_frame_index

        # Une réponse obsolète ne doit pas libérer une
        # autre demande, mais une réponse attendue doit
        # toujours déverrouiller l'interface.
        if requested_index is not None and frame_index != requested_index:
            return

        resume_playback = self._persistent_resume_after_frame

        self._persistent_waiting_for_frame = False
        self._persistent_requested_frame_index = None
        self._persistent_resume_after_frame = False

        # La position logique devient celle réellement
        # reçue après le seek.
        self._current_frame_index = frame_index
        self._playback.set_current_index(frame_index)

        self._show_decoded_frame(frame)

        worker = self._persistent_worker

        if worker is not None:
            worker.set_displayed_index(frame_index)

        self.reader_widget.play_pause_button.setEnabled(
            self._persistent_buffer_ready and self._frame_count() > 1
        )

        self.reader_widget.set_frame_navigation_enabled(
            has_previous_frame=(frame_index > 0),
            has_next_frame=(frame_index + 1 < self._frame_count()),
        )

        # Curseur déplacé pendant le décodage : on va à la dernière position demandée.
        pending = self._pending_seek_index
        self._pending_seek_index = None
        if pending is not None and pending != frame_index:
            self._playback.set_current_index(pending)
            if resume_playback:
                if self._persistent_waiting_for_frame:
                    # Reprise après l'arrivée de cette nouvelle image.
                    self._persistent_resume_after_frame = True
                else:
                    self._playback.play()
            return

        if resume_playback:
            self._playback.play()

    @Slot(int)
    def _seek_to(self, frame_index: int) -> None:
        """Position choisie avec le curseur (la lecture est suspendue pendant le geste)."""
        if not 0 <= self._current_part_index < len(self._video_parts):
            return
        if self._playback.is_playing:
            self._seek_resume = True
            self._playback.pause()
        if self._persistent_waiting_for_frame:
            self._pending_seek_index = frame_index
            return
        self._playback.set_current_index(frame_index)
        if self._seek_resume and not self.reader_widget.seek_slider.isSliderDown():
            # Simple clic sur la barre : la lecture reprend aussitôt.
            self._seek_finished()

    @Slot()
    def _seek_finished(self) -> None:
        if not self._seek_resume:
            return
        self._seek_resume = False
        if self._persistent_waiting_for_frame:
            self._persistent_resume_after_frame = True
        else:
            self._playback.play()

    @Slot(int, int, int)
    def _persistent_buffer_changed(
        self,
        first_index: int,
        last_index: int,
        _used_bytes: int,
    ) -> None:
        if self._persistent_buffer_ready or self._current_part_index < 0:
            return

        buffered_count = last_index - first_index + 1
        part = self._video_parts[self._current_part_index]

        if self._pending_auto_play:
            required_seconds = 0.75
        else:
            required_seconds = 1.5

        required_frames = min(
            self._frame_count(),
            max(5, round(part.recording_fps * required_seconds)),
        )
        if first_index != 0 or buffered_count < required_frames:
            return

        self._persistent_buffer_ready = True
        self.reader_widget.play_pause_button.setEnabled(self._frame_count() > 1)

        # Un changement automatique de fichier attend un vrai tampon, pas
        # seulement la première image, afin de conserver la fluidité.
        if self._pending_auto_play:
            self._pending_auto_play = False
            self._playback.play()

    @Slot(int)
    def _persistent_stream_ended(
        self,
        actual_frame_count: int,
    ) -> None:
        if not self._persistent_mode or actual_frame_count <= 0:
            return

        self._persistent_total_frames = actual_frame_count

        self._playback.set_frame_count(actual_frame_count)
        self._persistent_waiting_for_frame = False
        self._persistent_resume_after_frame = False

    @Slot()
    def _persistent_finished(self) -> None:
        self._update_file_navigation()

    def _frame_count(self) -> int:
        if self._persistent_mode:
            return self._persistent_total_frames
        return len(self._decoded_frames)

    def _stop_persistent_worker(self) -> bool:
        worker = self._persistent_worker
        thread = self._persistent_thread

        if worker is None and thread is None:
            self._persistent_mode = False
            return True

        self._playback.pause()

        if worker is not None:
            # stop() ne réalise aucun décodage.
            # Il positionne un threading.Event thread-safe.
            worker.stop()

        if thread is not None:
            # Enregistre également une demande de sortie
            # de la boucle événementielle du QThread.
            thread.requestInterruption()
            thread.quit()

            if not thread.wait(5000):
                self.statusBar().showMessage("Le décodeur vidéo ne s'est pas arrêté.")
                return False

            thread.deleteLater()

        if self._persistent_worker is worker:
            self._persistent_worker = None

        if self._persistent_thread is thread:
            self._persistent_thread = None

        self._persistent_mode = False
        self._persistent_buffer_ready = False
        self._persistent_waiting_for_frame = False
        self._persistent_resume_after_frame = False
        self._persistent_requested_frame_index = None

        return True

    def _stop_frame_worker(self) -> None:
        if self._frame_thread is None:
            return
        self._frame_thread.quit()
        self._frame_thread.wait(3000)
        self._frame_thread = None
        self._frame_worker = None

    def _close_opened_station(self) -> None:
        self._end_review_session()
        if self._opened_station is not None:
            self._opened_station.connection.close()
            self._opened_station = None

    def closeEvent(
        self,
        event: QCloseEvent,
    ) -> None:
        logger.info("Fermeture de la fenêtre principale")
        if self._detached_window is not None:
            if self.video_detached:
                self._detached_window.save_geometry()
            self._detached_window.hide()

        try:
            self._playback.pause()

            if self._indexing_worker is not None:
                self._indexing_worker.cancel()

            if self._indexing_thread is not None:
                self._indexing_thread.quit()

                if not self._indexing_thread.wait(3000):
                    logger.warning("Le thread d'indexation ne s'est pas arrêté sous 3 secondes.")

            if self._persistent_thread is not None:
                self._stop_persistent_worker()

            if self._frame_thread is not None:
                self._stop_frame_worker()

            if self._task_worker is not None:
                self._task_worker.cancel()
            if self._task_thread is not None and not self._task_thread.wait(10000):
                logger.warning("La tâche en arrière-plan ne s'est pas arrêtée sous 10 secondes.")

            if self._opened_station is not None:
                if 0 <= self._current_part_index < len(self._video_parts):
                    self._save_current_video_position()

                self._close_opened_station()

        except Exception:
            logger.exception("Erreur pendant la fermeture de l'application")

        event.accept()

    def keyPressEvent(
        self,
        event: QKeyEvent,
    ) -> None:
        if self._handle_reader_key(event, self.focusWidget()):
            event.accept()
            return
        super().keyPressEvent(event)

    def _handle_reader_key(self, event: QKeyEvent, focused_widget: QWidget | None) -> bool:
        """Vitesse et navigation au clavier ; aussi depuis la fenêtre vidéo détachée."""
        modifiers = event.modifiers()
        key = event.key()

        if self.reader_widget.video_widget.interaction_active:
            return True

        # Les raccourcis de vitesse restent utilisables
        # même si le focus est dans un champ du panneau.
        if modifiers & Qt.KeyboardModifier.ControlModifier and key in (
            Qt.Key.Key_Plus,
            Qt.Key.Key_Equal,
        ):
            self._playback.increase_speed()
            return True

        if modifiers & Qt.KeyboardModifier.ControlModifier and key == Qt.Key.Key_Minus:
            self._playback.decrease_speed()
            return True

        # Dans un champ de saisie, Qt conserve les
        # lettres, chiffres, signes, flèches et espace.
        if isinstance(focused_widget, (QLineEdit, QTextEdit, QSpinBox, QComboBox)):
            return False

        # Navigation vidéo uniquement sans Ctrl,
        # Maj ou Alt.
        if modifiers == Qt.KeyboardModifier.NoModifier:
            actions = {
                Qt.Key.Key_Left: self._show_previous_frame,
                Qt.Key.Key_Right: self._show_next_frame,
                Qt.Key.Key_Up: self._open_previous_file,
                Qt.Key.Key_Down: self._open_next_file,
            }
            action = actions.get(key)
            if action is not None:
                action()
                return True
        return False

    @Slot()
    def _playback_sequence_finished(
        self,
    ) -> None:
        current_part_index = self._current_part_index
        video_part_id = self._current_video_part_id()

        if self._opened_station is not None and video_part_id is not None:
            self._video_part_status_service.mark_completed(
                self._opened_station.database_path,
                video_part_id,
                self._current_frame_index,
            )

        if current_part_index >= 0:
            self.video_part_panel.mark_read(current_part_index)

        next_index = self.video_part_panel.next_visible_row(current_part_index, 1)

        if next_index is None:
            self._pending_auto_play = False

            self.reader_widget.play_pause_button.setText("Lecture")
            self.reader_widget.play_pause_button.setEnabled(False)
            self.reader_widget.set_frame_navigation_enabled(
                has_previous_frame=(self._current_frame_index > 0),
                has_next_frame=False,
            )
            self.statusBar().showMessage(
                "Fin des séquences filtrées"
                if self.video_part_panel.filter_state.is_active
                else "Fin de la journée"
            )
            return

        self._pending_auto_play = True
        self._open_part(next_index)

    def _open_part_from_panel(
        self,
        index: int,
    ) -> None:
        if not (0 <= index < len(self._video_parts)):
            return

        part = self._video_parts[index]

        self._pending_auto_play = False
        self._requested_initial_frame = (
            part.last_viewed_frame if part.last_viewed_frame is not None else 0
        )

        self._open_part(index)

    def _current_video_part_id(self) -> int | None:
        if not 0 <= self._current_part_index < len(self._video_parts):
            return None
        return self._video_parts[self._current_part_index].id

    def _save_current_video_position(
        self,
    ) -> None:
        if self._opened_station is None or self._current_frame_index < 0:
            return

        video_part_id = self._current_video_part_id()

        if video_part_id is None:
            return

        self._video_part_status_service.update_position(
            self._opened_station.database_path,
            video_part_id,
            self._current_frame_index,
        )

    def _open_taxon_configuration(self) -> None:
        if self._opened_station is None:
            QMessageBox.information(
                self,
                "Aucune station",
                "Ouvrez d'abord une station pour configurer son catalogue.",
            )
            return

        dialog = TaxonConfigurationDialog(
            self._opened_station.database_path,
            self,
        )

        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._reload_quick_observation_taxa()

    def _reload_quick_observation_taxa(self) -> None:
        if self._opened_station is None:
            self.quick_observation_panel.set_taxa([])
            self._annotation_controller.set_taxa([])
            return

        taxa = self.quick_observation_taxon_service.list_active(self._opened_station.database_path)
        self.quick_observation_panel.set_taxa(taxa)
        self._annotation_controller.set_taxa(taxa)

    @Slot(object)
    def _preview_observation_draft(
        self,
        draft: ObservationDraft,
    ) -> None:
        direction_labels = {
            -1: "dévalaison",
            0: "indéterminé",
            1: "montaison",
        }
        self.statusBar().showMessage(
            f"Brouillon : {draft.tax_code} ×{draft.individual_count} — "
            f"{direction_labels[draft.direction]}. "
            "Aucune donnée n'a encore été enregistrée."
        )
        self.quick_observation_panel.reset_after_draft()

    @Slot(object)
    def _create_passage_from_draft(
        self,
        draft: ObservationDraft,
    ) -> None:
        if self._opened_station is None:
            QMessageBox.information(
                self,
                "Aucune station",
                "Ouvrez d'abord une station.",
            )
            return

        video_part_id = self._current_video_part_id()

        if video_part_id is None:
            QMessageBox.information(
                self,
                "Aucune séquence",
                "Ouvrez d'abord une séquence vidéo.",
            )
            return

        frame = self._displayed_frame

        if frame is None:
            QMessageBox.information(
                self,
                "Aucune image",
                "Aucune image vidéo n'est actuellement affichée.",
            )
            return

        was_playing = self._playback.is_playing

        if was_playing:
            self._playback.pause()

        try:
            self._passage_service.create(
                self._opened_station.database_path,
                PassageInput(
                    station_id=(self._opened_station.station_id),
                    video_part_id=video_part_id,
                    taxon_id=draft.taxon_id,
                    frame_number=(frame.frame_number),
                    position_ms=frame.position_ms,
                    observed_at=(frame.absolute_timestamp),
                    individual_count=(draft.individual_count),
                    direction=draft.direction,
                    confidence=draft.confidence,
                    needs_review=(draft.needs_review),
                    glass_position=(draft.glass_position),
                    length_mm=draft.length_mm,
                    length_pixels=draft.length_pixels,
                    calibration_id=draft.calibration_id,
                    measurement_method=(draft.measurement_method),
                    measurement_points=(draft.measurement_points),
                    comment=draft.comment,
                ),
            )

        except (
            OSError,
            RuntimeError,
            ValueError,
        ) as error:
            QMessageBox.critical(
                self,
                "Enregistrement impossible",
                str(error),
            )
            return

        logger.info(
            ("Passage créé : video_part_id=%s taxon_id=%s frame=%s count=%s direction=%s"),
            video_part_id,
            draft.taxon_id,
            frame.frame_number,
            draft.individual_count,
            draft.direction,
        )

        self._update_video_part_observation_count(video_part_id)

        if self._passage_dialog is not None and self._passage_dialog.isVisible():
            self._passage_dialog.reload()

        self.quick_observation_panel.reset_after_draft()

        direction_labels = {
            -1: "dévalaison",
            0: "sens indéterminé",
            1: "montaison",
        }

        self.statusBar().showMessage(
            f"Passage enregistré : "
            f"{draft.tax_code} "
            f"×{draft.individual_count}, "
            f"{direction_labels[draft.direction]}, "
            f"image {frame.frame_number + 1}"
        )

        if was_playing:
            self._playback.play()

    def _update_video_part_observation_count(
        self,
        video_part_id: int,
    ) -> None:
        if self._opened_station is None:
            return

        connection = open_database(self._opened_station.database_path)

        try:
            row = connection.execute(
                """
                SELECT
                    observation_count,
                    review_status
                FROM video_parts
                WHERE id = ?
                """,
                (video_part_id,),
            ).fetchone()
        finally:
            connection.close()

        if row is None:
            return

        observation_count = int(row["observation_count"])

        target_index = None

        for index, part in enumerate(self._video_parts):
            if part.id == video_part_id:
                target_index = index
                break

        if target_index is None:
            return

        self.video_part_panel.set_observation_count(
            target_index,
            observation_count,
        )

    def _request_passage_direction(
        self,
        direction: int,
    ) -> None:
        focused_widget = self.focusWidget()

        if isinstance(
            focused_widget,
            (
                QLineEdit,
                QTextEdit,
                QSpinBox,
                QComboBox,
            ),
        ):
            return

        if self._persistent_waiting_for_frame:
            return

        if (
            self._opened_station is None
            or self._current_part_index < 0
            or self._displayed_frame is None
        ):
            self.statusBar().showMessage("Aucune image disponible pour enregistrer un passage.")
            return

        if not (self.quick_observation_panel.request_direction(direction)):
            self.statusBar().showMessage("Sélectionnez d'abord une espèce.")

    def _open_passage_list(self) -> None:
        if self._opened_station is None:
            QMessageBox.information(
                self,
                "Aucune station",
                "Ouvrez d'abord une station.",
            )
            return

        current_day = None

        if self._current_day_folder is not None:
            try:
                current_day = datetime.strptime(
                    self._current_day_folder.name,
                    "%Y-%m-%d",
                ).date()
            except ValueError:
                current_day = None

        if self._passage_dialog is not None and self._passage_dialog.isVisible():
            self._passage_dialog.raise_()
            self._passage_dialog.activateWindow()
            self._passage_dialog.reload()
            return

        self._passage_dialog = PassageListDialog(
            database_path=(self._opened_station.database_path),
            station_id=(self._opened_station.station_id),
            current_day=current_day,
            parent=self,
        )

        self._passage_dialog.passage_open_requested.connect(self._open_passage_in_reader)
        self._passage_dialog.passages_changed.connect(self._update_video_part_observation_count)

        self._passage_dialog.finished.connect(self._passage_dialog_closed)

        self._passage_dialog.show()

    def _passage_dialog_closed(
        self,
        _result: int,
    ) -> None:
        if self._passage_dialog is not None:
            self._passage_dialog.deleteLater()

        self._passage_dialog = None

    @Slot(int, int)
    def _open_passage_in_reader(
        self,
        video_part_id: int,
        frame_number: int,
    ) -> None:
        target_index = None

        for index, part in enumerate(self._video_parts):
            if part.id == video_part_id:
                target_index = index
                break

        if target_index is None:
            QMessageBox.warning(
                self,
                "Séquence indisponible",
                ("La séquence du passage n'est pas chargée dans la journée courante."),
            )
            return

        self._pending_auto_play = False
        self._requested_initial_frame = max(
            0,
            frame_number,
        )

        self._open_part(target_index)

    # Périodes de fonctionnement des dispositifs ---------------------------------

    def _reload_device_periods(self) -> None:
        self._device_periods = (
            self._device_period_service.list_for_station(
                self._opened_station.database_path, self._opened_station.station_id
            )
            if self._opened_station is not None
            else []
        )
        self._update_period_banner()

    def _displayed_time(self) -> datetime | None:
        frame = self._displayed_frame
        return frame.absolute_timestamp if frame is not None else None

    def _update_period_banner(self) -> None:
        moment = self._displayed_time()
        banner = banner_text(self._device_periods, moment) if moment is not None else None
        if banner is None:
            self.reader_widget.set_period_banner(None)
        else:
            self.reader_widget.set_period_banner(*banner)

    def _start_device_period(self) -> None:
        if self._opened_station is None:
            return
        self._playback.pause()
        dialog = DevicePeriodEditorDialog(self, start=self._displayed_time())
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            self._device_period_service.create(
                self._opened_station.database_path,
                self._opened_station.station_id,
                dialog.value(),
            )
        except ValueError as error:
            QMessageBox.warning(self, "Période invalide", str(error))
            return
        self._reload_device_periods()

    def _end_device_period(self) -> None:
        if self._opened_station is None:
            return
        self._playback.pause()
        open_periods = [period for period in self._device_periods if period.is_open]
        if not open_periods:
            QMessageBox.information(
                self, "Aucune période en cours", "Aucune période n'est en cours."
            )
            return
        if len(open_periods) > 1:
            self._open_device_periods()
            return
        period = open_periods[0]
        end = self._displayed_time()
        if not confirm_exported_change(
            self,
            self._device_period_service,
            self._opened_station.database_path,
            period,
            "terminée",
        ):
            return
        dialog = DevicePeriodEditorDialog(
            self, period=period, end=end or datetime.now().astimezone()
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            self._device_period_service.update(
                self._opened_station.database_path, period.id, dialog.value()
            )
        except ValueError as error:
            QMessageBox.warning(self, "Période invalide", str(error))
            return
        self._reload_device_periods()

    def _open_device_periods(self) -> None:
        if self._opened_station is None:
            return
        self._playback.pause()
        dialog = DevicePeriodListDialog(
            self._opened_station.database_path,
            self._opened_station.station_id,
            self._displayed_time(),
            self,
        )
        dialog.exec()
        if dialog.changed:
            self._reload_device_periods()

    def _open_size_calibrations(
        self,
    ) -> None:
        if self._opened_station is None:
            QMessageBox.information(
                self,
                "Aucune station",
                "Ouvrez d'abord une station.",
            )
            return

        dialog = SizeCalibrationDialog(
            database_path=(self._opened_station.database_path),
            station_id=(self._opened_station.station_id),
            parent=self,
        )

        dialog.exec()
        # Tailles éventuellement recalculées après correction d'une relation.
        if self._passage_dialog is not None and self._passage_dialog.isVisible():
            self._passage_dialog.reload()

    def _import_sysipap(self) -> None:
        """Convertit des fichiers SNB de Sysipap en station lisible par le Reader."""
        if self._task_thread is not None:
            return
        dialog = SysipapImportDialog(self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        request = dialog.request()
        self._playback.pause()

        def task(progress, cancelled) -> SysipapImportResult:
            counts = ()
            if request.ssm_path is not None:
                progress(0, 0, "Lecture des comptages SSM…")
                counts = tuple(read_ssm_files([request.ssm_path])[0])
            options = SysipapImportOptions(
                snb_folder=request.snb_folder,
                station_folder=request.station_folder,
                station_name=request.station_name,
                start=request.start,
                end=request.end,
                counts=counts,
                counts_only=request.counts_only,
                gap_seconds=request.gap_seconds,
                max_part_seconds=request.max_part_seconds,
                workers=default_workers(),
            )
            return SysipapImporter(options).run(progress, cancelled)

        def completed(result: SysipapImportResult) -> None:
            if not request.counts_only and result.last_time is not None:
                # « Depuis le dernier import » repartira de la dernière image convertie.
                self._settings.setValue(
                    last_end_key(request.station_folder),
                    result.last_time.strftime("%Y-%m-%dT%H:%M:%S"),
                )
            lines = [
                (
                    f"{result.sequences} séquence(s) : {result.parts_written} vidéo(s) créée(s), "
                    f"{result.parts_existing + result.parts_updated} déjà présente(s)."
                ),
            ]
            if result.first_time and result.last_time:
                lines.append(
                    f"Du {result.first_time:%d/%m/%Y %H:%M:%S} au {result.last_time:%d/%m/%Y %H:%M:%S}."
                )
            if result.counts_attached or result.counts_missing:
                lines.append(
                    f"Comptages SSM : {result.counts_attached} retrouvé(s) dans les vidéos, "
                    f"{result.counts_missing} non retrouvé(s)."
                )
            if result.open_sequence_skipped:
                lines.append(
                    "La dernière séquence est peut-être encore en cours d'enregistrement : "
                    "elle sera convertie au prochain import."
                )
            if result.damaged_records:
                lines.append(f"{result.damaged_records} image(s) abîmée(s) ignorée(s).")
            if result.report_path is not None:
                lines += ["", f"Détail des comptages : {result.report_path}"]
            if result.warnings:
                lines += [
                    "",
                    f"{len(result.warnings)} avertissement(s), dont :",
                    *result.warnings[:5],
                ]
            QMessageBox.information(self, "Import Sysipap terminé", "\n".join(lines))
            if request.open_station and (
                result.parts_written or result.parts_existing or result.parts_updated
            ):
                self.open_station_folder(request.station_folder)

        self._run_background_task(
            "Import Sysipap",
            task,
            (SysipapImportCancelledError,),
            completed,
        )

    def _export_dataset(self) -> None:
        if self._opened_station is None:
            QMessageBox.information(self, "Aucune station", "Ouvrez d'abord une station.")
            return
        if self._task_thread is not None:
            return

        self._playback.pause()
        database_path = self._opened_station.database_path
        exporter = DatasetExporter()
        dialog = DatasetExportDialog(
            self._opened_station.station.name,
            exporter.preview(database_path),
            self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        options = dialog.options()

        def completed(result: DatasetExportResult) -> None:
            lines = [
                (
                    f"{result.sequence_count} séquence(s), {result.object_count} objet(s), "
                    f"{result.image_count} image(s), {result.video_count} vidéo(s)."
                ),
                "",
                str(result.output_folder),
            ]
            if result.warnings:
                lines += ["", f"{len(result.warnings)} avertissement(s), dont :"]
                lines += result.warnings[:5]
            QMessageBox.information(self, "Export terminé", "\n".join(lines))

        self._run_background_task(
            "Export du jeu de données",
            lambda progress, cancelled: exporter.export(
                database_path, options, progress, cancelled
            ),
            (DatasetExportCancelledError,),
            completed,
        )

    def _aggregate_datasets(self) -> None:
        if self._task_thread is not None:
            return
        self._playback.pause()
        dialog = DatasetAggregationDialog(self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        sources = dialog.sources()
        destination = dialog.destination()

        def completed(result: DatasetAggregationResult) -> None:
            lines = [
                (
                    f"{result.source_count} jeu(x) agrégé(s) : {result.sequence_count} séquence(s), "
                    f"{result.object_count} objet(s)."
                ),
                f"Conflits : {result.conflict_count} (voir conflicts.csv).",
            ]
            if result.missing_media:
                lines.append(f"Médias manquants : {len(result.missing_media)}.")
            lines += ["", str(result.output_folder)]
            QMessageBox.information(self, "Agrégation terminée", "\n".join(lines))

        self._run_background_task(
            "Agrégation des jeux de données",
            lambda progress, cancelled: aggregate_datasets(
                sources, destination, progress, cancelled
            ),
            (DatasetAggregationCancelledError,),
            completed,
        )

    def _run_background_task(self, title, task, cancellation_errors, on_completed) -> None:
        dialog = IndexingProgressDialog(self)
        dialog.setWindowTitle(title)
        dialog.status_label.setText("Préparation…")
        thread = QThread(self)
        worker = BackgroundTaskWorker(task, cancellation_errors)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        # Méthodes de la fenêtre (et non lambdas) : Qt les exécute dans le
        # thread de l'interface, ce qui permet d'ouvrir des boîtes de dialogue.
        worker.progress.connect(dialog.update_progress)
        worker.completed.connect(self._background_task_completed)
        worker.failed.connect(self._background_task_failed)
        worker.cancelled.connect(self._background_task_cancelled)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(self._background_task_finished)
        dialog.cancel_button.clicked.connect(worker.cancel)
        self._task_thread = thread
        self._task_worker = worker
        self._task_dialog = dialog
        self._task_title = title
        self._task_on_completed = on_completed
        dialog.show()
        thread.start()

    @Slot(object)
    def _background_task_completed(self, result: object) -> None:
        if self._task_dialog is not None:
            self._task_dialog.close()
        if self._task_on_completed is not None:
            self._task_on_completed(result)

    @Slot(str)
    def _background_task_failed(self, message: str) -> None:
        if self._task_dialog is not None:
            self._task_dialog.close()
        QMessageBox.critical(self, self._task_title, message)

    @Slot()
    def _background_task_cancelled(self) -> None:
        self.statusBar().showMessage(f"{self._task_title} : annulé")

    @Slot()
    def _background_task_finished(self) -> None:
        if self._task_dialog is not None:
            self._task_dialog.close()
            self._task_dialog.deleteLater()
        if self._task_thread is not None:
            self._task_thread.deleteLater()
        self._task_dialog = None
        self._task_thread = None
        self._task_worker = None
        self._task_on_completed = None

    # ------------------------------------------------------------------
    # Analyse : rejeu de la détection à partir des traces du Counter
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # Zones de l'image : zone utile (rognage) et zones d'exclusion
    # ------------------------------------------------------------------

    def _reload_image_zones(self) -> None:
        self._image_zones = []
        if self._opened_station is not None:
            try:
                self._image_zones = self._image_zone_service.list_for_station(
                    self._opened_station.database_path, self._opened_station.station_id
                )
            except Exception:
                logger.exception("Lecture des zones de l'image impossible")
        self._apply_view_region(announce=True)

    def _apply_view_region(self, announce: bool = False) -> None:
        video_widget = self.reader_widget.video_widget
        part = self._current_indexed_part()
        if part is None or not self._crop_action.isChecked():
            video_widget.set_view_region(None)
            return
        region, _exclusions = zones_at(self._image_zones, part.video_start_time)
        if region is None:
            video_widget.set_view_region(None)
            if announce and any(zone.kind == REGION_OF_INTEREST for zone in self._image_zones):
                self.statusBar().showMessage(
                    f"Aucune zone utile en vigueur le {part.video_start_time:%d/%m/%Y} : "
                    "image entière affichée.",
                    8000,
                )
            return
        video_widget.set_view_region(QRectF(*region.scaled_to(part.frame_width, part.frame_height)))

    @Slot(bool)
    def _crop_toggled(self, checked: bool) -> None:
        self._settings.setValue(SETTINGS_CROP_TO_REGION, "true" if checked else "false")
        self._apply_view_region()

    # ------------------------------------------------------------------
    # Vidéo dans une fenêtre séparée
    # ------------------------------------------------------------------

    def _create_passage_shortcuts(self, parent: QWidget) -> list[QShortcut]:
        """Raccourcis + / 0 / - d'une fenêtre (principale ou vidéo détachée)."""
        shortcuts = []
        for key, direction in (("+", 1), ("0", 0), ("-", -1)):
            shortcut = QShortcut(QKeySequence(key), parent)
            shortcut.activated.connect(
                lambda value=direction: self._request_passage_direction(value)
            )
            shortcuts.append(shortcut)
        return shortcuts

    def _detached_windows(self) -> list[QWidget]:
        window = self._detached_window
        return [window] if window is not None and window.content is not None else []

    @property
    def video_detached(self) -> bool:
        return bool(self._detached_windows())

    def _ensure_detached_window(self) -> DetachedVideoWindow:
        if self._detached_window is None:
            window = DetachedVideoWindow(
                self._handle_reader_key, self._settings, f"Vidéo — {APP_NAME}", parent=self
            )
            window.close_requested.connect(self._reattach_video)
            self._create_passage_shortcuts(window)
            self._detached_window = window
        return self._detached_window

    @Slot(bool)
    def _set_video_detached(self, detached: bool) -> None:
        if detached == self.video_detached:
            return
        splitter = self.reader_splitter
        if detached:
            window = self._ensure_detached_window()
            self._docked_splitter_sizes = splitter.sizes()
            splitter.replaceWidget(splitter.indexOf(self.reader_widget), self._video_placeholder)
            self._video_placeholder.show()
            window.attach(self.reader_widget)
            window.show_restored()
            self.reader_widget.video_widget.setFocus()
        else:
            window = self._detached_window
            assert window is not None
            window.save_geometry()
            window.take_content()
            window.hide()
            splitter.replaceWidget(splitter.indexOf(self._video_placeholder), self.reader_widget)
            self.reader_widget.show()
            self._video_placeholder.hide()
            if self._docked_splitter_sizes:
                splitter.setSizes(self._docked_splitter_sizes)
            self.activateWindow()
        self._settings.setValue(SETTINGS_VIDEO_DETACHED, "true" if detached else "false")
        if self._detach_action.isChecked() != detached:
            self._detach_action.blockSignals(True)
            self._detach_action.setChecked(detached)
            self._detach_action.blockSignals(False)

    @Slot()
    def _reattach_video(self) -> None:
        self._set_video_detached(False)

    @Slot()
    def _show_detached_window(self) -> None:
        if self._detached_window is not None and self.video_detached:
            self._detached_window.show_restored()

    # ------------------------------------------------------------------
    # Réglages d'affichage : luminosité, contraste, gamma (global et zone)
    # ------------------------------------------------------------------

    def _max_scale_key(self) -> str | None:
        if self._opened_station is None:
            return None
        return f"{SETTINGS_MAX_SCALE}{Path(self._opened_station.database_path).stem}"

    def _load_max_scale(self) -> None:
        """Agrandissement maximal propre à la station (vidéos de résolutions différentes)."""
        key = self._max_scale_key()
        try:
            value = float(self._settings.value(key)) if key and self._settings.value(key) else None
        except (TypeError, ValueError):
            value = None
        if value not in self._max_scale_actions:
            value = None
        self._max_scale_actions[value].setChecked(True)
        self.reader_widget.video_widget.set_max_scale(value)

    def _set_max_scale(self, value: float | None) -> None:
        self.reader_widget.video_widget.set_max_scale(value)
        key = self._max_scale_key()
        if key is None:
            return
        if value is None:
            self._settings.remove(key)
        else:
            self._settings.setValue(key, str(value))

    def _image_adjustments_key(self) -> str | None:
        if self._opened_station is None:
            return None
        return f"{SETTINGS_IMAGE_ADJUSTMENTS}{Path(self._opened_station.database_path).stem}"

    def _load_image_adjustments(self) -> None:
        key = self._image_adjustments_key()
        text = self._settings.value(key) if key else None
        self._image_adjustments = ImageAdjustments.from_json(
            text if isinstance(text, str) else None
        )
        self.reader_widget.video_widget.set_image_adjustments(self._image_adjustments)
        if self._image_adjustment_dialog is not None:
            self._image_adjustment_dialog.close()
            self._image_adjustment_dialog.deleteLater()
            self._image_adjustment_dialog = None

    @Slot(object)
    def _image_adjustments_changed(self, adjustments: ImageAdjustments) -> None:
        self._image_adjustments = adjustments
        self.reader_widget.video_widget.set_image_adjustments(adjustments)
        key = self._image_adjustments_key()
        if key:
            self._settings.setValue(key, adjustments.to_json())

    def _open_image_adjustments(self) -> None:
        if self._image_adjustment_dialog is None:
            frame = self._displayed_frame
            dialog = ImageAdjustmentDialog(
                self._image_adjustments,
                frame.image if frame is not None else None,
                self.reader_widget.video_widget.view_region,
                parent=self,
            )
            dialog.adjustments_changed.connect(self._image_adjustments_changed)
            self._image_adjustment_dialog = dialog
        self._image_adjustment_dialog.show()
        self._image_adjustment_dialog.raise_()
        self._image_adjustment_dialog.activateWindow()

    def _sync_image_adjustment_dialog(self, frame: DecodedFrame) -> None:
        dialog = self._image_adjustment_dialog
        if dialog is None or not dialog.isVisible():
            return
        dialog.set_view_region(self.reader_widget.video_widget.view_region)
        dialog.set_image(frame.image)

    def _open_image_zones(self, kind: str) -> None:
        if self._opened_station is None:
            QMessageBox.information(self, "Aucune station", "Ouvrez d'abord une station.")
            return
        self._playback.pause()
        part = self._current_indexed_part()
        frame = self._displayed_frame
        image = frame.image if frame is not None else None
        frame_size = (part.frame_width, part.frame_height) if part is not None else None
        if image is not None and frame_size is None:
            frame_size = (image.width(), image.height())
        moment = (
            part.video_start_time
            if part is not None
            else (frame.absolute_timestamp if frame is not None else None)
        )
        dialog = ImageZonesDialog(
            kind=kind,
            database_path=self._opened_station.database_path,
            station_id=self._opened_station.station_id,
            image=image,
            frame_size=frame_size,
            reference_moment=moment,
            parent=self,
        )
        dialog.zones_changed.connect(self._reload_image_zones)
        dialog.exec()

    def _current_indexed_part(self) -> IndexedVideoPart | None:
        if 0 <= self._current_part_index < len(self._video_parts):
            return self._video_parts[self._current_part_index]
        return None

    @Slot()
    def _run_trace_replay(self) -> None:
        if self._opened_station is None:
            QMessageBox.information(self, "Aucune station", "Ouvrez d'abord une station.")
            return
        if self._task_thread is not None:
            return
        self._playback.pause()
        station = self._opened_station
        day_dates = self._replay_service.indexed_days(station.database_path)
        current_day = self._current_day_folder.name if self._current_day_folder else None
        part = self._current_indexed_part()
        reference_day = current_day or (day_dates[-1] if day_dates else None)
        calibration = None
        if reference_day is not None:
            reference = datetime.fromisoformat(f"{reference_day}T12:00:00").astimezone()
            calibration = SizeCalibrationRepository(station.connection).find_for_timestamp(
                station.station_id, reference
            )
        dialog = TraceReplaySettingsDialog(
            day_dates=day_dates,
            current_day=current_day if self._video_parts else None,
            current_sequence=part.source_event_id if part else None,
            calibration=calibration,
            calibration_date=reference_day,
            fps=part.recording_fps if part else 20.0,
            region_count=sum(zone.kind == REGION_OF_INTEREST for zone in self._image_zones),
            exclusion_count=sum(zone.kind == EXCLUSION for zone in self._image_zones),
            parent=self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        settings = dialog.replay_settings()
        scope = dialog.scope()
        event_ids = None
        if scope == SCOPE_SEQUENCE and part is not None and current_day is not None:
            days, event_ids = [current_day], {part.event_id}
        elif scope == SCOPE_DAY and current_day is not None:
            days = [current_day]
        else:
            days = dialog.selected_days()
        database_path = station.database_path
        source_folder = station.station.source_folder
        service = self._replay_service
        zones = list(self._image_zones)
        use_region = dialog.use_region()
        use_exclusions = dialog.use_exclusions()

        def task(progress, is_cancelled):
            return service.run(
                database_path,
                source_folder,
                days,
                settings,
                progress,
                is_cancelled,
                event_ids,
                zones=zones,
                use_region=use_region,
                use_exclusions=use_exclusions,
            )

        self._run_background_task(
            "Analyse de la détection",
            task,
            (TraceReplayCancelledError,),
            self._trace_replay_completed,
        )

    def _trace_replay_completed(self, run: ReplayRun) -> None:
        self._replay_run = run
        self._replay_summary_action.setEnabled(True)
        self._replay_clear_action.setEnabled(True)
        self.video_part_panel.set_analysis_states(run.outcome_by_event())
        summary = run.summary
        self.statusBar().showMessage(
            f"Analyse : {summary.discarded} séquence(s) écartée(s) sur {summary.analysed} "
            f"analysée(s), {summary.fish_lost} avec poisson connu."
        )
        self._show_replay_results()

    @Slot()
    def _show_replay_results(self) -> None:
        if self._replay_run is None:
            return
        if self._replay_dialog is not None:
            self._replay_dialog.close()
        dialog = TraceReplayResultsDialog(self._replay_run, self)
        dialog.sequence_requested.connect(self._open_replayed_sequence)
        dialog.show_discarded_requested.connect(self._filter_discarded_sequences)
        self._replay_dialog = dialog
        dialog.show()

    @Slot()
    def _clear_trace_replay(self) -> None:
        self._replay_run = None
        if self._replay_dialog is not None:
            self._replay_dialog.close()
            self._replay_dialog = None
        self._replay_summary_action.setEnabled(False)
        self._replay_clear_action.setEnabled(False)
        self.video_part_panel.set_analysis_states({})
        state = self.video_part_panel.filter_state
        if state.analysis != "all":
            self.video_part_panel.set_filter_state(replace(state, analysis="all"))

    @Slot(str, int)
    def _open_replayed_sequence(self, day_date: str, event_id: int) -> None:
        current_day = self._current_day_folder.name if self._current_day_folder else None
        if day_date != current_day:
            QMessageBox.information(
                self,
                "Autre journée",
                f"Cette séquence est du {day_date} : ouvrez cette journée pour l'afficher.",
            )
            return
        row = next(
            (index for index, part in enumerate(self._video_parts) if part.event_id == event_id),
            None,
        )
        if row is None:
            return
        if not self.video_part_panel.is_row_visible(row):
            self.video_part_panel.set_filter_state(type(self.video_part_panel.filter_state)())
        self._open_part(row)

    @Slot()
    def _filter_discarded_sequences(self) -> None:
        state = self.video_part_panel.filter_state
        self.video_part_panel.set_filter_state(replace(state, analysis="discarded"))
        if self._video_parts and not self.video_part_panel.visible_count():
            self.statusBar().showMessage("Aucune séquence écartée dans la journée ouverte.")

    # ------------------------------------------------------------------
    # Opérateur, temps de dépouillement et journée traitée
    # ------------------------------------------------------------------

    def _create_review_status_widgets(self) -> None:
        self._operator_button = QToolButton(self)
        self._operator_button.setAutoRaise(True)
        self._operator_button.setToolTip("Cliquer pour changer d'opérateur")
        self._operator_button.clicked.connect(self._change_operator)
        self.statusBar().addPermanentWidget(self._operator_button)
        self._review_clock_label = QLabel(self)
        self._review_clock_label.setToolTip(
            "Temps de dépouillement de la journée (ce poste, tous opérateurs).\n"
            "Il démarre à la première lecture, compte pendant la lecture et, en pause, "
            f"pendant {self._review_tracker.idle_grace_seconds:.0f} s après la dernière "
            "action (clic, touche).\n"
            "Détail par jour, semaine, mois, année : bouton « Temps de dépouillement »."
        )
        self.statusBar().addPermanentWidget(self._review_clock_label)
        self.reader_widget.day_completed_checkbox.clicked.connect(self._day_completed_clicked)
        self._review_clock_timer = QTimer(self)
        self._review_clock_timer.setInterval(1000)
        self._review_clock_timer.timeout.connect(self._refresh_review_clock)
        self._review_clock_timer.start()
        self._review_save_timer = QTimer(self)
        self._review_save_timer.setInterval(30_000)
        self._review_save_timer.timeout.connect(self._save_review_session)
        self._review_save_timer.start()
        self._update_operator_button()
        self._refresh_review_clock()

    def _update_operator_button(self) -> None:
        operator = self._operator_settings.operator
        self._operator_button.setText(f"Opérateur : {operator or 'non défini'}")

    def _ensure_operator(self, reason: str) -> str | None:
        operator = self._operator_settings.operator
        if operator:
            return operator
        self._playback.pause()
        operator = self._operator_settings.ask(self, reason)
        self._update_operator_button()
        return operator

    @Slot()
    def _change_operator(self) -> None:
        self._playback.pause()
        previous = self._operator_settings.operator
        operator = self._operator_settings.ask(self)
        self._update_operator_button()
        if operator is None or operator == previous:
            return
        # La session en cours est close au nom de l'ancien opérateur.
        if self._review_day_id is not None and self._current_day_folder is not None:
            self._begin_review_session(self._current_day_folder.name)
        self.statusBar().showMessage(f"Opérateur : {operator}")

    def _begin_review_session(self, day_date: str) -> None:
        """Prépare le chrono de la journée ; il démarre à la première lecture."""
        self._end_review_session()
        if self._opened_station is None:
            return
        database_path = self._opened_station.database_path
        day_id = self._review_service.day_id_for_date(
            database_path, self._opened_station.station_id, day_date
        )
        self._review_day_id = day_id
        if day_id is None:
            self._refresh_day_completed_checkbox()
            self._refresh_review_clock()
            return
        self._review_baseline_ms = self._review_service.day_active_ms(database_path, day_id)
        self._review_operator = self._ensure_operator(
            "Le temps de dépouillement est enregistré au nom de l'opérateur."
        )
        if self._review_operator:
            self._review_tracker.start(self._playback.is_playing)
            self._create_review_session_row()
        self._refresh_day_completed_checkbox()
        self._refresh_review_clock()

    def _create_review_session_row(self) -> None:
        """Crée la session en base dès que le chrono a réellement démarré."""
        if (
            self._review_session_id is not None
            or self._review_day_id is None
            or self._opened_station is None
            or not self._review_operator
            or not self._review_tracker.started
        ):
            return
        try:
            self._review_session_id = self._review_service.start_session(
                self._opened_station.database_path, self._review_day_id, self._review_operator
            )
        except Exception:
            logger.exception("Impossible de créer la session de dépouillement")

    @Slot()
    def _save_review_session(self) -> None:
        if self._review_session_id is None or self._opened_station is None:
            return
        elapsed = self._review_tracker.snapshot()
        try:
            self._review_service.save_session(
                self._opened_station.database_path,
                self._review_session_id,
                elapsed.active_ms,
                elapsed.playing_ms,
            )
        except Exception:
            logger.exception("Impossible d'enregistrer le temps de dépouillement")

    def _end_review_session(self) -> None:
        session_id = self._review_session_id
        elapsed = self._review_tracker.stop()
        self._review_session_id = None
        self._review_day_id = None
        self._review_baseline_ms = 0
        self._review_operator = None
        if session_id is not None and self._opened_station is not None:
            try:
                self._review_service.finish_session(
                    self._opened_station.database_path,
                    session_id,
                    elapsed.active_ms,
                    elapsed.playing_ms,
                )
            except Exception:
                logger.exception("Impossible de clore la session de dépouillement")
        self._refresh_day_completed_checkbox()
        self._refresh_review_clock()

    @Slot()
    def _refresh_review_clock(self) -> None:
        label = self._review_clock_label
        if self._review_day_id is None:
            label.setText("⏱ -")
            label.setEnabled(False)
            return
        tracker = self._review_tracker
        if not self._review_operator:
            state = " (opérateur non défini)"
        elif not tracker.started:
            state = " (démarre à la lecture)"
        elif tracker.playing:
            state = ""
        elif tracker.is_counting():
            state = f" (arrêt dans {math.ceil(tracker.grace_remaining())} s)"
        else:
            state = " (pause)"
        current = tracker.snapshot().active_ms if tracker.started else 0
        label.setText(f"⏱ {format_duration(self._review_baseline_ms + current)}{state}")
        label.setEnabled(tracker.is_counting())

    @Slot()
    def _export_to_stacomi(self) -> None:
        if self._opened_station is None:
            QMessageBox.information(self, "Aucune station", "Ouvrez d'abord une station.")
            return
        self._playback.pause()
        operator = self._ensure_operator("L'opérateur est inscrit dans les opérations STACOMI.")
        if operator is None:
            return
        StacomiExportDialog(
            self._opened_station.database_path,
            self._opened_station.station_id,
            self._opened_station.station.name,
            operator,
            self,
        ).exec()

    def _show_review_statistics(self) -> None:
        if self._opened_station is None:
            QMessageBox.information(self, "Aucune station", "Ouvrez d'abord une station.")
            return
        self._playback.pause()
        self._save_review_session()
        rows = self._review_service.list_session_rows(
            self._opened_station.database_path, self._opened_station.station_id
        )
        ReviewStatisticsDialog(self._opened_station.station.name, rows, self).exec()

    def _refresh_day_completed_checkbox(self) -> None:
        checkbox = self.reader_widget.day_completed_checkbox
        review = None
        if self._review_day_id is not None and self._opened_station is not None:
            review = self._review_service.get_day_review(
                self._opened_station.database_path, self._review_day_id
            )
        checkbox.setEnabled(self._review_day_id is not None)
        checkbox.setChecked(review is not None)
        if review is None:
            checkbox.setText("Journée traitée")
            checkbox.setToolTip(
                "Cochez quand toute la journée est dépouillée : "
                "l'opérateur et la date sont enregistrés."
            )
        else:
            done_on = review.completed_at.strftime("%d/%m/%Y %H:%M")
            checkbox.setText(f"Journée traitée ({review.operator})")
            checkbox.setToolTip(f"Déclarée traitée par {review.operator} le {done_on}")

    @Slot(bool)
    def _day_completed_clicked(self, checked: bool) -> None:
        if self._review_day_id is None or self._opened_station is None:
            self._refresh_day_completed_checkbox()
            return
        database_path = self._opened_station.database_path
        operator = None
        if checked:
            operator = self._ensure_operator("Indiquez qui a dépouillé cette journée.")
            if not operator:
                self._refresh_day_completed_checkbox()
                return
            remaining = self._review_service.unfinished_part_count(
                database_path, self._review_day_id
            )
            if remaining:
                self._playback.pause()
                answer = QMessageBox.question(
                    self,
                    "Journée traitée",
                    f"{remaining} partie(s) vidéo ne sont pas encore lues.\n"
                    "Marquer quand même la journée comme traitée ?",
                )
                if answer != QMessageBox.StandardButton.Yes:
                    self._refresh_day_completed_checkbox()
                    return
        self._review_service.set_day_completed(
            database_path, self._review_day_id, checked, operator
        )
        self._refresh_day_completed_checkbox()
        self.statusBar().showMessage(
            f"Journée marquée traitée par {operator}." if checked else "Journée remise à traiter."
        )

    def _open_station_orientation(self) -> None:
        if self._opened_station is None:
            QMessageBox.information(
                self,
                "Aucune station",
                "Ouvrez d'abord une station.",
            )
            return

        StationOrientationDialog(
            database_path=self._opened_station.database_path,
            station_id=self._opened_station.station_id,
            parent=self,
        ).exec()

    def _start_measurement(self) -> None:
        if self._opened_station is None or self._displayed_frame is None:
            QMessageBox.information(
                self,
                "Mesure impossible",
                "Aucune image n'est affichée.",
            )
            return

        self._measurement_was_playing = self._playback.is_playing
        self._playback.pause()

        self._measurement_calibration = self._calibration_for_displayed_frame()
        if not (self.reader_widget.video_widget.start_measurement()):
            return

        self.statusBar().showMessage(
            "Mesure : cliquez le long du "
            "poisson. Entrée ou double-clic "
            "pour terminer, Ctrl+Z pour "
            "retirer un point, Échap pour "
            "annuler."
        )

    @Slot(object, float)
    def _finish_measurement(
        self,
        points: tuple[tuple[float, float], ...],
        length_pixels: float,
    ) -> None:
        if self._opened_station is None or self._displayed_frame is None:
            return

        calibration = self._measurement_calibration
        if calibration is None:
            # Pas de relation taille / pixel (par exemple pendant la calibration
            # elle-même) : longueur en pixels affichée seulement.
            self.quick_observation_panel.set_uncalibrated_measurement(
                points=points, length_pixels=length_pixels
            )
            self.statusBar().showMessage(
                f"Mesure : {len(points)} points, {length_pixels:.1f} px (aucune relation "
                "taille / pixel valide à cette date, taille en mm non calculée)"
            )
            return

        length_mm = self._measured_length_mm(calibration, length_pixels)

        self.quick_observation_panel.set_polyline_measurement(
            points=points,
            length_pixels=length_pixels,
            length_mm=length_mm,
            calibration_id=calibration.id,
        )

        self.statusBar().showMessage(
            f"Mesure prête : {len(points)} points, {length_pixels:.1f} px, {length_mm} mm"
        )

    @Slot()
    def _measurement_cancelled(
        self,
    ) -> None:
        self.quick_observation_panel.restore_measurement_label()
        self.statusBar().showMessage("Mesure annulée.")

    def _calibration_for_displayed_frame(self):
        if self._opened_station is None or self._displayed_frame is None:
            return None
        connection = open_database(self._opened_station.database_path)
        try:
            return SizeCalibrationRepository(connection).find_for_timestamp(
                self._opened_station.station_id,
                self._displayed_frame.absolute_timestamp,
            )
        finally:
            connection.close()

    def _measured_length_mm(self, calibration, length_pixels: float) -> int:
        glass_position = str(self.quick_observation_panel.glass_position_combo.currentData())
        return round(length_pixels * calibration.ratio_for_position(glass_position))

    @Slot(object, float)
    def _measurement_progress(
        self, points: tuple[tuple[float, float], ...], length_pixels: float
    ) -> None:
        calibration = self._measurement_calibration
        self.quick_observation_panel.show_measurement_progress(
            len(points),
            length_pixels,
            None if calibration is None else self._measured_length_mm(calibration, length_pixels),
        )

    @Slot(int)
    def _glass_position_changed(self, _index: int) -> None:
        """Mesure sur image déjà faite : taille recalculée pour la nouvelle position."""
        measurement = self.quick_observation_panel.polyline_measurement
        calibration = self._measurement_calibration
        if measurement is None or calibration is None:
            return
        points, length_pixels, calibration_id = measurement
        if calibration.id != calibration_id:
            return
        self.quick_observation_panel.set_polyline_measurement(
            points=points,
            length_pixels=length_pixels,
            length_mm=self._measured_length_mm(calibration, length_pixels),
            calibration_id=calibration_id,
        )

    def _open_media_export(self) -> None:
        if (
            self._opened_station is None
            or self._current_part_index < 0
            or self._current_part_index >= len(self._video_parts)
        ):
            return

        part = self._video_parts[self._current_part_index]
        frame = self._displayed_frame

        if self._playback.is_playing:
            self._playback.pause()

        taxa = self.quick_observation_taxon_service.list_active(self._opened_station.database_path)

        selected_taxon = self.quick_observation_panel.selected_taxon

        dialog = MediaExportDialog(
            taxa,
            image_available=frame is not None,
            video_available=(part.video_path.is_file()),
            selected_taxon_id=(selected_taxon.id if selected_taxon is not None else None),
            parent=self,
        )

        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        request = dialog.request()

        try:
            result = self._media_export_service.export(
                request,
                image=(frame.image if frame is not None else None),
                source_video_path=(part.video_path),
                station_slug=(self._opened_station.station.slug),
                observed_at=(
                    frame.absolute_timestamp if frame is not None else datetime.now().astimezone()
                ),
                frame_number=(frame.frame_number if frame is not None else 0),
            )

        except (
            OSError,
            ValueError,
        ) as error:
            QMessageBox.critical(
                self,
                "Export impossible",
                str(error),
            )
            return

        exported_paths = [
            str(path)
            for path in (
                result.image_path,
                result.video_path,
            )
            if path is not None
        ]

        QMessageBox.information(
            self,
            "Export terminé",
            ("Fichier(s) exporté(s) :\n\n" + "\n".join(exported_paths)),
        )
        logger.info(
            "Export média terminé : %s",
            exported_paths,
        )

    def _open_log_folder(self) -> None:
        log_folder = get_app_paths().logs
        try:
            open_folder(log_folder)
        except Exception as error:
            logger.exception("Impossible d'ouvrir le dossier des journaux")
            QMessageBox.warning(
                self,
                "Dossier inaccessible",
                f"Impossible d'ouvrir le dossier :\n\n{log_folder}\n\n{error}",
            )

    def _backup_database(self) -> None:
        if self._opened_station is None:
            QMessageBox.information(
                self,
                "Aucune station",
                "Ouvrez d'abord une station.",
            )
            return

        initial_folder = self._settings.value(
            "database_backup/destination_folder",
            str(get_app_paths().backups),
            type=str,
        )

        destination = QFileDialog.getExistingDirectory(
            self,
            "Choisir le dossier de sauvegarde",
            initial_folder,
        )

        if not destination:
            return

        try:
            result = self._database_backup_service.backup(
                self._opened_station.database_path,
                Path(destination),
                self._opened_station.station.slug,
            )

        except (
            OSError,
            RuntimeError,
            ValueError,
        ) as error:
            logger.exception("Échec de la sauvegarde de la base")

            QMessageBox.critical(
                self,
                "Sauvegarde impossible",
                str(error),
            )
            return

        self._settings.setValue(
            "database_backup/destination_folder",
            destination,
        )

        logger.info(
            "Base sauvegardée : %s",
            result.output_path,
        )

        QMessageBox.information(
            self,
            "Sauvegarde terminée",
            (f"Base sauvegardée et vérifiée :\n\n{result.output_path}"),
        )

    def _show_about(self) -> None:
        information = None

        if self._opened_station is not None:
            try:
                information = self._database_information_service.read(
                    self._opened_station.database_path
                )

            except (
                OSError,
                RuntimeError,
            ) as error:
                logger.exception("Lecture des informations de base impossible")

                QMessageBox.warning(
                    self,
                    "Informations incomplètes",
                    str(error),
                )

        dialog = AboutDialog(
            information,
            self,
        )
        dialog.exec()

    def _show_user_guide(self) -> None:
        UserGuideDialog(self).exec()

    def _show_keyboard_shortcuts(
        self,
    ) -> None:
        KeyboardShortcutsDialog(self).exec()

    def set_theme_manager(
        self,
        theme_manager,
    ) -> None:
        self._theme_manager = theme_manager

        current_theme = self._settings.value(
            "appearance/theme",
            "system",
            type=str,
        )
        self._refresh_theme_labels(current_theme)
        self._update_theme_actions(current_theme)

    def _change_theme(
        self,
        theme: str,
    ) -> None:
        if self._theme_manager is None:
            return

        self._theme_manager.apply(theme)
        self._refresh_theme_labels(theme)

        self.reader_widget.refresh_navigation_icons()

        self.reader_widget.set_playing(self._playback.is_playing)

        self._settings.setValue(
            "appearance/theme",
            theme,
        )

        self._update_theme_actions(theme)

    def _update_theme_actions(
        self,
        selected_theme: str,
    ) -> None:
        for theme_id, action in self._theme_actions.items():
            action.setChecked(theme_id == selected_theme)

    def _refresh_theme_labels(self, theme: str) -> None:
        """Étiquettes : couleurs héritées du thème (ancien réglage explicite effacé)."""
        from PySide6.QtGui import QPalette

        del theme
        for label in self.findChildren(QLabel):
            if label.testAttribute(Qt.WidgetAttribute.WA_SetPalette):
                label.setPalette(QPalette())
