# Open Fish Reader

Contexte commun avec Open Fish Counter (contrat de données, conventions,
packaging, règles de travail) :

@../open-fish-commun.md

## Architecture

Paquet `src/open_fish_reader/` (PySide6 + PyAV + SQLite), lancé par
`python -m open_fish_reader` :

- `indexing/` : lecture des JSON `video_part` du Counter (`json_validator.py`
  vérifie `record_type` avant `schema_version` : les autres types de fichier,
  quel que soit leur schéma, sont ignorés).
- `database/` : une base SQLite par station dans les données de l'application
  (nom de fichier dérivé du chemin du dossier source : les identifiants SQLite
  diffèrent d'un poste à l'autre). Migrations séquentielles dans
  `migrations.py` + `migration_vN.py` ; `DATABASE_SCHEMA_VERSION` dans
  `core/constants.py`. Dépôts dans `database/repositories/`.
- `domain/` : objets métier ; `services/` : règles métier, une connexion par
  appel (`open_database` … `finally: close()`).
- `ui/` : fenêtre principale, `controllers/annotation_controller.py` (menu du
  clic droit), `dialogs/`, `widgets/`, `workers/` (QThread).
- Annotation pour l'apprentissage (tables v9) : un rectangle par objet,
  poisson ou non-poisson, sens visuel et migratoire (orientation de la
  station dans Configuration). Conception : `docs/architecture/Open_Fish_Reader_Annotation.txt`.
- `datasets/` : export d'un jeu de données (CSV + images + vidéos) et
  agrégation des exports de plusieurs postes, clés stables
  (`station_name`, `source_event_id`) et `uuid` d'objet ; sans Qt sauf
  l'écriture des PNG. CLI : `python -m open_fish_reader.datasets.dataset_aggregator DEST SRC...`
- `video/motion_trace.py` : lecture des traces `.motion.json` du Counter ;
  zones affichées et proposées au clic droit par le contrôleur d'annotation
  (`annotation_boxes.geometry_origin`, base v11).
- `analysis/trace_replay.py` (sans Qt) + `services/trace_replay_service.py` :
  rejeu de la détection à partir des traces (filtres de zones, persistance,
  bilan des poissons perdus) ; menu « Analyse », filtre « Analyse » de la
  liste. Résultats gardés en mémoire (dernière analyse), pas en base.
- Zones de l'image (table v12 `station_image_zones`, `domain/image_zone.py`) :
  zone utile (rognage, une seule par période) et zones d'exclusion, par station
  avec période `valid_from` / `valid_to` (fin exclusive, NULL = sans fin), en
  pixels d'une image de référence ramenés aux dimensions de chaque vidéo
  (`scaled_to`). Menu Configuration (`ui/dialogs/image_zone_dialogs.py`) ;
  la zone utile recadre l'affichage (`VideoWidget.set_view_region`, QSettings
  `display/crop_to_region`) et les deux filtrent le rejeu (centre des objets).
- Réglages d'affichage (`video/image_adjustment.py`, numpy) : luminosité,
  contraste, gamma globaux + une zone réglée séparément avec fondu ;
  `VideoWidget.set_image_adjustments` garde l'image d'origine pour les
  mesures et exports. Préférence QSettings par station
  (`display/image_adjustments/<nom du fichier de base>`), pas en base.
  Agrandissement maximal de la vidéo par station (`VideoWidget.set_max_scale`,
  QSettings `display/max_scale/<nom du fichier de base>`) pour les vidéos de
  faible résolution ; lissage seulement quand l'image est agrandie.
- Vidéo détachée (`ui/widgets/detached_video_window.py`) : le `ReaderWidget`
  passe dans une fenêtre fille (`Qt.Window`) et un `VideoPlaceholder` prend
  sa place dans le splitter. Les raccourcis doivent couvrir les deux
  fenêtres : `PlaybackKeyboardFilter(extra_windows_callback=…)`, les
  `QShortcut` + / 0 / - créés aussi sur la fenêtre détachée, et
  `MainWindow._handle_reader_key` pour les flèches et la vitesse.
- Import Sysipap (`sysipap/`, sans Qt) : `snb_decoder.py` (fichiers SNB :
  en-têtes chaînés + JPEG de base sans en-têtes, 256 × 256, tables standard,
  DC remis à zéro à chaque rangée de blocs ; décodage par le module Rust
  `ofr_snb_fast` (`rust/snb_fast`, PyO3 + maturin, ~0,5 ms par image) s'il est
  installé, sinon version Python de référence par tables numpy, ~10 ms),
  `ssm_reader.py` (comptages, image numérotée à partir de 1), `snb_importer.py`
  (découpage par délai sans image, parties, MP4 + JSON `video_part` avec champ
  `sysipap`, reprise, encodage en processus parallèles). Les points d'entrée
  appellent `multiprocessing.freeze_support()` derrière `if __name__ == "__main__"`
  (sinon les processus fils relancent l'interface). Bouton « Import Sysipap… ».
- Export STACOMI (`stacomi/`, sans Qt : `plan.py` passages → opérations d'1 s
  et lots, `database.py` psycopg 3 en autocommit, une transaction par export ;
  `services/stacomi_export_service.py`, `ui/dialogs/stacomi_export_dialog.py`).
  Taxon et stade envoyés tels que dans la liste des taxons (sans code Sandre ou
  stade : non exporté, avertissement). `stacomi/size_check.py` compare la
  relation taille / pixel aux coefficients P/I/L de `ts_taillevideo_tav` et sa
  précision (`size_calibrations.precision_mm`, v15, 1 mm par défaut, écrite dans
  `car_precision`) à la ligne PRE ; choix
  « reader » (mise à jour STACOMI) ou « stacomi » (tailles exportées
  recalculées). Correction d'une relation : `SizeCalibrationRepository.update_values`
  recalcule `length_mm` des passages mesurés et signale les exports.
- Une migration appliquée à une base réelle (y compris en lançant la version de
  développement) est publiée : ne plus la modifier, en ajouter une nouvelle.
  Table v14 `stacomi_exports` (lien par `passage_uuid`, valeurs exportées en
  JSON, `change_kind` modified/deleted posé par les services de modification et
  de suppression de passages). Tests réels : `OFR_TEST_STACOMI=localhost:5432/bd_contmig_test/seinormigr`
  (copie de la vraie base, transaction annulée) ; ne jamais écrire dans `bd_contmig_nat`.
  La v15 publiée a une colonne `precision_mm` nullable : la v16 met les NULL à 1
  et `_from_row` tolère NULL.
- Périodes de fonctionnement des dispositifs (tables v16 `device_periods`,
  `device_period_exports`) : arrêts / maintenance (`per_tar_code` 2 à 5) saisis à
  l'heure de l'image (bouton « Arrêt / maintenance » du lecteur, bandeau
  `ReaderWidget.set_period_banner`, `services/device_period_service.py`).
  Export STACOMI des périodes terminées vers `t_periodefonctdispositif_per` (DF
  et/ou DC) : `stacomi/periods.py` `plan_stop` découpe la période normale qui
  recouvre l'arrêt (le trigger `fct_per_date` interdit les chevauchements).
  Arrêts d'un dispositif planifiés à la suite (`apply_changes`) ; `fill_until`
  raccroche un arrêt tombé dans un trou (choix « Raccrocher » / « Arrêt seul »
  à l'export, `PeriodExport.filled`).
- Suivi du dépouillement (tables v10) : opérateur (QSettings
  `review/operator`), sessions de temps actif (`services/review_time_tracker.py`,
  horloge injectable), journées traitées.

## Commandes (Windows, depuis la racine)

- Python : `.venv/Scripts/python` (pas de `python` dans le PATH de Git Bash).
- Tests : `QT_QPA_PLATFORM=offscreen .venv/Scripts/python -m pytest -q`
  (fixture `annotation_database` dans `tests/conftest.py`).
- Lint : `.venv/Scripts/python -m ruff format --check .` et `... -m ruff check .`
- Build Windows : `build_installer.ps1` dans un PowerShell où le venv est en
  tête du PATH (il appelle `python`, `ruff`, `pytest`) →
  `installer_output/OpenFishReader-<version>-Setup.exe`.
- Build Debian (sur le poste Debian) : `./build_deb.sh`.
- Module Rust (les deux scripts de build le construisent si `cargo` est
  présent, sinon avertissement et décodeur Python) ; à la main :
  `.venv/Scripts/python -m maturin build --release -m rust/snb_fast/Cargo.toml -o build/wheels`
  puis `pip install --force-reinstall --no-deps` de la roue ; `cargo` est dans
  `~/.cargo/bin` (pas dans le PATH de Git Bash).

## Précautions propres au Reader

- Toute évolution de la base passe par une nouvelle migration `vN` (jamais
  de modification d'une migration publiée) ; prévenir l'utilisateur de
  sauvegarder sa base avant d'installer une version qui migre.
- Fins de ligne : `.py`, `.toml`, `.md` en LF, `.ps1` et `.iss` en CRLF
  (`.gitattributes`) ; dans les scripts Python d'édition, écrire en octets
  pour ne pas convertir.
- Les tests et essais Qt utilisent un `organizationName` dédié (ex.
  `OFR-smoke-test`) pour ne pas lire ni écrire les préférences réelles.
- Les signaux d'un worker connectés à une lambda s'exécutent dans le thread
  du worker : connecter les slots d'interface à des méthodes du QObject
  principal.
