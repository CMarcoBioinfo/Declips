"""Recherche et téléchargement de VOD Twitch avec yt-dlp."""

import re
from pathlib import Path
from urllib.parse import urlparse

from PySide6.QtCore import QThread, Signal

from app.utils.runtime_paths import executable_path

_CHANNEL_PATTERN = re.compile(r"^[A-Za-z0-9_]{1,25}$")
_VIDEO_ID_PATTERN = re.compile(r"^(?:v)?[0-9]+$")


class DownloadCancelled(Exception):
    """Interruption volontaire d'un téléchargement yt-dlp."""


def normalize_channel(value):
    """Renvoie le login d'une chaîne Twitch depuis un login ou une URL."""
    value = str(value).strip()
    if not value:
        raise ValueError("Enter a Twitch channel name or URL.")
    candidate = value
    if "://" in candidate or candidate.lower().startswith("twitch.tv/"):
        parsed = urlparse(candidate if "://" in candidate else f"https://{candidate}")
        if parsed.hostname not in {"twitch.tv", "www.twitch.tv"}:
            raise ValueError("Enter a URL from twitch.tv.")
        segments = [segment for segment in parsed.path.split("/") if segment]
        if len(segments) == 2 and segments[1].lower() == "videos":
            segments.pop()
        if len(segments) != 1:
            raise ValueError("Enter a Twitch channel URL, not a video URL.")
        candidate = segments[0]
    if not _CHANNEL_PATTERN.fullmatch(candidate):
        raise ValueError("The Twitch channel name is not valid.")
    return candidate


def list_vods(channel, limit=50):
    """Renvoie les VOD publiées d'une chaîne, de la plus récente à l'ancienne."""
    import yt_dlp

    login = normalize_channel(channel)
    options = {"quiet": True, "no_warnings": True, "extract_flat": "in_playlist",
               "playlistend": max(1, int(limit))}
    with yt_dlp.YoutubeDL(options) as downloader:
        playlist = downloader.extract_info(
            f"https://www.twitch.tv/{login}/videos", download=False
        )
    vods = []
    for item in (playlist or {}).get("entries") or ():
        if not item:
            continue
        video_id = str(item.get("id", ""))
        if not _VIDEO_ID_PATTERN.fullmatch(video_id):
            continue
        video_id = video_id.removeprefix("v")
        vods.append({
            "id": video_id,
            "title": item.get("title") or f"Twitch VOD {video_id}",
            "url": f"https://www.twitch.tv/videos/{video_id}",
            "timestamp": item.get("timestamp"),
            "duration": item.get("duration"),
        })
    return tuple(vods)


def download_vod(vod, destination, progress_hook=None, cancelled=None):
    """Télécharge une VOD accessible et renvoie le chemin du fichier final."""
    import yt_dlp

    video_id = str(vod.get("id", ""))
    if not _VIDEO_ID_PATTERN.fullmatch(video_id):
        raise ValueError("The selected Twitch VOD is not valid.")
    folder = Path(destination).expanduser()
    folder.mkdir(parents=True, exist_ok=True)
    final_paths = []

    def report_progress(status):
        if cancelled and cancelled():
            raise DownloadCancelled()
        if progress_hook:
            progress_hook(status)
        if status.get("status") == "finished" and status.get("filename"):
            final_paths.append(Path(status["filename"]))

    def after_move(status):
        filepath = status.get("info_dict", {}).get("filepath")
        if filepath:
            final_paths.append(Path(filepath))

    options = {
        "quiet": True, "no_warnings": True, "noplaylist": True,
        "format": "bestvideo*+bestaudio/best", "merge_output_format": "mp4",
        "outtmpl": str(folder / "%(title)s [%(id)s].%(ext)s"),
        "progress_hooks": [report_progress], "postprocessor_hooks": [after_move],
    }
    ffmpeg = executable_path("ffmpeg")
    if ffmpeg:
        options["ffmpeg_location"] = ffmpeg
    with yt_dlp.YoutubeDL(options) as downloader:
        info = downloader.extract_info(
            f"https://www.twitch.tv/videos/{video_id}", download=True
        )
        filepath = info.get("filepath") if info else None
        if filepath:
            final_paths.append(Path(filepath))
        if not final_paths and info:
            filepath = downloader.prepare_filename(info)
            if filepath:
                final_paths.append(Path(filepath))
    if not final_paths:
        raise FileNotFoundError("yt-dlp did not report the downloaded video file.")
    return str(final_paths[-1])


class TwitchWorker(QThread):
    """Exécute la recherche ou le téléchargement sans bloquer l'interface."""

    succeeded = Signal(object)
    failed = Signal(str)
    progress = Signal(int, str)
    cancelled = Signal()

    def __init__(self, operation, channel=None, vod=None, destination=None, parent=None):
        super().__init__(parent)
        self.operation = operation
        self.channel = channel
        self.vod = vod
        self.destination = destination
        self._cancel_requested = False

    def cancel(self):
        self._cancel_requested = True

    def run(self):
        try:
            if self.operation == "list":
                result = list_vods(self.channel)
            elif self.operation == "download":
                result = download_vod(
                    self.vod, self.destination, self._report_progress,
                    lambda: self._cancel_requested,
                )
            else:
                raise ValueError("Unknown Twitch operation.")
        except DownloadCancelled:
            self.cancelled.emit()
        except Exception as error:
            if self._cancel_requested:
                self.cancelled.emit()
            else:
                self.failed.emit(str(error))
        else:
            if self._cancel_requested:
                self.cancelled.emit()
            else:
                self.succeeded.emit(result)

    def _report_progress(self, status):
        info = status.get("info_dict", {})
        title = info.get("title") or self.vod.get("title", "")
        downloaded = status.get("downloaded_bytes", 0)
        total = status.get("total_bytes") or status.get("total_bytes_estimate")
        percentage = round(downloaded * 100 / total) if total else 0
        self.progress.emit(max(0, min(100, percentage)), title)
