"""Image ou animation incrustée sur un clip."""

from dataclasses import dataclass
import math
from pathlib import Path


@dataclass(frozen=True)
class VideoOverlay:
    """Superposition persistante, placée en coordonnées normalisées du canevas."""

    path: str
    x: float = 0.8
    y: float = 0.12
    width: float = 0.18
    start_ms: int | None = None
    end_ms: int | None = None

    def __post_init__(self):
        if not isinstance(self.path, str) or not self.path.strip():
            raise ValueError("Le fichier de superposition est obligatoire.")
        object.__setattr__(self, "path", str(Path(self.path).expanduser()))
        for name in ("x", "y", "width"):
            value = getattr(self, name)
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not math.isfinite(value) or not 0 <= value <= 1):
                raise ValueError("La position et la taille de la superposition doivent être comprises entre 0 et 1.")
            object.__setattr__(self, name, float(value))
        if self.width == 0:
            raise ValueError("La largeur de la superposition doit être positive.")
        if (self.start_ms is None) != (self.end_ms is None):
            raise ValueError("Le début et la fin de la superposition doivent être définis ensemble.")
        if self.start_ms is not None:
            if (not isinstance(self.start_ms, int) or isinstance(self.start_ms, bool)
                    or self.start_ms < 0 or not isinstance(self.end_ms, int)
                    or isinstance(self.end_ms, bool) or self.end_ms <= self.start_ms):
                raise ValueError("La période de la superposition est invalide.")
