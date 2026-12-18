"""Tests ciblés sur les chemins qui peuvent retenir des images vidéo en RAM."""

import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage, QMovie
from PySide6.QtWidgets import QApplication

from app.models.video_overlay import VideoOverlay
from app.ui.subtitle_dialog import SubtitleDialog
from app.ui.video_player import VideoDisplayWidget


class VideoMemoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_subtitle_editor_converts_each_video_frame_once_for_all_previews(self):
        image = QImage(1920, 1080, QImage.Format.Format_RGB32)
        frame = Mock()
        frame.isValid.return_value = True
        frame.toImage.return_value = image
        widgets = [Mock() for _ in range(3)]
        dialog = SimpleNamespace(
            video_widget=widgets[0],
            general_video_widget=widgets[1],
            source_video_widget=widgets[2],
        )

        SubtitleDialog._set_preview_frame(dialog, frame)

        frame.toImage.assert_called_once_with()
        for widget in widgets:
            widget.set_image.assert_called_once_with(image)

    def test_gif_overlay_uses_no_unbounded_frame_cache(self):
        widget = VideoDisplayWidget()
        cache_none = QMovie.CacheMode.CacheNone
        movie = Mock()
        movie.isValid.return_value = True
        qmovie_factory = Mock(return_value=movie)
        qmovie_factory.CacheMode = QMovie.CacheMode
        with patch("app.ui.video_player.QMovie", qmovie_factory):
            widget.set_overlay_images((VideoOverlay("animation.gif"),))

        movie.setCacheMode.assert_called_once_with(cache_none)
        self.assertEqual(widget.overlay_movies[0][1], movie)
        widget.set_overlay_images(())
        movie.stop.assert_called_once_with()
        self.app.processEvents()
        widget.close()


if __name__ == "__main__":
    unittest.main()
