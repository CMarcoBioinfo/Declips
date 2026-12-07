"""Modèle de sous-titre positionné sur la chronologie de la vidéo source."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Subtitle:
    """Phrase sous-titrée dont les bornes sont exprimées en millisecondes."""

    start_ms: int
    end_ms: int
    text: str
    font_size: int | None = None
    position: str | None = None
    position_x: float | None = None
    position_y: float | None = None
    font_family: str | None = None
    color: str | None = None

    def __post_init__(self):
        if not isinstance(self.start_ms, int) or isinstance(self.start_ms, bool) or self.start_ms < 0:
            raise ValueError("Le début du sous-titre doit être un temps positif ou nul.")
        if not isinstance(self.end_ms, int) or isinstance(self.end_ms, bool) or self.end_ms <= self.start_ms:
            raise ValueError("La fin du sous-titre doit suivre son début.")
        if not isinstance(self.text, str) or not self.text.strip():
            raise ValueError("Le texte du sous-titre ne peut pas être vide.")
        if self.font_size is not None and (
            not isinstance(self.font_size, int) or isinstance(self.font_size, bool)
            or not 1 <= self.font_size <= 96
        ):
            raise ValueError("La taille du sous-titre doit être comprise entre 1 et 96.")
        if self.position is not None and self.position not in {"top", "center", "bottom"}:
            raise ValueError("La position du sous-titre est invalide.")
        for coordinate in (self.position_x, self.position_y):
            if coordinate is not None and (
                isinstance(coordinate, bool) or not isinstance(coordinate, (int, float))
                or not 0.0 <= coordinate <= 1.0
            ):
                raise ValueError("La position libre du sous-titre doit être comprise entre 0 et 1.")
        if self.font_family is not None:
            if not isinstance(self.font_family, str) or not self.font_family.strip():
                raise ValueError("La police du sous-titre est invalide.")
            object.__setattr__(self, "font_family", self.font_family.strip())
        if self.color is not None:
            from PySide6.QtGui import QColor
            color = QColor(self.color)
            if not color.isValid():
                raise ValueError("La couleur du sous-titre est invalide.")
            object.__setattr__(self, "color", color.name().upper())
        if (self.position_x is None) != (self.position_y is None):
            raise ValueError("Les deux coordonnées du sous-titre doivent être définies ensemble.")
        if self.position_x is not None:
            object.__setattr__(self, "position_x", float(self.position_x))
            object.__setattr__(self, "position_y", float(self.position_y))
        object.__setattr__(self, "text", self.text.strip())
