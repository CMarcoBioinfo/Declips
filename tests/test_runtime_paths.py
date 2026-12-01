"""Tests for resolving source-tree and bundled runtime files."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.utils.runtime_paths import executable_path, resource_path


class RuntimePathTests(unittest.TestCase):
    def test_resource_path_uses_pyinstaller_bundle_root(self):
        with patch.object(sys, "_MEIPASS", "/tmp/declips-bundle", create=True):
            self.assertEqual(
                resource_path("app", "translations", "app_fr.qm"),
                Path("/tmp/declips-bundle/app/translations/app_fr.qm"),
            )

    def test_executable_path_prefers_bundled_tool(self):
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory, "bin", "ffmpeg.exe")
            binary.parent.mkdir()
            binary.touch()
            with patch.object(sys, "_MEIPASS", directory, create=True), \
                    patch.object(sys, "platform", "win32"), \
                    patch("app.utils.runtime_paths.shutil.which", return_value="system-ffmpeg") as which:
                self.assertEqual(executable_path("ffmpeg"), str(binary))
                which.assert_not_called()

    def test_executable_path_falls_back_to_path(self):
        with patch.object(sys, "_MEIPASS", "/missing-bundle", create=True), \
                patch("app.utils.runtime_paths.shutil.which", return_value="system-ffmpeg") as which:
            self.assertEqual(executable_path("ffmpeg"), "system-ffmpeg")
            which.assert_called_once_with("ffmpeg")


if __name__ == "__main__":
    unittest.main()
