"""Lance l'application Declic et affiche sa fenêtre principale."""

import os
import sys

from PySide6.QtCore import QTranslator
from PySide6.QtWidgets import QApplication

from app.ui.main_window import MainWindow


if sys.platform.startswith("linux"):
    os.environ.setdefault("QT_QPA_PLATFORMTHEME", "generic")

app = QApplication(sys.argv)
translator = QTranslator(app)
window = MainWindow(translator)

window.show()
sys.exit(app.exec())
