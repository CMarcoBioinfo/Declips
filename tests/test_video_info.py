"""Tests du modèle de métadonnées et du service d'analyse vidéo."""

import json
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QTranslator
from PySide6.QtWidgets import QApplication

from app.models.video_info import VideoInfo
from app.services.video_probe import probe_video
from app.ui.main_window import MainWindow


class VideoInfoModelTests(unittest.TestCase):
    def test_stores_duration_and_dimensions(self):
        info = VideoInfo(duration_seconds=12.5, width=1920, height=1080)
        self.assertEqual(info.duration_seconds, 12.5)
        self.assertEqual(info.width, 1920)
        self.assertEqual(info.height, 1080)

    def test_rejects_invalid_duration_or_dimensions(self):
        invalid_values = (
            (0, 1920, 1080),
            (-1, 1920, 1080),
            (float("nan"), 1920, 1080),
            (10, 0, 1080),
            (10, 1920, -1),
            (10, 1920.5, 1080),
        )
        for values in invalid_values:
            with self.subTest(values=values), self.assertRaises(ValueError):
                VideoInfo(*values)

    def test_is_immutable(self):
        info = VideoInfo(duration_seconds=12.5, width=1920, height=1080)
        with self.assertRaises(AttributeError):
            info.width = 1280


class VideoProbeTests(unittest.TestCase):
    @patch("app.services.video_probe.subprocess.run")
    def test_probe_returns_video_info_model(self, run):
        run.return_value.stdout = json.dumps(
            {
                "format": {"duration": "12.5"},
                "streams": [{"width": 1920, "height": 1080}],
            }
        )

        result = probe_video("sample.mp4")

        self.assertEqual(result, VideoInfo(12.5, 1920, 1080))
        self.assertIsInstance(result, VideoInfo)
        run.assert_called_once()


class VideoInfoWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_window_displays_video_info_fields(self):
        window = MainWindow(QTranslator(self.app))
        try:
            window.show_video_info(VideoInfo(65, 1920, 1080))
            self.assertIn("00:01:05", window.video_info_label.text())
            self.assertIn("1920 × 1080", window.video_info_label.text())
        finally:
            window.close()
            window.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
