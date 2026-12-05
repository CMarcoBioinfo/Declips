"""Une vue recadrée et placée sur le canevas de sortie."""

from dataclasses import dataclass
import math


@dataclass(frozen=True)
class VideoView:
    """Rectangle source et rectangle de destination, exprimés en fractions."""

    source_x: float = 0.0
    source_y: float = 0.0
    source_width: float = 1.0
    source_height: float = 1.0
    x: float = 0.0
    y: float = 0.0
    width: float = 1.0
    height: float = 1.0
    name: str = "Zone"

    def __post_init__(self):
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("Le nom d’une zone vidéo doit être non vide.")
        object.__setattr__(self, "name", self.name.strip())
        for prefix in ("source_", ""):
            x_name, y_name = prefix + "x", prefix + "y"
            width_name, height_name = prefix + "width", prefix + "height"
            x, y = getattr(self, x_name), getattr(self, y_name)
            width, height = getattr(self, width_name), getattr(self, height_name)
            if any(isinstance(value, bool) or not isinstance(value, (int, float))
                   or not math.isfinite(value) for value in (x, y, width, height)):
                raise ValueError("Les coordonnées de vue doivent être numériques et finies.")
            if x < 0 or y < 0 or width <= 0 or height <= 0 or x + width > 1 or y + height > 1:
                raise ValueError("Les rectangles de vue doivent rester dans le canevas.")
            for name in (x_name, y_name, width_name, height_name):
                object.__setattr__(self, name, float(getattr(self, name)))
