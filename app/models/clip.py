"""Modèle léger d'un segment repéré dans une vidéo."""

from dataclasses import dataclass, field
import math

from app.models.subtitle import Subtitle
from app.models.video_composition import VideoComposition
from app.models.video_overlay import VideoOverlay
from app.models.video_view import VideoView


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
    subtitle_font_family: str = "DejaVu Sans"
    overlays: tuple[VideoOverlay, ...] = field(default_factory=tuple)
    dual_region: bool = False
    camera_region: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 0.5)
    gameplay_region: tuple[float, float, float, float] = (0.0, 0.5, 1.0, 0.5)
    video_views: tuple[VideoView, ...] = field(default_factory=tuple)
    layer_order: tuple[tuple[str, int], ...] = field(default_factory=tuple)

    def __post_init__(self):
        object.__setattr__(self, "subtitles", tuple(self.subtitles))
        if not isinstance(self.subtitle_font_family, str) or not self.subtitle_font_family.strip():
            raise ValueError("La police des sous-titres est invalide.")
        object.__setattr__(self, "subtitle_font_family", self.subtitle_font_family.strip())
        object.__setattr__(self, "overlays", tuple(self.overlays))
        if any(not isinstance(item, VideoOverlay) for item in self.overlays):
            raise ValueError("Le clip contient une superposition invalide.")
        if any(item.end_ms is not None and item.end_ms > self.duration_ms for item in self.overlays):
            raise ValueError("Les superpositions doivent rester dans la durée du clip.")
        if not isinstance(self.dual_region, bool):
            raise ValueError("Le mode caméra/jeu doit être booléen.")
        for region in (self.camera_region, self.gameplay_region):
            if (not isinstance(region, (tuple, list)) or len(region) != 4
                    or any(isinstance(value, bool) or not isinstance(value, (int, float))
                           or not math.isfinite(value) for value in region)
                    or region[0] < 0 or region[1] < 0 or region[2] <= 0 or region[3] <= 0
                    or region[0] + region[2] > 1 or region[1] + region[3] > 1):
                raise ValueError("Les zones caméra/jeu doivent être des rectangles normalisés valides.")
        object.__setattr__(self, "camera_region", tuple(float(value) for value in self.camera_region))
        object.__setattr__(self, "gameplay_region", tuple(float(value) for value in self.gameplay_region))
        if any(not isinstance(subtitle, Subtitle) for subtitle in self.subtitles):
            raise ValueError("Le clip contient un sous-titre invalide.")
        object.__setattr__(self, "subtitles", tuple(
            Subtitle(item.start_ms, item.end_ms, item.text,
                     item.font_size if item.font_size is not None else self.subtitle_font_size,
                     item.position if item.position is not None else self.subtitle_position,
                     item.position_x, item.position_y, item.font_family, item.color)
            for item in self.subtitles
        ))
        expected_layers = {
            *(('subtitle', index) for index in range(len(self.subtitles))),
            *(('overlay', index) for index in range(len(self.overlays))),
        }
        layer_order = tuple(tuple(layer) for layer in self.layer_order)
        if any(len(layer) != 2 or layer[0] not in {'subtitle', 'overlay'}
               or not isinstance(layer[1], int) or isinstance(layer[1], bool)
               for layer in layer_order):
            raise ValueError("L’ordre des couches du clip est invalide.")
        if not layer_order:
            layer_order = tuple(sorted(expected_layers, key=lambda layer: (layer[0] != "subtitle", layer[1])))
        if len(layer_order) != len(expected_layers) or set(layer_order) != expected_layers:
            raise ValueError("L’ordre des couches du clip est invalide.")
        object.__setattr__(self, "layer_order", layer_order)
        object.__setattr__(self, "video_views", tuple(self.video_views))
        if len(self.video_views) > 5 or any(not isinstance(item, VideoView) for item in self.video_views):
            raise ValueError("Un clip peut contenir de 0 à 5 vues vidéo valides.")
        ordered = sorted(self.subtitles, key=lambda item: (item.start_ms, item.end_ms))
        if any(item.end_ms > self.duration_ms for item in ordered):
            raise ValueError("Les sous-titres doivent rester dans la durée du clip.")
        if not isinstance(self.subtitle_font_size, int) or not 1 <= self.subtitle_font_size <= 96:
            raise ValueError("La taille des sous-titres doit être comprise entre 1 et 96.")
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
