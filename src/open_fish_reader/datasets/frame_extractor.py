from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import av
import numpy as np


@dataclass(frozen=True, slots=True)
class FrameTarget:
    frame_number: int
    pts: int | None


def extract_frames(video_path: Path, targets: list[FrameTarget]) -> dict[FrameTarget, np.ndarray]:
    """Décode la vidéo une fois et renvoie les images demandées en RGB.

    Une cible est retrouvée par son PTS lorsqu'il est connu : c'est
    l'identifiant le plus fiable, indépendant du mode de lecture utilisé lors
    de l'annotation. Sinon, ou si le PTS n'apparaît pas dans le flux, le
    numéro d'image dans l'ordre de décodage est utilisé.
    """
    if not targets:
        return {}

    by_pts = {target.pts: target for target in targets if target.pts is not None}
    by_index = {target.frame_number: target for target in targets}
    found: dict[FrameTarget, np.ndarray] = {}
    index_fallback: dict[FrameTarget, np.ndarray] = {}
    last_needed_index = max(target.frame_number for target in targets)

    with av.open(str(video_path)) as container:
        if not container.streams.video:
            raise ValueError(f"Aucun flux vidéo dans {video_path.name}.")
        stream = container.streams.video[0]
        for frame_index, frame in enumerate(container.decode(stream)):
            target = by_pts.get(frame.pts) if frame.pts is not None else None
            if target is not None and target not in found:
                found[target] = frame.to_ndarray(format="rgb24")

            indexed = by_index.get(frame_index)
            if indexed is not None and indexed not in found:
                array = frame.to_ndarray(format="rgb24")
                if indexed.pts is None:
                    found[indexed] = array
                else:
                    index_fallback[indexed] = array

            if len(found) == len(targets):
                break
            if frame_index > last_needed_index and not by_pts.keys() - {item.pts for item in found}:
                break

    for target, array in index_fallback.items():
        found.setdefault(target, array)
    return found
