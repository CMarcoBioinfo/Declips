"""Importation et chargement des polices de sous-titres ajoutées par l’utilisateur."""

import hashlib
import shutil
from pathlib import Path

from PySide6.QtCore import QStandardPaths
from PySide6.QtGui import QFontDatabase


def custom_font_directory():
    """Dossier persistant pour les fichiers de polices importés."""
    root = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation)
    directory = Path(root) / "Declips" / "fonts"
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def import_font_file(filename):
    """Copie une police choisie dans le dossier Declips durable et la charge."""
    source = Path(filename).expanduser().resolve()
    if not source.is_file() or source.suffix.lower() not in {".ttf", ".otf", ".ttc"}:
        raise ValueError("Choisissez un fichier de police TrueType ou OpenType (.ttf, .otf, .ttc).")
    directory = custom_font_directory()
    destination = directory / source.name
    if source != destination:
        if destination.exists() and destination.read_bytes() != source.read_bytes():
            digest = hashlib.sha256(str(source).encode("utf-8")).hexdigest()[:10]
            destination = directory / f"{source.stem}-{digest}{source.suffix}"
        if not destination.exists():
            shutil.copy2(source, destination)
    font_id = QFontDatabase.addApplicationFont(str(destination))
    if font_id < 0:
        raise ValueError("Impossible de charger ce fichier de police.")
    return destination, tuple(QFontDatabase.applicationFontFamilies(font_id))


def load_custom_fonts(settings):
    """Recharge les polices importées et renvoie les chemins encore valides."""
    paths = settings.value("subtitles/custom_font_paths", [], type=list)
    loaded = []
    for filename in paths:
        path = Path(filename)
        if path.is_file() and QFontDatabase.addApplicationFont(str(path)) >= 0:
            loaded.append(str(path))
    if loaded != paths:
        settings.setValue("subtitles/custom_font_paths", loaded)
    return loaded
