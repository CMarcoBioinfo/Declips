import json
import subprocess

from PySide6.QtCore import QThread, Signal

from app.models.video_info import VideoInfo
from app.utils.runtime_paths import executable_path


def probe_video(video_path):
    """Récupère avec ffprobe la durée et les dimensions d'une vidéo."""
    result = subprocess.run(
        [
            executable_path("ffprobe") or "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height:format=duration",
            "-of",
            "json",
            str(video_path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )

    metadata = json.loads(result.stdout)
    video_stream = metadata["streams"][0]
    duration = float(metadata["format"]["duration"])

    return VideoInfo(
        duration_seconds=duration,
        width=video_stream["width"],
        height=video_stream["height"],
    )


class VideoProbeWorker(QThread):
    """Exécute l'analyse vidéo en arrière-plan et émet son résultat ou erreur."""

    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(self, video_path, parent=None):
        """Mémorise le chemin vidéo et initialise le fil d'arrière-plan."""
        super().__init__(parent)
        self.video_path = video_path

    def run(self):
        """Analyse la vidéo puis signale le résultat ou un code d'erreur."""
        try:
            result = probe_video(self.video_path)
        except FileNotFoundError:
            self.failed.emit("ffprobe_not_found")
        except subprocess.CalledProcessError:
            self.failed.emit("probe_failed")
        except (KeyError, IndexError, ValueError):
            self.failed.emit("invalid_metadata")
        else:
            self.succeeded.emit(result)
