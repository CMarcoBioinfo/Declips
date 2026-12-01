"""Widgets de sélection qui ne changent pas de valeur au défilement accidentel."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QSpinBox


class NoWheelComboBox(QComboBox):
    """ComboBox whose selection does not change on incidental wheel input."""

    def wheelEvent(self, event):
        event.ignore()


class NoWheelSpinBox(QSpinBox):
    """SpinBox that ignores incidental wheel input and dialog-accepting Enter keys."""

    def wheelEvent(self, event):
        event.ignore()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.interpretText()
            event.accept()
            return
        super().keyPressEvent(event)
