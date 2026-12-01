"""Réglages d’adaptation d’un clip à un canevas d’export."""

from dataclasses import dataclass


COMPOSITION_MODES = ("blur", "solid", "crop")


@dataclass(frozen=True)
class VideoComposition:
    """Mode de fond, zoom et position du cadrage dans un canevas."""

    mode: str = "blur"
    zoom: float = 1.0
    center_x: float = 0.5
    center_y: float = 0.5
    band_height: float = 0.0

    def __post_init__(self):
        if self.mode not in COMPOSITION_MODES:
            raise ValueError("Le mode de composition est invalide.")
        for name in ("zoom", "center_x", "center_y"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError("Les réglages de cadrage doivent être numériques.")
        if not 1.0 <= self.zoom <= 3.0:
            raise ValueError("Le zoom doit être compris entre 1 et 3.")
        if not 0.0 <= self.center_x <= 1.0 or not 0.0 <= self.center_y <= 1.0:
            raise ValueError("La position du cadrage doit être comprise entre 0 et 1.")
        if isinstance(self.band_height, bool) or not isinstance(self.band_height, (int, float)):
            raise ValueError("La hauteur des bandes doit être numérique.")
        if not 0.0 <= self.band_height <= 0.45:
            raise ValueError("La hauteur des bandes doit être comprise entre 0 et 45 %.")
        object.__setattr__(self, "zoom", float(self.zoom))
        object.__setattr__(self, "center_x", float(self.center_x))
        object.__setattr__(self, "center_y", float(self.center_y))
        object.__setattr__(self, "band_height", float(self.band_height))
