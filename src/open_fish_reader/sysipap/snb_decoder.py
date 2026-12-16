"""Décodage des images des fichiers SNB de Sysipap (sans Qt).

Format (notice WPOIS32, « Structure des séquences d'images datées ») : une suite
d'enregistrements chaînés ; chacun commence par deux entiers 32 bits (taille de
l'enregistrement précédent, taille de celui-ci), puis un en-tête d'image de
23 octets, puis le flux codé de l'image.

L'image est en niveaux de gris, 256 × 256, codée comme un JPEG de base sans
en-têtes : tables de Huffman standard (annexe K), table de quantification
standard (qualité 50), pas d'octets de bourrage 0xFF00, et prédiction du DC
remise à zéro au début de chaque rangée de 32 blocs.

Le module compilé ``ofr_snb_fast`` (Rust, ``rust/snb_fast``) décode les images
bien plus vite ; quand il est absent, la version Python ci-dessous sert de
secours et de référence. Le décodage de Huffman est séquentiel ; pour qu'il
reste rapide en Python pur, numpy calcule d'avance, pour chaque position de bit, le symbole qui y
commencerait (code, bits supplémentaires, valeur). La boucle Python ne fait
plus que suivre la chaîne des positions.
"""

from __future__ import annotations

import struct
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np

try:
    import ofr_snb_fast as _fast
except ImportError:  # module compilé absent : décodage en Python
    _fast = None

FRAME_SIZE = 256
BLOCKS_PER_ROW = FRAME_SIZE // 8
BLOCK_COUNT = BLOCKS_PER_ROW * BLOCKS_PER_ROW
RECORD_HEADER_SIZE = 31  # chaînage (8 octets) + en-tête d'image (23 octets)

ZIGZAG = (
    0, 1, 8, 16, 9, 2, 3, 10, 17, 24, 32, 25, 18, 11, 4, 5,
    12, 19, 26, 33, 40, 48, 41, 34, 27, 20, 13, 6, 7, 14, 21, 28,
    35, 42, 49, 56, 57, 50, 43, 36, 29, 22, 15, 23, 30, 37, 44, 51,
    58, 59, 52, 45, 38, 31, 39, 46, 53, 60, 61, 54, 47, 55, 62, 63,
)  # fmt: skip
STANDARD_LUMINANCE_QUANTIZATION = (
    16, 11, 10, 16, 24, 40, 51, 61, 12, 12, 14, 19, 26, 58, 60, 55,
    14, 13, 16, 24, 40, 57, 69, 56, 14, 17, 22, 29, 51, 87, 80, 62,
    18, 22, 37, 56, 68, 109, 103, 77, 24, 35, 55, 64, 81, 104, 113, 92,
    49, 64, 78, 87, 103, 121, 120, 101, 72, 92, 95, 98, 112, 100, 103, 99,
)  # fmt: skip
DC_BITS = (0, 1, 5, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 0, 0, 0)
DC_VALUES = tuple(range(12))
AC_BITS = (0, 2, 1, 3, 3, 2, 4, 3, 5, 5, 4, 4, 0, 0, 1, 0x7D)
AC_VALUES = tuple(
    bytes.fromhex(
        "01020300041105122131410613516107227114328191a1082342b1c11552d1f0"
        "2433627282090a161718191a25262728292a3435363738393a43444546474849"
        "4a535455565758595a636465666768696a737475767778797a83848586878889"
        "8a92939495969798999aa2a3a4a5a6a7a8a9aab2b3b4b5b6b7b8b9bac2c3c4c5"
        "c6c7c8c9cad2d3d4d5d6d7d8d9dae1e2e3e4e5e6e7e8e9eaf1f2f3f4f5f6f7f8"
        "f9fa"
    )
)

END_OF_BLOCK = 0x00
ZERO_RUN = 0xF0


def _lookup(bits: tuple[int, ...], values: tuple[int, ...], is_dc: bool) -> tuple[np.ndarray, ...]:
    """Tables indexées par les 16 prochains bits du flux.

    Renvoie, pour chaque préfixe : ``packed`` = symbole << 5 | nombre total de
    bits (code + bits supplémentaires), le décalage et le masque qui isolent les
    bits supplémentaires dans une fenêtre de 32 bits, et le début de la table
    des valeurs signées pour la taille correspondante.
    """
    packed = np.zeros(1 << 16, dtype=np.int32)  # 0 : code invalide (total nul)
    shift = np.zeros(1 << 16, dtype=np.uint32)
    mask = np.zeros(1 << 16, dtype=np.uint32)
    value_base = np.zeros(1 << 16, dtype=np.int32)
    code = 0
    position = 0
    for length in range(1, 17):
        for _ in range(bits[length - 1]):
            symbol = values[position]
            size = symbol if is_dc else symbol & 15
            start = code << (16 - length)
            stop = (code + 1) << (16 - length)
            packed[start:stop] = (symbol << 5) | (length + size)
            shift[start:stop] = 32 - length - size
            mask[start:stop] = (1 << size) - 1
            value_base[start:stop] = size << 11
            position += 1
            code += 1
        code <<= 1
    return packed, shift, mask, value_base


def _signed_values() -> np.ndarray:
    """Valeur signée de chaque code supplémentaire, indexée par taille << 11 | bits."""
    table = np.zeros(16 << 11, dtype=np.int32)
    for size in range(1, 12):
        extra = np.arange(1 << size)
        table[(size << 11) : (size << 11) + (1 << size)] = np.where(
            extra < (1 << (size - 1)), extra - (1 << size) + 1, extra
        )
    return table


_DC_TABLES = _lookup(DC_BITS, DC_VALUES, is_dc=True)
_AC_TABLES = _lookup(AC_BITS, AC_VALUES, is_dc=False)
_SIGNED_VALUES = _signed_values()
_ZIGZAG_LIST = list(ZIGZAG)

# IDCT 8 × 8 orthonormée : pixel = C.T @ coefficients @ C.
_IDCT = np.array(
    [
        [np.sqrt((1 if u == 0 else 2) / 8) * np.cos((2 * x + 1) * u * np.pi / 16) for x in range(8)]
        for u in range(8)
    ]
)


def quantization_table(quality: int = 50) -> np.ndarray:
    """Table de quantification (ordre naturel) pour un facteur de qualité IJG."""
    quality = min(100, max(1, quality))
    scale = 5000 / quality if quality < 50 else 200 - 2 * quality
    table = (np.array(STANDARD_LUMINANCE_QUANTIZATION) * scale + 50) // 100
    return np.clip(table, 1, 255).astype(np.float64)


_DEFAULT_QUANTIZATION = quantization_table(50)


def _symbol_tables(scan: bytes) -> tuple[list[int], list[int], list[int], list[int]]:
    """Pour chaque position de bit : symboles DC et AC qui y commenceraient."""
    byte_count = len(scan)
    padded = np.frombuffer(scan + bytes(4), dtype=np.uint8).astype(np.uint64)
    # Fenêtre de 40 bits à partir de chaque octet.
    windows = (
        (padded[:byte_count] << np.uint64(32))
        | (padded[1 : byte_count + 1] << np.uint64(24))
        | (padded[2 : byte_count + 2] << np.uint64(16))
        | (padded[3 : byte_count + 3] << np.uint64(8))
        | padded[4 : byte_count + 4]
    )
    # 32 prochains bits à chaque position de bit (au-delà de la fin : des zéros).
    next32 = np.empty((byte_count, 8), dtype=np.uint32)
    for bit in range(8):
        next32[:, bit] = (windows >> np.uint64(8 - bit)).astype(np.uint32)
    next32 = next32.ravel()
    prefix = next32 >> np.uint32(16)
    tables = []
    for packed, shift, mask, value_base in (_DC_TABLES, _AC_TABLES):
        extra = ((next32 >> shift[prefix]) & mask[prefix]).astype(np.int32)
        tables.append(packed[prefix].tolist())
        tables.append(_SIGNED_VALUES[value_base[prefix] + extra].tolist())
    return tables[0], tables[1], tables[2], tables[3]


def fast_decoder_available() -> bool:
    """Vrai si le module compilé ``ofr_snb_fast`` est utilisé."""
    return _fast is not None


def decode_coefficients(scan: bytes) -> np.ndarray:
    """Coefficients quantifiés (1024 blocs × 64, ordre naturel), DC déjà cumulés.

    Un flux trop court (dernier bloc parfois absent) laisse les blocs manquants
    à zéro ; un code invalide arrête le décodage de l'image à cet endroit.
    """
    if _fast is not None:
        values = np.frombuffer(_fast.decode_coefficients(scan), dtype="<i4")
        return values.astype(np.float64).reshape(BLOCK_COUNT, 64)
    return _decode_coefficients_python(scan)


def _decode_coefficients_python(scan: bytes) -> np.ndarray:
    """Version Python de ``decode_coefficients`` (secours et référence)."""
    dc_packed, dc_value, ac_packed, ac_value = _symbol_tables(scan)
    bit_count = len(scan) * 8
    coefficients = [0] * (BLOCK_COUNT * 64)
    zigzag = _ZIGZAG_LIST
    position = 0
    for base in range(0, BLOCK_COUNT * 64, 64):
        if position >= bit_count:
            break
        packed = dc_packed[position]
        if not packed:
            break
        coefficients[base] = dc_value[position]
        position += packed & 31
        index = 1
        while index < 64 and position < bit_count:
            packed = ac_packed[position]
            symbol = packed >> 5
            if symbol == END_OF_BLOCK:
                # Fin de bloc ; un code invalide (total nul) arrête l'image.
                position += (packed & 31) or bit_count
                break
            if symbol == ZERO_RUN:
                index += 16
            else:
                index += symbol >> 4
                if index < 64:
                    coefficients[base + zigzag[index]] = ac_value[position]
                index += 1
            position += packed & 31
    result = np.array(coefficients, dtype=np.float64).reshape(BLOCK_COUNT, 64)
    # Prédiction du DC remise à zéro au début de chaque rangée de blocs.
    result[:, 0] = np.cumsum(result[:, 0].reshape(BLOCKS_PER_ROW, BLOCKS_PER_ROW), axis=1).ravel()
    return result


def decode_frame(scan: bytes, quantization: np.ndarray | None = None) -> np.ndarray:
    """Image 256 × 256 en niveaux de gris (uint8)."""
    table = _DEFAULT_QUANTIZATION if quantization is None else quantization
    if _fast is not None:
        pixels = _fast.decode_frame(scan, np.asarray(table, dtype=np.float64).ravel().tolist())
        return np.frombuffer(pixels, dtype=np.uint8).reshape(FRAME_SIZE, FRAME_SIZE)
    return _decode_frame_python(scan, table)


def _decode_frame_python(scan: bytes, table: np.ndarray) -> np.ndarray:
    """Version Python de ``decode_frame`` (secours et référence)."""
    blocks = (_decode_coefficients_python(scan) * table).reshape(BLOCK_COUNT, 8, 8)
    pixels = _IDCT.T @ blocks @ _IDCT + 128
    image = pixels.reshape(BLOCKS_PER_ROW, BLOCKS_PER_ROW, 8, 8).transpose(0, 2, 1, 3)
    return np.clip(np.rint(image.reshape(FRAME_SIZE, FRAME_SIZE)), 0, 255).astype(np.uint8)


@dataclass(frozen=True)
class SnbFrame:
    """Une image d'un fichier SNB : horodatage et flux codé (décodé à la demande)."""

    index: int  # position dans le fichier, à partir de 0 (le SSM compte à partir de 1)
    timestamp: datetime  # heure locale de la station, sans fuseau
    quality: int
    region: tuple[int, int, int, int]  # « domaine codé » : xmin, xmax, ymin, ymax
    scan: bytes

    def decode(self) -> np.ndarray:
        if self.quality in (0, 50):
            return decode_frame(self.scan)
        return decode_frame(self.scan, quantization_table(self.quality))


def parse_header(header: bytes) -> tuple[datetime, int, tuple[int, int, int, int]]:
    """Horodatage, qualité et domaine codé de l'en-tête d'un enregistrement.

    Lève ``ValueError`` si l'horodatage est invalide (enregistrement abîmé).
    """
    quality = struct.unpack_from("<h", header, 11)[0]
    minute, hour, hundredths, second = header[13:17]
    year = struct.unpack_from("<H", header, 17)[0]
    day, month = header[19], header[20]
    region = struct.unpack_from("<4H", header, 23)
    moment = datetime(year, month, day, hour, minute, second) + timedelta(
        milliseconds=10 * hundredths
    )
    return moment, quality, region


def read_snb(data: bytes) -> tuple[list[SnbFrame], int]:
    """Images d'un fichier SNB et nombre d'enregistrements abîmés ignorés.

    Les numéros d'image restent ceux du fichier même quand un enregistrement
    abîmé est ignoré.
    """
    frames: list[SnbFrame] = []
    damaged = 0
    for index, (header, scan) in enumerate(iter_records(data)):
        try:
            moment, quality, region = parse_header(header)
        except (ValueError, struct.error):
            damaged += 1
            continue
        frames.append(SnbFrame(index, moment, quality, region, scan))
    return frames, damaged


def iter_records(data: bytes) -> Iterator[tuple[bytes, bytes]]:
    """(en-tête de 31 octets, flux codé) pour chaque enregistrement."""
    offset = 0
    while offset + RECORD_HEADER_SIZE <= len(data):
        size = struct.unpack_from("<I", data, offset + 4)[0]
        if size <= RECORD_HEADER_SIZE or offset + size > len(data):
            break
        yield (
            data[offset : offset + RECORD_HEADER_SIZE],
            data[offset + RECORD_HEADER_SIZE : offset + size],
        )
        offset += size
