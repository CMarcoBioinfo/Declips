"""Tests du point d'entrée de l'application."""

import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import main


class MainEntryPointTests(unittest.TestCase):
    @patch("main.MainWindow")
    @patch("main.QTranslator")
    @patch("main.QApplication")
    def test_main_configures_and_runs_the_application(self, application_class, translator_class, window_class):
        application = application_class.return_value
        application.exec.return_value = 7
        translator = translator_class.return_value
        window = window_class.return_value

        with patch.object(main.sys, "argv", ["main.py"]):
            result = main.main()

        application_class.assert_called_once_with(["main.py"])
        application.setOrganizationName.assert_called_once_with("Declic")
        application.setApplicationName.assert_called_once_with("Declic")
        application.setApplicationDisplayName.assert_called_once_with("Declips")
        translator_class.assert_called_once_with(application)
        window_class.assert_called_once_with(translator)
        window.show.assert_called_once_with()
        self.assertEqual(result, 7)
        application.exec.assert_called_once_with()

    def test_import_does_not_create_a_qt_application(self):
        environment = os.environ.copy()
        environment["QT_QPA_PLATFORM"] = "offscreen"
        subprocess.run(
            [
                sys.executable,
                "-c",
                "import main; from PySide6.QtWidgets import QApplication; "
                "assert QApplication.instance() is None",
            ],
            check=True,
            cwd=Path(__file__).resolve().parents[1],
            env=environment,
        )


if __name__ == "__main__":
    unittest.main()
