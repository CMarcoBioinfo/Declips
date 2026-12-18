"""Tests du service et du dialogue de téléchargement Twitch."""

import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QStandardPaths
from PySide6.QtWidgets import QApplication

from app.services.twitch_download import download_vod, list_vods, normalize_channel
from app.ui.twitch_download_dialog import TwitchDownloadDialog


class TwitchChannelParsingTests(unittest.TestCase):
    def test_accepts_login_and_channel_urls(self):
        for value, expected in (
            ("asghans", "asghans"),
            (" https://www.twitch.tv/asghans ", "asghans"),
            ("twitch.tv/asghans", "asghans"),
            ("https://twitch.tv/asghans/videos", "asghans"),
            ("https://www.twitch.tv/asghans?ref=declic", "asghans"),
        ):
            with self.subTest(value=value):
                self.assertEqual(normalize_channel(value), expected)

    def test_rejects_invalid_or_non_channel_urls(self):
        for value in ("", "https://example.com/asghans", "https://twitch.tv/videos/123",
                      "asghans/videos/123", "bad name"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                normalize_channel(value)


class FakeYoutubeDL:
    instances = []

    def __init__(self, options):
        self.options = options
        self.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def extract_info(self, url, download=False):
        self.url, self.download = url, download
        if download:
            hook = self.options["progress_hooks"][0]
            hook({"status": "downloading", "downloaded_bytes": 50,
                  "total_bytes": 100, "info_dict": {"title": "Test VOD"}})
            hook({"status": "finished", "filename": "/tmp/Test VOD [123].mp4"})
            self.options["postprocessor_hooks"][0](
                {"info_dict": {"filepath": "/tmp/Test VOD [123].mp4"}}
            )
            return {"filepath": "/tmp/Test VOD [123].mp4"}
        return {"entries": [
            {"id": "v123", "title": "Latest stream", "duration": 120, "timestamp": 1},
            None,
            {"id": "not-a-vod", "title": "Invalid"},
            {"id": "v456"},
        ]}

    def prepare_filename(self, info):
        return info.get("filepath", "")


class TwitchDownloadServiceTests(unittest.TestCase):
    def setUp(self):
        FakeYoutubeDL.instances.clear()
        self.ytdlp = types.SimpleNamespace(YoutubeDL=FakeYoutubeDL)
        self.modules = patch.dict(sys.modules, {"yt_dlp": self.ytdlp})
        self.modules.start()
        self.addCleanup(self.modules.stop)

    def test_lists_only_vod_entries_with_ids(self):
        vods = list_vods("https://www.twitch.tv/asghans")
        self.assertEqual([vod["id"] for vod in vods], ["123", "456"])
        self.assertEqual(vods[0]["url"], "https://www.twitch.tv/videos/123")
        self.assertEqual(vods[0]["title"], "Latest stream")
        self.assertEqual(FakeYoutubeDL.instances[-1].url,
                         "https://www.twitch.tv/asghans/videos")
        self.assertFalse(FakeYoutubeDL.instances[-1].download)

    def test_download_reports_progress_and_returns_completed_path(self):
        progress = []
        with tempfile.TemporaryDirectory() as destination, patch(
            "app.services.twitch_download.executable_path", return_value="/bundle/bin/ffmpeg.exe"
        ):
            result = download_vod(
                {"id": "123", "title": "Test VOD"}, destination,
                progress_hook=progress.append,
            )
        self.assertEqual(result, "/tmp/Test VOD [123].mp4")
        self.assertEqual(len(progress), 2)
        options = FakeYoutubeDL.instances[-1].options
        self.assertIn("[%(id)s]", options["outtmpl"])
        self.assertEqual(options["ffmpeg_location"], "/bundle/bin/ffmpeg.exe")
        self.assertTrue(FakeYoutubeDL.instances[-1].download)

    def test_download_rejects_invalid_vod_id(self):
        with self.assertRaises(ValueError):
            download_vod({"id": "../secret"}, tempfile.gettempdir())


class TwitchDownloadDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_default_folder_is_downloads_and_vod_selection_is_displayed(self):
        dialog = TwitchDownloadDialog()
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(
            dialog.default_folder,
            QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)
            or str(Path.home() / "Downloads"),
        )
        dialog._worker_succeeded((
            {"id": "123", "title": "Stream", "duration": 90, "timestamp": 1},
        ))
        self.assertEqual(dialog.vod_combo.count(), 1)
        self.assertIn("Stream", dialog.vod_combo.itemText(0))
        self.assertTrue(dialog.download_button.isEnabled())
        self.assertEqual(dialog.vod_combo.currentData(), "123")

    def test_dialog_labels_are_translated_into_french(self):
        from PySide6.QtCore import QTranslator

        translator = QTranslator(self.app)
        translations = Path(__file__).parents[1] / "app" / "translations" / "app_fr.qm"
        self.assertTrue(translator.load(str(translations)))
        self.app.installTranslator(translator)
        try:
            dialog = TwitchDownloadDialog()
            self.assertEqual(dialog.windowTitle(), "Télécharger une VOD Twitch")
            self.assertEqual(dialog.channel_label.text(), "Nom ou URL de la chaîne Twitch")
            self.assertEqual(dialog.search_button.text(), "Rechercher des VOD")
            self.assertEqual(dialog.folder_label.text(), "Dossier de téléchargement")
            self.assertEqual(dialog.download_button.text(), "Télécharger")
            self.assertEqual(dialog.cancel_button.text(), "Annuler")
            dialog.close()
        finally:
            self.app.removeTranslator(translator)



if __name__ == "__main__":
    unittest.main()
