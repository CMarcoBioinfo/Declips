"""Modèle léger d'un segment repéré dans une vidéo."""

from dataclasses import dataclass, field

from app.models.subtitle import Subtitle
from app.models.video_composition import VideoComposition


@dataclass(frozen=True)
class Clip:
    """Intervalle vidéo exprimé en millisecondes."""

    start_ms: int
    end_ms: int
    number: int
    subtitles: tuple[Subtitle, ...] = field(default_factory=tuple)
    subtitle_font_size: int = 30
    subtitle_position: str = "bottom"
    portrait_composition: VideoComposition = field(default_factory=VideoComposition)
    landscape_composition: VideoComposition = field(default_factory=VideoComposition)
    subtitle_x: float = 0.5
    subtitle_y: float = 0.88

    def __post_init__(self):
        object.__setattr__(self, "subtitles", tuple(self.subtitles))
        if any(not isinstance(subtitle, Subtitle) for subtitle in self.subtitles):
            raise ValueError("Le clip contient un sous-titre invalide.")
        object.__setattr__(self, "subtitles", tuple(
            Subtitle(item.start_ms, item.end_ms, item.text,
                     item.font_size if item.font_size is not None else self.subtitle_font_size,
                     item.position if item.position is not None else self.subtitle_position,
                     item.position_x, item.position_y)
            for item in self.subtitles
        ))
        ordered = sorted(self.subtitles, key=lambda item: (item.start_ms, item.end_ms))
        if any(item.end_ms > self.duration_ms for item in ordered):
            raise ValueError("Les sous-titres doivent rester dans la durée du clip.")
        if not isinstance(self.subtitle_font_size, int) or not 12 <= self.subtitle_font_size <= 96:
            raise ValueError("La taille des sous-titres doit être comprise entre 12 et 96.")
        if self.subtitle_position not in {"top", "center", "bottom"}:
            raise ValueError("La position des sous-titres est invalide.")

        for coordinate in (self.subtitle_x, self.subtitle_y):
            if isinstance(coordinate, bool) or not isinstance(coordinate, (int, float)) or not 0 <= coordinate <= 1:
                raise ValueError("La position commune des sous-titres doit être comprise entre 0 et 1.")
        object.__setattr__(self, "subtitle_x", float(self.subtitle_x))
        object.__setattr__(self, "subtitle_y", float(self.subtitle_y))

        if not isinstance(self.start_ms, int) or isinstance(self.start_ms, bool) or self.start_ms < 0:
            raise ValueError("Le début du clip ne peut pas être négatif.")
        if not isinstance(self.end_ms, int) or isinstance(self.end_ms, bool) or self.end_ms <= self.start_ms:
            raise ValueError("La fin du clip doit suivre son début.")
        if not isinstance(self.number, int) or isinstance(self.number, bool) or self.number < 1:
            raise ValueError("Le numéro du clip doit être positif.")

    @property
    def duration_ms(self):
        """Durée du segment en millisecondes."""
        return self.end_ms - self.start_ms
