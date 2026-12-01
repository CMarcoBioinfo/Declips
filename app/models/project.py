"""Persistance JSON d'un projet Declic et de ses clips."""

import json
from dataclasses import dataclass
from pathlib import Path

from app.models.clip import Clip
from app.models.subtitle import Subtitle
from app.models.video_composition import VideoComposition


@dataclass(frozen=True)
class Project:
    """Projet de montage non destructif rattaché à une vidéo source."""

    source: str
    clips: tuple[Clip, ...]
    subtitles: tuple[Subtitle, ...] = ()

    def __post_init__(self):
        if not isinstance(self.source, str) or not self.source.strip():
            raise ValueError("Le chemin de la vidéo source est obligatoire.")
        object.__setattr__(self, "source", str(Path(self.source).expanduser().resolve()))
        clips = tuple(self.clips)
        if any(not isinstance(clip, Clip) for clip in clips):
            raise ValueError("Le projet contient un clip invalide.")
        legacy = tuple(self.subtitles)
        if any(not isinstance(item, Subtitle) for item in legacy):
            raise ValueError("Le projet contient un sous-titre invalide.")
        if legacy:
            migrated = []
            for clip in clips:
                relative = list(clip.subtitles)
                for item in legacy:
                    left, right = max(clip.start_ms, item.start_ms), min(clip.end_ms, item.end_ms)
                    if left < right:
                        relative.append(Subtitle(left - clip.start_ms, right - clip.start_ms,
                                                 item.text, item.font_size, item.position))
                migrated.append(Clip(clip.start_ms, clip.end_ms, clip.number, tuple(relative),
                                     clip.subtitle_font_size, clip.subtitle_position,
                                     clip.portrait_composition, clip.landscape_composition,
                                     clip.subtitle_x, clip.subtitle_y))
            clips = tuple(migrated)
        object.__setattr__(self, "clips", clips)
        object.__setattr__(self, "subtitles", ())

    def save(self, filename):
        """Enregistre les sous-titres relatifs avec leur clip dans le projet."""
        project_path = Path(filename).expanduser()
        payload = {
            "version": 4,
            "source": self.source,
            "clips": [
                {
                    "start_ms": clip.start_ms,
                    "end_ms": clip.end_ms,
                    "number": clip.number,
                    "subtitles": [
                        {"start_ms": item.start_ms, "end_ms": item.end_ms, "text": item.text,
                         "font_size": item.font_size, "position": item.position,
                         "position_x": item.position_x, "position_y": item.position_y}
                        for item in clip.subtitles
                    ],
                    "subtitle_font_size": clip.subtitle_font_size,
                    "subtitle_position": clip.subtitle_position,
                    "subtitle_x": clip.subtitle_x,
                    "subtitle_y": clip.subtitle_y,
                    "composition": {
                        orientation: {
                            "mode": composition.mode,
                            "zoom": composition.zoom,
                            "center_x": composition.center_x,
                            "center_y": composition.center_y,
                            "band_height": composition.band_height,
                        }
                        for orientation, composition in (
                            ("portrait", clip.portrait_composition),
                            ("landscape", clip.landscape_composition),
                        )
                    },
                }
                for clip in self.clips
            ],
        }
        project_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    @classmethod
    def load(cls, filename):
        """Charge un projet actuel ou migre les sous-titres globaux d'un projet v1."""
        project_path = Path(filename).expanduser().resolve()
        try:
            payload = json.loads(project_path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict) or payload.get("version") not in (1, 2, 3, 4):
                raise ValueError("La version du fichier projet n'est pas prise en charge.")
            source = payload["source"]
            if not isinstance(source, str) or not source.strip():
                raise ValueError("Le chemin de la vidéo source est invalide.")
            source_path = Path(source).expanduser()
            if not source_path.is_absolute():
                source_path = project_path.parent / source_path
            clips_data = payload["clips"]
            if not isinstance(clips_data, list):
                raise ValueError("La liste des clips du projet est invalide.")
            legacy_subtitles_data = payload.get("subtitles", []) if payload["version"] == 1 else []
            if not isinstance(legacy_subtitles_data, list):
                raise ValueError("La liste des sous-titres du projet est invalide.")
            legacy = tuple(Subtitle(item["start_ms"], item["end_ms"], item["text"])
                           for item in legacy_subtitles_data if isinstance(item, dict))
            if len(legacy) != len(legacy_subtitles_data):
                raise ValueError("Le projet contient un sous-titre invalide.")
            clips = []
            for data in clips_data:
                if not isinstance(data, dict):
                    raise ValueError("Le projet contient un clip invalide.")
                start, end = data["start_ms"], data["end_ms"]
                subtitles_data = data.get("subtitles", [])
                if not isinstance(subtitles_data, list):
                    raise ValueError("La liste des sous-titres du clip est invalide.")
                subtitles = [Subtitle(item["start_ms"], item["end_ms"], item["text"],
                                      item.get("font_size"), item.get("position"),
                                      item.get("position_x"), item.get("position_y"))
                             for item in subtitles_data if isinstance(item, dict)]
                if len(subtitles) != len(subtitles_data):
                    raise ValueError("Le clip contient un sous-titre invalide.")
                if payload["version"] == 1:
                    for item in legacy:
                        left, right = max(start, item.start_ms), min(end, item.end_ms)
                        if left < right:
                            subtitles.append(Subtitle(left - start, right - start, item.text))
                composition_data = data.get("composition", {})
                if not isinstance(composition_data, dict):
                    raise ValueError("Les réglages de cadrage du clip sont invalides.")
                compositions = {}
                for orientation in ("portrait", "landscape"):
                    values = composition_data.get(orientation, {})
                    if not isinstance(values, dict):
                        raise ValueError("Les réglages de cadrage du clip sont invalides.")
                    compositions[orientation] = VideoComposition(**values)
                clips.append(Clip(start, end, data["number"], tuple(subtitles),
                                  data.get("subtitle_font_size", 30),
                                  data.get("subtitle_position", "bottom"),
                                  compositions["portrait"], compositions["landscape"],
                                  data.get("subtitle_x", 0.5), data.get("subtitle_y", 0.88)))
            if len(clips) != len(clips_data):
                raise ValueError("Le projet contient un clip invalide.")
            return cls(str(source_path), tuple(clips))
        except (KeyError, TypeError, json.JSONDecodeError) as error:
            raise ValueError("Le fichier projet est invalide ou incomplet.") from error
