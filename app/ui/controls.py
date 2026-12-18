"""Widgets de sélection qui ne changent pas de valeur au défilement accidentel."""

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import (
    QComboBox,
    QSlider,
    QSpinBox,
    QStyle,
    QStyledItemDelegate,
)


class ThemePopupItemDelegate(QStyledItemDelegate):
    """Peint le fond et le texte des menus déroulants depuis la palette courante."""

    def __init__(self, combo):
        super().__init__(combo)
        self.combo = combo

    def paint(self, painter, option, index):
        palette = self.combo.palette()
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        selected = (
            index.row() == self.combo.currentIndex()
            or bool(option.state & QStyle.StateFlag.State_Selected)
        )
        active = hovered or selected
        background = (
            palette.color(QPalette.ColorRole.Highlight)
            if active else palette.color(QPalette.ColorRole.Base)
        )
        foreground = (
            palette.color(QPalette.ColorRole.HighlightedText)
            if active else palette.color(QPalette.ColorRole.Text)
        )
        painter.save()
        painter.fillRect(option.rect, background)
        painter.setPen(foreground)
        painter.drawText(
            option.rect.adjusted(8, 0, -8, 0),
            int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
            index.data(Qt.ItemDataRole.DisplayRole) or "",
        )
        painter.restore()

    def sizeHint(self, option, index):
        hint = super().sizeHint(option, index)
        hint.setHeight(max(hint.height(), self.combo.fontMetrics().height() + 10))
        return hint


class NoWheelComboBox(QComboBox):
    """ComboBox with theme-painted popup rows and no incidental wheel selection."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._theme_popup_delegate = ThemePopupItemDelegate(self)
        self.setItemDelegate(self._theme_popup_delegate)
        self._configure_popup_view()

    def _configure_popup_view(self):
        view = self.view()
        view.setPalette(self.palette())
        view.viewport().setPalette(self.palette())
        view.setMouseTracking(True)
        view.viewport().setMouseTracking(True)
        view.setStyleSheet(
            "QAbstractItemView { background-color: palette(base); color: palette(text); "
            "selection-background-color: palette(highlight); "
            "selection-color: palette(highlighted-text); }"
        )

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.PaletteChange, QEvent.Type.ApplicationPaletteChange):
            self._configure_popup_view()
            if (
                not getattr(self, "_preserve_popup_delegate", False)
                and self.itemDelegate() is not self._theme_popup_delegate
            ):
                self.setItemDelegate(self._theme_popup_delegate)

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
