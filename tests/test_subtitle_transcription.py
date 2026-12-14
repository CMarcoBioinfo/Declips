"""Tests du découpage audio et des temps relatifs à la transcription."""

import os
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.models.clip import Clip
from app.services.subtitle_transcription import (
    SubtitleTranscriptionWorker,
    _ensure_pyav_compatibility,
)


class SubtitleTranscriptionTests(unittest.TestCase):
    def test_pyav_19_compatibility_removes_only_removed_keyword(self):
        calls = []

        def pyav_19_open(filename, mode="r"):
            calls.append((filename, mode))
            return "opened"

        fake_av = types.SimpleNamespace(__version__="19.0.2", open=pyav_19_open)
        _ensure_pyav_compatibility(fake_av)

        self.assertEqual(
            fake_av.open("audio.wav", mode="r", metadata_errors="ignore"),
            "opened",
        )
        self.assertEqual(calls, [("audio.wav", "r")])

    def test_keeps_legacy_keyword_for_older_pyav(self):
        def pyav_18_open(*args, **kwargs):
            return args, kwargs

        fake_av = types.SimpleNamespace(__version__="18.0.0", open=pyav_18_open)
        _ensure_pyav_compatibility(fake_av)

        self.assertEqual(
            fake_av.open("audio.wav", metadata_errors="ignore"),
            (("audio.wav",), {"metadata_errors": "ignore"}),
        )

    def test_transcribes_only_clip_audio_and_returns_clip_relative_times(self):
        clip = Clip(12_500, 18_000, 1)
        worker = SubtitleTranscriptionWorker(
            "/tmp/source.mp4", clip, model_size="base", language="fr"
        )
        succeeded, failed = [], []
        model_calls, transcription_calls = [], []
        worker.succeeded.connect(succeeded.append)
        worker.failed.connect(failed.append)
        fake_segments = [
            types.SimpleNamespace(start=0.2, end=1.25, text=" First "),
            types.SimpleNamespace(start=5.1, end=6.0, text="Clamped"),
        ]
        class FakeModel:
            def transcribe(self, *args, **kwargs):
                transcription_calls.append((args, kwargs))
                return fake_segments, None

        def make_model(*args, **kwargs):
            model_calls.append((args, kwargs))
            return FakeModel()

        fake_whisper = types.SimpleNamespace(WhisperModel=make_model)

        def extract(command, **kwargs):
            Path(command[-1]).write_bytes(b"wav")

        with (
            patch("app.services.subtitle_transcription.executable_path", return_value="/usr/bin/ffmpeg"),
            patch("app.services.subtitle_transcription.subprocess.run", side_effect=extract) as run,
            patch.dict(sys.modules, {"faster_whisper": fake_whisper}),
        ):
            worker.run()

        command = run.call_args.args[0]
        self.assertEqual(command[command.index("-ss") + 1], "12.500")
        self.assertEqual(command[command.index("-t") + 1], "5.500")
        self.assertEqual(model_calls, [(('base',), {"device": "cpu", "compute_type": "int8"})])
        self.assertEqual(transcription_calls[0][1]["language"], "fr")
        self.assertTrue(transcription_calls[0][1]["vad_filter"])
        self.assertEqual(succeeded, [[(200, 1250, "First"), (5100, 5500, "Clamped")]])
        self.assertEqual(failed, [])
        self.assertFalse(Path(command[-1]).exists())


if __name__ == "__main__":
    unittest.main()
