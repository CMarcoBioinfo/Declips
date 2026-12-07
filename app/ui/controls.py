"""Widgets de sélection qui ne changent pas de valeur au défilement accidentel."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QSlider, QSpinBox


class NoWheelComboBox(QComboBox):
    """ComboBox whose selection does not change on incidental wheel input."""

    def wheelEvent(self, event):
        event.ignore()


class NoWheelSlider(QSlider):
    """Slider that ignores incidental wheel input."""

    def wheelEvent(self, event):
        event.ignore()


class WheelSlider(NoWheelSlider):
    """Slider whose value can be adjusted by one step with the mouse wheel."""

    def wheelEvent(self, event):
        delta = event.angleDelta().y() or event.angleDelta().x()
        if not delta:
            event.ignore()
            return
        direction = 1 if delta > 0 else -1
        self.setValue(self.value() + direction * self.singleStep())
        event.accept()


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
