"""Réglages d'affichage de l'image : luminosité, contraste, gamma.

Un réglage global et, en option, une zone réglée séparément (ex. bas de la
vitre plus sombre), appliquée en plus du réglage global avec un fondu sur ses
bords. Seul l'affichage est modifié : vidéos, mesures, exports et analyses
utilisent l'image d'origine.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from functools import lru_cache

import numpy as np
from PySide6.QtGui import QImage

BRIGHTNESS_RANGE = (-100, 100)
CONTRAST_RANGE = (-100, 100)
GAMMA_RANGE = (0.2, 5.0)


@dataclass(frozen=True, slots=True)
class ToneSettings:
    """Luminosité et contraste de -100 à 100, gamma > 1 : éclaircit les tons sombres."""

    brightness: int = 0
    contrast: int = 0
    gamma: float = 1.0

    def __post_init__(self) -> None:
        if not BRIGHTNESS_RANGE[0] <= self.brightness <= BRIGHTNESS_RANGE[1]:
            raise ValueError("Luminosité hors limites.")
        if not CONTRAST_RANGE[0] <= self.contrast <= CONTRAST_RANGE[1]:
            raise ValueError("Contraste hors limites.")
        if not GAMMA_RANGE[0] <= self.gamma <= GAMMA_RANGE[1]:
            raise ValueError("Gamma hors limites.")

    @property
    def is_neutral(self) -> bool:
        return self.brightness == 0 and self.contrast == 0 and abs(self.gamma - 1.0) < 1e-6

    def lut(self) -> np.ndarray:
        return _lut(self.brightness, self.contrast, round(self.gamma, 3))


@lru_cache(maxsize=32)
def _lut(brightness: int, contrast: int, gamma: float) -> np.ndarray:
    values = np.arange(256, dtype=np.float64) / 255.0
    # Gamma d'abord (tons sombres), puis contraste autour du gris moyen, puis décalage.
    values = values ** (1.0 / gamma)
    factor = 2.0 ** (contrast / 50.0)  # de ×0,25 à ×4
    values = (values - 0.5) * factor + 0.5
    values = values + brightness / 100.0 * 0.5
    table = np.clip(np.rint(values * 255.0), 0, 255).astype(np.uint8)
    table.flags.writeable = False
    return table


@dataclass(frozen=True, slots=True)
class LocalAdjustment:
    """Zone réglée séparément, en pixels d'une image de référence."""

    x: float
    y: float
    width: float
    height: float
    frame_width: int
    frame_height: int
    tone: ToneSettings = field(default_factory=lambda: ToneSettings(gamma=1.6))
    feather: int = 30
    enabled: bool = True

    def scaled_to(self, width: int, height: int) -> tuple[int, int, int, int]:
        """Rectangle entier, ramené aux dimensions de l'image et borné à celle-ci."""
        scale_x = width / self.frame_width
        scale_y = height / self.frame_height
        left = max(0, min(width, round(self.x * scale_x)))
        top = max(0, min(height, round(self.y * scale_y)))
        right = max(left, min(width, round((self.x + self.width) * scale_x)))
        bottom = max(top, min(height, round((self.y + self.height) * scale_y)))
        return left, top, right - left, bottom - top


@dataclass(frozen=True, slots=True)
class ImageAdjustments:
    enabled: bool = True
    tone: ToneSettings = field(default_factory=ToneSettings)
    local: LocalAdjustment | None = None

    @property
    def is_active(self) -> bool:
        if not self.enabled:
            return False
        local_active = (
            self.local is not None and self.local.enabled and not self.local.tone.is_neutral
        )
        return not self.tone.is_neutral or local_active

    def to_json(self) -> str:
        return json.dumps(asdict(self))

    @classmethod
    def from_json(cls, text: str | None) -> ImageAdjustments:
        """Réglages enregistrés ; valeurs par défaut si le texte est absent ou invalide."""
        if not text:
            return cls()
        try:
            data = json.loads(text)
            local = data.get("local")
            return cls(
                enabled=bool(data.get("enabled", True)),
                tone=ToneSettings(**data.get("tone", {})),
                local=(
                    LocalAdjustment(**{**local, "tone": ToneSettings(**local.get("tone", {}))})
                    if local
                    else None
                ),
            )
        except (TypeError, ValueError, AttributeError):
            return cls()


@lru_cache(maxsize=8)
def _feather_mask(
    width: int, height: int, left: int, top: int, right: int, bottom: int
) -> np.ndarray:
    """Poids 0 → 256 depuis chaque bord fondu vers l'intérieur (0 : bord net)."""
    columns = np.arange(width, dtype=np.float32) + 0.5
    rows = np.arange(height, dtype=np.float32) + 0.5
    ones_x = np.ones(width, dtype=np.float32)
    ones_y = np.ones(height, dtype=np.float32)
    horizontal = np.minimum(
        columns / left if left else ones_x, (width - columns) / right if right else ones_x
    )
    vertical = np.minimum(
        rows / top if top else ones_y, (height - rows) / bottom if bottom else ones_y
    )
    mask = np.clip(np.minimum(vertical[:, None], horizontal[None, :]), 0.0, 1.0)
    # Transition douce (smoothstep) plutôt que linéaire.
    mask = mask * mask * (3.0 - 2.0 * mask)
    weights = np.rint(mask * 256).astype(np.int16)[:, :, None]
    weights.flags.writeable = False
    return weights


def _blend(base: np.ndarray, adjusted: np.ndarray, weights: np.ndarray) -> np.ndarray:
    difference = adjusted.astype(np.int16) - base.astype(np.int16)
    blended = base.astype(np.int32) + ((difference.astype(np.int32) * weights + 128) >> 8)
    return blended.astype(np.uint8)


def _to_rgb_array(image: QImage) -> np.ndarray:
    if image.format() != QImage.Format.Format_RGB888:
        image = image.convertToFormat(QImage.Format.Format_RGB888)
    width, height = image.width(), image.height()
    buffer = np.frombuffer(image.constBits(), dtype=np.uint8, count=image.sizeInBytes())
    rows = buffer.reshape(height, image.bytesPerLine())
    return rows[:, : width * 3].reshape(height, width, 3).copy()


def adjust_array(array: np.ndarray, adjustments: ImageAdjustments) -> np.ndarray:
    """Applique les réglages à une image RGB uint8 (hauteur, largeur, 3)."""
    result = array
    if not adjustments.tone.is_neutral:
        result = adjustments.tone.lut()[result]
    local = adjustments.local
    if local is None or not local.enabled or local.tone.is_neutral:
        return result
    height, width = result.shape[:2]
    x, y, w, h = local.scaled_to(width, height)
    if w <= 0 or h <= 0:
        return result
    if result is array:
        result = array.copy()
    region = result[y : y + h, x : x + w]
    lut = local.tone.lut()
    feather = max(0, min(round(local.feather * width / local.frame_width), (min(w, h) + 1) // 2))
    # Pas de fondu sur un bord de la zone confondu avec le bord de l'image.
    left = feather if x > 0 else 0
    top = feather if y > 0 else 0
    right = feather if x + w < width else 0
    bottom = feather if y + h < height else 0
    # Intérieur : réglage plein ; bandes des bords fondus : mélange (seul calcul coûteux).
    inner = region[top : h - bottom, left : w - right]
    weights = _feather_mask(w, h, left, top, right, bottom)
    bands = (
        (slice(0, top), slice(0, w)),
        (slice(h - bottom, h), slice(0, w)),
        (slice(top, h - bottom), slice(0, left)),
        (slice(top, h - bottom), slice(w - right, w)),
    )
    for rows, columns in bands:
        band = region[rows, columns]
        if band.size:
            region[rows, columns] = _blend(band, lut[band], weights[rows, columns])
    if inner.size:
        inner[...] = lut[inner]
    return result


def adjust_image(image: QImage, adjustments: ImageAdjustments | None) -> QImage:
    """Image réglée pour l'affichage ; l'image d'origine si rien n'est à appliquer."""
    if adjustments is None or not adjustments.is_active or image.isNull():
        return image
    array = np.ascontiguousarray(adjust_array(_to_rgb_array(image), adjustments))
    height, width = array.shape[:2]
    return QImage(array.data, width, height, width * 3, QImage.Format.Format_RGB888).copy()
