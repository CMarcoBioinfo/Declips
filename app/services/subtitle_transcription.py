"""Transcription locale d'un clip vidéo par Faster-Whisper."""

import os
import subprocess
import tempfile
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from app.utils.runtime_paths import executable_path


def _ensure_pyav_compatibility(av_module=None):
    """Ignore the removed metadata_errors option when Faster-Whisper opens audio."""
    if av_module is None:
        import av as av_module

    try:
        pyav_major = int(av_module.__version__.split(".", 1)[0])
    except (AttributeError, ValueError):
        return
    if pyav_major < 19 or getattr(av_module.open, "_declic_compatible", False):
        return

    original_open = av_module.open

    def compatible_open(*args, **kwargs):
        kwargs.pop("metadata_errors", None)
        return original_open(*args, **kwargs)

    compatible_open._declic_compatible = True
    av_module.open = compatible_open


TRANSCRIPTION_MODELS = ("tiny", "base", "small", "medium", "large-v3")
TRANSCRIPTION_LANGUAGES = (
    ("Auto-detect", None),
    ("English", "en"),
    ("French", "fr"),
    ("Spanish", "es"),
    ("German", "de"),
    ("Italian", "it"),
    ("Portuguese", "pt"),
    ("Japanese", "ja"),
    ("Korean", "ko"),
    ("Chinese", "zh"),
    ("Russian", "ru"),
)


class SubtitleTranscriptionWorker(QThread):
    """Reconnaît les paroles d'une vidéo dans un fil de travail Qt."""

    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(self, video_path, clip, model_size="small", language=None, parent=None):
        super().__init__(parent)
        self.video_path = str(video_path)
        self.clip = clip
        self.model_size = model_size
        self.language = language

    def run(self):
        audio_path = None
        try:
            ffmpeg = executable_path("ffmpeg")
            if not ffmpeg:
                self.failed.emit("ffmpeg_missing")
                return
            fd, audio_path = tempfile.mkstemp(suffix=".wav")
            os.close(fd)
            subprocess.run(
                [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-ss",
                 f"{self.clip.start_ms / 1000:.3f}", "-i", self.video_path, "-t",
                 f"{self.clip.duration_ms / 1000:.3f}", "-vn", "-ac", "1", "-ar",
                 "16000", "-c:a", "pcm_s16le", audio_path],
                check=True, capture_output=True, text=True,
            )
            _ensure_pyav_compatibility()
            from faster_whisper import WhisperModel

            model = WhisperModel(self.model_size, device="cpu", compute_type="int8")
            segments, _info = model.transcribe(
                audio_path, language=self.language, vad_filter=True, beam_size=5,
            )
            results = []
            for segment in segments:
                text = segment.text.strip()
                if text:
                    start = max(0, round(segment.start * 1000))
                    end = min(self.clip.duration_ms, round(segment.end * 1000))
                    if start < end:
                        results.append((start, end, text))
            if not results:
                self.failed.emit("no_speech")
                return
            self.succeeded.emit(results)
        except ImportError:
            self.failed.emit("dependency_missing")
        except Exception as error:
            self.failed.emit(str(error))
        finally:
            if audio_path:
                Path(audio_path).unlink(missing_ok=True)
