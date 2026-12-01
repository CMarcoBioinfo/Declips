"""Lance l'application Declic et affiche sa fenêtre principale."""

import os
import sys

from PySide6.QtCore import QTranslator
from PySide6.QtWidgets import QApplication

from app.ui.main_window import MainWindow


def main():
    """Configure Qt et lance la fenêtre principale de Declic."""
    if sys.platform.startswith("linux"):
        os.environ.setdefault("QT_QPA_PLATFORMTHEME", "generic")

    app = QApplication(sys.argv)
    app.setOrganizationName("Declic")
    app.setApplicationName("Declic")
    app.setApplicationDisplayName("Declips")
    translator = QTranslator(app)
    window = MainWindow(translator)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
