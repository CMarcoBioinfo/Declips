"""Métadonnées structurées d'une vidéo."""

from dataclasses import dataclass
from math import isfinite


@dataclass(frozen=True)
class VideoInfo:
    """Durée et dimensions vidéo renvoyées par l'analyse du fichier."""

    duration_seconds: float
    width: int
    height: int

    def __post_init__(self):
        if (
            isinstance(self.duration_seconds, bool)
            or not isinstance(self.duration_seconds, (int, float))
            or not isfinite(self.duration_seconds)
            or self.duration_seconds <= 0
        ):
            raise ValueError("La durée de la vidéo doit être positive et finie.")
        if (
            isinstance(self.width, bool)
            or isinstance(self.height, bool)
            or not isinstance(self.width, int)
            or not isinstance(self.height, int)
            or self.width <= 0
            or self.height <= 0
        ):
            raise ValueError("Les dimensions vidéo doivent être des entiers positifs.")
