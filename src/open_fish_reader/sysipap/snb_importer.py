"""Conversion des enregistrements Sysipap (SNB) en station lisible par le Reader.

Les fichiers SNB sont des tranches d'environ 10 Mo d'un flux continu : une
séquence peut commencer dans un fichier et finir dans le suivant. Le flux est
découpé en séquences dès qu'il s'écoule plus de ``gap_seconds`` sans image
(par défaut 2 s, cohérent avec la « tempo alarme » de 2,5 à 3 s de Sysipap),
puis en parties de ``max_part_seconds`` au plus, comme le Counter.

Chaque partie devient une vidéo MP4 accompagnée de son JSON ``video_part``
(schéma 1, champ supplémentaire ``sysipap`` : fichiers et images d'origine,
comptages SSM rattachés), rangés comme ceux du Counter :
``<station>/AAAA-MM-JJ/videos/``.

Deux façons de choisir ce qui est converti :
- une période (usage quotidien) : toutes les séquences qui la touchent ;
- les comptages SSM : seulement les séquences qui contiennent un poisson
  compté (revoir des passages connus, apprentissage).

Un import peut être relancé : les parties déjà écrites ne sont pas refaites
(leur JSON est seulement complété par de nouveaux comptages). La dernière
séquence d'un fichier encore en cours d'écriture par Sysipap est laissée pour
l'import suivant.
"""

from __future__ import annotations

import bisect
import csv
import json
import logging
import os
import re
from collections import defaultdict
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, Future, ProcessPoolExecutor, wait
from concurrent.futures.process import BrokenProcessPool
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from pathlib import Path

from .snb_decoder import FRAME_SIZE, RECORD_HEADER_SIZE, SnbFrame, parse_header, read_snb
from .ssm_reader import SsmCount, reader_taxon_code

logger = logging.getLogger(__name__)

SOFTWARE_NAME = "Open Fish Reader – import Sysipap"
VIDEO_FOLDER = "videos"
REPORT_FOLDER = "imports_sysipap"
DEFAULT_GAP_SECONDS = 2.0
DEFAULT_MAX_PART_SECONDS = 120.0
PREVIOUS_SEQUENCE_SECONDS = 30.0  # comptage non mesuré : séquence précédente si proche
OPEN_FILE_SECONDS = 600  # dernière image plus récente : séquence peut-être en cours

ProgressCallback = Callable[[int, int, str], None]
CancelCallback = Callable[[], bool]


class SysipapImportCancelledError(Exception):
    pass


class SysipapImportError(Exception):
    pass


@dataclass(frozen=True)
class SysipapImportOptions:
    snb_folder: Path
    station_folder: Path
    station_name: str
    start: datetime | None = None  # heure locale de la station
    end: datetime | None = None
    counts: tuple[SsmCount, ...] = ()
    counts_only: bool = False  # True : seulement les séquences avec comptage
    gap_seconds: float = DEFAULT_GAP_SECONDS
    max_part_seconds: float = DEFAULT_MAX_PART_SECONDS
    workers: int = 0  # 0 : dans le processus courant


@dataclass
class SysipapImportResult:
    station_folder: Path
    sequences: int = 0
    parts_written: int = 0
    parts_existing: int = 0
    parts_updated: int = 0
    counts_attached: int = 0
    counts_missing: int = 0
    damaged_records: int = 0
    open_sequence_skipped: bool = False
    report_path: Path | None = None
    first_time: datetime | None = None
    last_time: datetime | None = None
    warnings: list[str] = field(default_factory=list)


# ----------------------------------------------------------------------
# Fichiers SNB
# ----------------------------------------------------------------------

_NAME_PATTERN = re.compile(r"^(.*?)(\d+)$")


@dataclass(frozen=True)
class SnbFile:
    path: Path
    name: str  # nom sans extension, en majuscules
    prefix: str
    number: int


def list_snb_files(folder: Path) -> list[SnbFile]:
    """Fichiers SNB du dossier, dans l'ordre d'enregistrement (préfixe puis numéro)."""
    files = []
    with os.scandir(folder) as entries:
        for entry in entries:
            if not entry.is_file() or not entry.name.upper().endswith(".SNB"):
                continue
            stem = entry.name[:-4].upper()
            match = _NAME_PATTERN.match(stem)
            prefix, number = (match.group(1), int(match.group(2))) if match else (stem, 0)
            files.append(SnbFile(Path(entry.path), stem, prefix, number))
    return sorted(files, key=lambda f: (f.prefix, f.number, f.name))


def first_timestamp(path: Path) -> datetime | None:
    """Horodatage de la première image, sans lire tout le fichier."""
    try:
        with path.open("rb") as handle:
            header = handle.read(RECORD_HEADER_SIZE)
        return parse_header(header)[0]
    except (OSError, ValueError, IndexError):
        return None


class _FirstTimes:
    """Horodatages de début des fichiers, lus à la demande (recherche dichotomique)."""

    def __init__(self, files: list[SnbFile]) -> None:
        self._files = files
        self._cache: dict[int, datetime] = {}

    def __len__(self) -> int:
        return len(self._files)

    def __getitem__(self, index: int) -> datetime:
        if index not in self._cache:
            moment = first_timestamp(self._files[index].path)
            # Fichier illisible : on garde l'ordre en reprenant le voisin connu.
            self._cache[index] = moment or (self[index - 1] if index > 0 else datetime.min)
        return self._cache[index]

    def index_before(self, moment: datetime) -> int:
        """Dernier fichier commençant au plus tard à ``moment`` (0 si aucun)."""
        return max(0, bisect.bisect_right(self, moment) - 1)


@dataclass(frozen=True, eq=False)  # comparaison par identité : rapide
class FrameRef:
    file: str
    frame: SnbFrame

    @property
    def time(self) -> datetime:
        return self.frame.timestamp


# ----------------------------------------------------------------------
# Découpage
# ----------------------------------------------------------------------


def split_sequences(frames: list[FrameRef], gap_seconds: float) -> list[list[FrameRef]]:
    sequences: list[list[FrameRef]] = []
    current: list[FrameRef] = []
    for item in frames:
        if current and (item.time - current[-1].time).total_seconds() > gap_seconds:
            sequences.append(current)
            current = []
        current.append(item)
    if current:
        sequences.append(current)
    return sequences


def split_parts(sequence: list[FrameRef], max_part_seconds: float) -> list[list[FrameRef]]:
    """Parties successives d'au plus ``max_part_seconds`` (découpage stable)."""
    start = sequence[0].time
    parts: dict[int, list[FrameRef]] = defaultdict(list)
    for item in sequence:
        parts[int((item.time - start).total_seconds() // max_part_seconds)].append(item)
    return [parts[key] for key in sorted(parts)]


# ----------------------------------------------------------------------
# Écriture
# ----------------------------------------------------------------------


def station_offset(moment: datetime) -> timezone:
    """Heure légale française (règle européenne) : Sysipap enregistre l'heure du poste."""

    def last_sunday(month: int) -> datetime:
        day = datetime(moment.year, month, 31)
        return day - timedelta(days=(day.weekday() + 1) % 7)

    summer = last_sunday(3).replace(hour=2) <= moment < last_sunday(10).replace(hour=3)
    return timezone(timedelta(hours=2 if summer else 1))


def _iso(moment: datetime) -> str:
    return moment.replace(tzinfo=station_offset(moment)).isoformat(timespec="milliseconds")


def slugify(name: str) -> str:
    text = "_".join(name.strip().split())
    return "".join(c for c in text if c.isalnum() or c in "_-") or "Sysipap"


@dataclass(frozen=True)
class PartJob:
    video_path: Path
    json_path: Path
    frames: tuple[tuple[bytes, int], ...]  # (flux codé, qualité)
    fps: float
    metadata: dict


def encode_part(job: PartJob) -> str:
    """Décode les images et écrit la vidéo puis son JSON (exécuté dans un processus fils)."""
    import av  # import local : processus fils

    from .snb_decoder import decode_frame, quantization_table

    job.video_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = job.video_path.with_name(job.video_path.stem + ".tmp.mp4")
    container = av.open(str(temporary), "w", format="mp4")
    try:
        stream = container.add_stream("libx264", rate=Fraction(job.fps).limit_denominator(1000))
        stream.width = FRAME_SIZE
        stream.height = FRAME_SIZE
        stream.pix_fmt = "yuv420p"
        stream.options = {"crf": "18", "preset": "veryfast"}
        for scan, quality in job.frames:
            pixels = decode_frame(scan, None if quality in (0, 50) else quantization_table(quality))
            frame = av.VideoFrame.from_ndarray(pixels, format="gray").reformat(format="yuv420p")
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)
    finally:
        container.close()
    os.replace(temporary, job.video_path)
    _write_json(job.json_path, job.metadata)
    return job.video_path.name


def _write_json(path: Path, data: dict) -> None:
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, path)


# ----------------------------------------------------------------------
# Import
# ----------------------------------------------------------------------


class SysipapImporter:
    def __init__(self, options: SysipapImportOptions) -> None:
        if options.gap_seconds <= 0 or options.max_part_seconds <= 0:
            raise SysipapImportError("Les durées de découpage doivent être positives.")
        self.options = options
        self.slug = slugify(options.station_name)
        self.result = SysipapImportResult(options.station_folder)
        self._file_cache: dict[str, list[FrameRef]] = {}
        self._counts_by_file: dict[str, list[SsmCount]] = defaultdict(list)
        for count in options.counts:
            self._counts_by_file[count.snb_name].append(count)
        self._count_status: dict[SsmCount, tuple[str, str, int | None]] = {}
        self._reported_counts: list[SsmCount] = []
        self._written: set[Path] = set()
        self._events: set[str] = set()
        self._executor: ProcessPoolExecutor | None = None
        self._pending: list[Future] = []
        self._progress: ProgressCallback = lambda *_: None
        self._cancelled: CancelCallback = lambda: False

    # -- point d'entrée -------------------------------------------------

    def run(
        self,
        progress: ProgressCallback | None = None,
        cancelled: CancelCallback | None = None,
    ) -> SysipapImportResult:
        self._progress = progress or self._progress
        self._cancelled = cancelled or self._cancelled
        options = self.options
        if not options.snb_folder.is_dir():
            raise SysipapImportError(f"Dossier SNB introuvable : {options.snb_folder}")
        self._progress(0, 0, "Recherche des fichiers SNB…")
        files = list_snb_files(options.snb_folder)
        if not files:
            raise SysipapImportError("Aucun fichier .SNB dans ce dossier.")
        self._files = files
        self._by_name = {f.name: i for i, f in enumerate(files)}
        options.station_folder.mkdir(parents=True, exist_ok=True)
        if options.workers > 0:
            self._executor = ProcessPoolExecutor(max_workers=options.workers)
        try:
            if options.counts_only:
                self._import_counts()
            else:
                self._import_period()
            self._progress(0, 0, "Finalisation des vidéos…")
            self._drain(0)
        except BaseException:
            self._shutdown(cancel=True)
            raise
        self._shutdown(cancel=False)
        self._write_report()
        return self.result

    # -- lecture ----------------------------------------------------------

    def _load(self, index: int) -> list[FrameRef]:
        snb = self._files[index]
        if snb.name not in self._file_cache:
            try:
                frames, damaged = read_snb(snb.path.read_bytes())
            except OSError as error:
                self.result.warnings.append(f"{snb.path.name} illisible : {error}")
                frames, damaged = [], 0
            self.result.damaged_records += damaged
            self._file_cache[snb.name] = [FrameRef(snb.name, frame) for frame in frames]
            while len(self._file_cache) > 4:  # quelques fichiers voisins suffisent
                self._file_cache.pop(next(iter(self._file_cache)))
        return self._file_cache[snb.name]

    def _check_cancel(self) -> None:
        if self._cancelled():
            raise SysipapImportCancelledError

    def _still_recording(self, last_frame: FrameRef) -> bool:
        """Dernière image récente : Sysipap écrit peut-être encore la séquence."""
        age = (datetime.now() - last_frame.time).total_seconds()
        return age < OPEN_FILE_SECONDS

    # -- période ----------------------------------------------------------

    def _import_period(self) -> None:
        options = self.options
        firsts = _FirstTimes(self._files)
        first = firsts.index_before(options.start) if options.start else 0
        first = max(0, first - 1)  # une séquence peut avoir commencé dans le fichier précédent
        last = len(self._files) - 1
        if options.end is not None:
            last = firsts.index_before(options.end)
        total = last - first + 1
        current: list[FrameRef] = []
        index = first
        while index < len(self._files):
            self._check_cancel()
            if index > last and not current:
                break
            self._progress(
                min(index - first, total), total, f"Lecture de {self._files[index].name}…"
            )
            for item in self._load(index):
                if current and (item.time - current[-1].time).total_seconds() > options.gap_seconds:
                    self._period_sequence(current)
                    current = []
                    if index > last:
                        break
                current.append(item)
            else:
                index += 1
                continue
            break
        if current:
            if index >= len(self._files) and self._still_recording(current[-1]):
                self.result.open_sequence_skipped = True
            else:
                self._period_sequence(current)

    def _period_sequence(self, sequence: list[FrameRef]) -> None:
        options = self.options
        if options.start and sequence[-1].time < options.start:
            return
        if options.end and sequence[0].time > options.end:
            return
        for number, part in enumerate(split_parts(sequence, options.max_part_seconds), 1):
            self._export(sequence, number, part, [])

    # -- comptages --------------------------------------------------------

    def _import_counts(self) -> None:
        options = self.options
        counts = [
            c
            for c in options.counts
            if (options.start is None or c.moment >= options.start)
            and (options.end is None or c.moment <= options.end)
        ]
        self._reported_counts = counts
        groups: dict[str, list[SsmCount]] = defaultdict(list)
        for count in counts:
            groups[count.snb_name].append(count)
        names = sorted(groups, key=lambda n: self._by_name.get(n, -1))
        for done, name in enumerate(names):
            self._check_cancel()
            self._progress(done, len(names), f"Lecture de {name}…")
            index = self._by_name.get(name)
            if index is None:
                for count in groups[name]:
                    self._count_status[count] = ("SNB absent", "", None)
                continue
            frames = self._around(index)
            positions = {(item.file, item.frame.index): k for k, item in enumerate(frames)}
            sequences = split_sequences(frames, options.gap_seconds)
            starts = [frames.index(sequence[0]) for sequence in sequences]
            for count in groups[name]:
                position = positions.get((name, count.frame_index))
                if position is None:
                    self._count_status[count] = ("image hors du fichier", "", None)
                    continue
                s = bisect.bisect_right(starts, position) - 1
                sequence = sequences[s]
                parts = split_parts(sequence, options.max_part_seconds)
                target = frames[position]
                p = next(k for k, part in enumerate(parts) if target in part)
                self._export(sequence, p + 1, parts[p], [count])
                if count.measured:
                    continue
                # Saisie en lecture accélérée : le poisson a pu passer juste avant.
                if p > 0:
                    self._export(sequence, p, parts[p - 1], [count])
                elif s > 0:
                    previous = sequences[s - 1]
                    if (
                        sequence[0].time - previous[-1].time
                    ).total_seconds() <= PREVIOUS_SEQUENCE_SECONDS:
                        previous_parts = split_parts(previous, options.max_part_seconds)
                        self._export(
                            previous,
                            len(previous_parts),
                            previous_parts[-1],
                            [count],
                        )
        self._progress(len(names), len(names), "Comptages traités")

    def _around(self, index: int) -> list[FrameRef]:
        """Images du fichier, complétées par les voisins quand une séquence déborde."""
        gap = self.options.gap_seconds
        frames = list(self._load(index))
        if not frames:
            return frames
        previous_index = index - 1
        while previous_index >= 0:
            previous = self._load(previous_index)
            if not previous or (frames[0].time - previous[-1].time).total_seconds() > gap:
                break
            frames = previous + frames
            if len(split_sequences(previous, gap)) > 1:
                break
            previous_index -= 1
        next_index = index + 1
        while next_index < len(self._files):
            following = self._load(next_index)
            if not following or (following[0].time - frames[-1].time).total_seconds() > gap:
                break
            frames = frames + following
            if len(split_sequences(following, gap)) > 1:
                break
            next_index += 1
        return frames

    # -- export -----------------------------------------------------------

    def _export(
        self,
        sequence: list[FrameRef],
        number: int,
        part: list[FrameRef],
        counts: list[SsmCount],
    ) -> None:
        start = sequence[0].time
        day_folder = self.options.station_folder / f"{start:%Y-%m-%d}" / VIDEO_FOLDER
        stem = f"{self.slug}_{start:%Y%m%d_%H%M%S}_part{number:03d}"
        video_path = day_folder / f"{stem}.mp4"
        json_path = day_folder / f"{stem}.json"
        # Comptages dont l'image est dans cette partie, plus ceux qui y renvoient
        # (séquence précédente d'un comptage non mesuré).
        in_part = {(item.file, item.frame.index): k for k, item in enumerate(part)}
        attached: dict[SsmCount, int | None] = {}
        for file in {item.file for item in part}:
            for count in self._counts_by_file.get(file, ()):
                k = in_part.get((file, count.frame_index))
                if k is not None:
                    attached[count] = k
        for count in counts:
            attached.setdefault(count, None)
        for count, k in attached.items():
            previous = self._count_status.get(count)
            if k is not None:
                self._count_status[count] = ("image dans la vidéo", video_path.name, k)
                if count not in self._reported_counts and not self.options.counts_only:
                    self._reported_counts.append(count)
            elif previous is None:
                self._count_status[count] = ("séquence précédente", video_path.name, None)
        self._update_times(part)
        self._events.add(f"{start:%Y%m%d_%H%M%S}")
        self.result.sequences = len(self._events)

        counts_data = [
            {**count.as_dict(), "image_dans_video": None if k is None else k + 1}
            for count, k in sorted(attached.items(), key=lambda a: a[0].number)
        ]
        if json_path in self._written:
            return
        if json_path.exists() and video_path.exists():
            self._written.add(json_path)
            self._merge_counts(json_path, counts_data)
            return
        self._written.add(json_path)
        first_offset = sequence.index(part[0])
        duration = (part[-1].time - part[0].time).total_seconds()
        fps = round((len(part) - 1) / duration, 3) if duration > 0 and len(part) > 1 else 10.0
        metadata = {
            "schema_version": 1,
            "record_type": "video_part",
            "event_id": f"{self.slug}_{start:%Y%m%d_%H%M%S}_{start.microsecond // 1000:03d}",
            "station_name": self.options.station_name,
            "video_file": video_path.name,
            "part_number": number,
            "event_start_time": _iso(start),
            "event_detection_time": _iso(start),
            "video_start_time": _iso(part[0].time),
            "video_end_time": _iso(part[-1].time),
            "frame_count": len(part),
            "recording_fps": fps,
            "frame_width": FRAME_SIZE,
            "frame_height": FRAME_SIZE,
            "software": {"name": SOFTWARE_NAME, "version": _app_version()},
            "first_event_frame_index": first_offset,
            "trigger_frame_index": None,
            "motion_trace_file": None,
            "sysipap": {
                "first_frame": f"{part[0].file}#{part[0].frame.index + 1}",
                "last_frame": f"{part[-1].file}#{part[-1].frame.index + 1}",
                "region": list(part[0].frame.region),
                "counts": counts_data,
            },
        }
        job = PartJob(
            video_path,
            json_path,
            tuple((item.frame.scan, item.frame.quality) for item in part),
            fps,
            metadata,
        )
        self._submit(job)

    def _merge_counts(self, json_path: Path, counts_data: list[dict]) -> None:
        if not counts_data:
            self.result.parts_existing += 1
            return
        try:
            data = json.loads(json_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            self.result.parts_existing += 1
            return
        sysipap = data.setdefault("sysipap", {})
        known = {(c.get("fichier"), c.get("numero")) for c in sysipap.get("counts", [])}
        new = [c for c in counts_data if (c["fichier"], c["numero"]) not in known]
        if not new:
            self.result.parts_existing += 1
            return
        sysipap["counts"] = sysipap.get("counts", []) + new
        _write_json(json_path, data)
        self.result.parts_updated += 1

    def _update_times(self, part: list[FrameRef]) -> None:
        result = self.result
        if result.first_time is None or part[0].time < result.first_time:
            result.first_time = part[0].time
        if result.last_time is None or part[-1].time > result.last_time:
            result.last_time = part[-1].time

    # -- exécution des encodages -------------------------------------------

    def _submit(self, job: PartJob) -> None:
        if self._executor is None:
            self._run_job(job)
            return
        self._drain(self.options.workers * 2)
        try:
            self._pending.append(self._executor.submit(encode_part, job))
        except (BrokenProcessPool, RuntimeError) as error:
            logger.warning("Encodage en parallèle impossible, suite en série : %s", error)
            self._executor = None
            self._run_job(job)

    def _run_job(self, job: PartJob) -> None:
        self._check_cancel()
        try:
            encode_part(job)
            self.result.parts_written += 1
        except Exception as error:
            logger.exception("Écriture impossible : %s", job.video_path)
            self.result.warnings.append(f"{job.video_path.name} : {error}")

    def _drain(self, keep: int) -> None:
        while len(self._pending) > keep:
            self._check_cancel()
            done, pending = wait(self._pending, timeout=0.5, return_when=FIRST_COMPLETED)
            self._pending = list(pending)
            for future in done:
                try:
                    future.result()
                    self.result.parts_written += 1
                except Exception as error:
                    logger.exception("Écriture impossible")
                    self.result.warnings.append(str(error))

    def _shutdown(self, cancel: bool) -> None:
        if self._executor is not None:
            self._executor.shutdown(wait=True, cancel_futures=cancel)
            self._executor = None
        self._pending = []

    # -- compte rendu -------------------------------------------------------

    def _write_report(self) -> None:
        counts = self._reported_counts
        statuses = [self._count_status.get(c, ("non trouvé", "", None))[0] for c in counts]
        self.result.counts_attached = statuses.count("image dans la vidéo")
        self.result.counts_missing = len(statuses) - self.result.counts_attached
        if not counts:
            return
        folder = self.options.station_folder / REPORT_FOLDER
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"comptages_{datetime.now():%Y%m%d_%H%M%S}.csv"
        with path.open("w", newline="", encoding="utf-8-sig") as handle:
            writer = csv.writer(handle, delimiter=";")
            writer.writerow(
                [
                    "fichier_snb",
                    "numero",
                    "espece",
                    "code_reader",
                    "sens",
                    "heure_saisie",
                    "image_snb",
                    "distance",
                    "longueur",
                    "remarque",
                    "statut",
                    "video",
                    "image_dans_video",
                ]
            )
            for count in sorted(counts, key=lambda c: (c.moment, c.snb_name, c.number)):
                status, video, k = self._count_status.get(count, ("non trouvé", "", None))
                writer.writerow(
                    [
                        count.snb_name,
                        count.number,
                        count.species,
                        reader_taxon_code(count.species, count.direction),
                        count.direction_label,
                        count.moment.strftime("%d/%m/%Y %H:%M:%S"),
                        count.image,
                        count.distance,
                        count.length,
                        count.remark,
                        status,
                        video,
                        "" if k is None else k + 1,
                    ]
                )
        self.result.report_path = path


def _app_version() -> str:
    try:
        from ..version import APP_VERSION

        return APP_VERSION
    except ImportError:  # pragma: no cover
        return ""


def default_workers() -> int:
    """Processus d'encodage : tous les cœurs sauf un, au plus 6."""
    return max(1, min(6, (os.cpu_count() or 2) - 1))
