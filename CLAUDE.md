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
