"""Disposition de sous-titres commune à l’aperçu Qt et aux fichiers ASS."""

import os
import threading

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QFontMetrics, QTextLayout, QTextOption
from PySide6.QtWidgets import QApplication


_qt_application = None
_qt_application_lock = threading.Lock()


def _ensure_gui_application():
    """Initialise Qt GUI avant d’utiliser le moteur de polices, si nécessaire."""
    global _qt_application
    application = QApplication.instance()
    if application is None:
        if threading.current_thread() is not threading.main_thread():
            raise RuntimeError(
                "Une QApplication doit être initialisée dans le thread principal "
                "avant le calcul des sous-titres en arrière-plan."
            )
        with _qt_application_lock:
            application = QApplication.instance()
            if application is None:
                if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
                    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
                _qt_application = QApplication([])
                application = _qt_application
    if not isinstance(application, QApplication):
        raise RuntimeError(
            "Le calcul du texte des sous-titres nécessite une QApplication, "
            "pas seulement une QCoreApplication ou QGuiApplication."
        )


def layout_subtitle(text, font, width, max_height):
    """Renvoie le texte replié et la police réduite pour tenir dans la zone."""
    _ensure_gui_application()
    width = max(1, int(width))
    max_height = max(1, int(max_height))
    font = QFont(font)
    flags = (int(Qt.TextFlag.TextWordWrap) | int(Qt.TextFlag.TextWrapAnywhere) |
             int(Qt.AlignmentFlag.AlignHCenter) | int(Qt.AlignmentFlag.AlignTop))

    while True:
        wrapped_lines = []
        for paragraph in str(text).replace("\r\n", "\n").replace("\r", "\n").split("\n"):
            if not paragraph:
                wrapped_lines.append("")
                continue
            layout = QTextLayout(paragraph, font)
            option = QTextOption()
            option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
            layout.setTextOption(option)
            layout.beginLayout()
            while True:
                line = layout.createLine()
                if not line.isValid():
                    break
                line.setLineWidth(width)
                wrapped_lines.append(paragraph[line.textStart():line.textStart() + line.textLength()])
            layout.endLayout()

        rendered_text = "\n".join(wrapped_lines)
        bounds = QFontMetrics(font).boundingRect(0, 0, width, max_height, flags, rendered_text)
        if bounds.height() <= max_height or font.pixelSize() <= 1:
            return rendered_text, font.pixelSize(), bounds.height()
        font.setPixelSize(max(1, font.pixelSize() - 1))
