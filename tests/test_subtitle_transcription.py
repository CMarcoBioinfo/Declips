"""Tests du découpage audio et des temps relatifs à la transcription."""

import os
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from app.services.subtitle_transcription import _captions_from_words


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
        self.assertTrue(transcription_calls[0][1]["word_timestamps"])
        self.assertEqual(succeeded, [[(200, 1250, "First"), (5100, 5500, "Clamped")]])
        self.assertEqual(failed, [])
        self.assertFalse(Path(command[-1]).exists())

    def test_word_timestamps_group_into_short_pause_and_sentence_aligned_captions(self):
        words = [
            types.SimpleNamespace(start=0.1, end=0.45, word="Hello"),
            types.SimpleNamespace(start=0.45, end=0.8, word=","),
            types.SimpleNamespace(start=0.82, end=1.2, word=" there"),
            types.SimpleNamespace(start=1.2, end=1.6, word=" friend."),
            types.SimpleNamespace(start=2.5, end=2.9, word="This"),
            types.SimpleNamespace(start=2.9, end=3.2, word=" is"),
            types.SimpleNamespace(start=3.2, end=3.5, word=" great!")
        ]

        captions = _captions_from_words(words, 5000)

        self.assertEqual(captions, [
            (100, 1600, "Hello, there friend."),
            (2500, 3500, "This is great!"),
        ])

    def test_word_timestamps_split_long_utterances_near_target_duration(self):
        words = [
            types.SimpleNamespace(start=index * 0.4, end=index * 0.4 + 0.35,
                                  word=(" word" if index else "Word"))
            for index in range(20)
        ]

        captions = _captions_from_words(words, 10_000)

        self.assertGreater(len(captions), 1)
        self.assertTrue(all(end - start <= 4200 for start, end, _text in captions))
        self.assertEqual(captions[0][0], 0)
        self.assertEqual(captions[-1][1], 7950)
        self.assertEqual(" ".join(text for _start, _end, text in captions),
                         " ".join(["Word"] + ["word"] * 19))

    def test_word_timestamps_clamp_to_clip_and_skip_invalid_words(self):
        words = [
            types.SimpleNamespace(start=-0.2, end=0.4, word=" Start"),
            types.SimpleNamespace(start=0.5, end=0.4, word="invalid"),
            types.SimpleNamespace(start=1.0, end=3.0, word=" End."),
        ]

        self.assertEqual(
            _captions_from_words(words, 2000),
            [(0, 400, "Start"), (1000, 2000, "End.")],
        )


if __name__ == "__main__":
    unittest.main()
