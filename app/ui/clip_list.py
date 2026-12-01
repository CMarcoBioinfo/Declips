"""Liste des clips préparés à partir d'une vidéo source."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.models.clip import Clip
from app.utils import format_milliseconds


class ClipList(QWidget):
    """Affiche les segments mémorisés sans piloter le lecteur source."""

    editRequested = Signal(object)
    saveRequested = Signal()
    cancelEditRequested = Signal()
    previewRequested = Signal(object)
    removeRequested = Signal(object)
    generateSubtitlesRequested = Signal(object)
    editSubtitlesRequested = Signal(object)
    editGeneralRequested = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.title_text = "Clips"
        self.edit_text = "Edit clip"
        self.save_text = "Save changes"
        self.cancel_text = "Cancel editing"
        self.preview_text = "Preview clip"
        self.remove_text = "Remove clip"
        self.generate_subtitles_text = "Generate subtitles"
        self.edit_subtitles_text = "Edit subtitles"
        self.edit_general_text = "Edit general settings"
        self.is_editing = False
        self.edit_valid = False
        self.empty_text = "No clips"
        self.clip_label = "Clip"
        self.has_video = False
        self.transcription_busy = False

        layout = QVBoxLayout(self)
        self.title_label = QLabel(self.title_text, self)
        self.empty_label = QLabel(self.empty_text, self)
        self.items = QListWidget(self)
        self.items.setObjectName("clipListItems")
        self.items.currentItemChanged.connect(self._selection_changed)
        layout.addWidget(self.title_label)
        layout.addWidget(self.empty_label)
        layout.addWidget(self.items)

        self.clip_actions_group = QGroupBox(self)
        clip_actions = QHBoxLayout(self.clip_actions_group)
        self.edit_button = QPushButton(self.edit_text, self.clip_actions_group)
        self.save_button = QPushButton(self.save_text, self.clip_actions_group)
        self.cancel_button = QPushButton(self.cancel_text, self.clip_actions_group)
        self.preview_button = QPushButton(self.preview_text, self.clip_actions_group)
        self.remove_button = QPushButton(self.remove_text, self.clip_actions_group)
        self.edit_general_button = QPushButton(self.edit_general_text, self.clip_actions_group)
        for button in (self.edit_button, self.save_button, self.cancel_button,
                       self.preview_button, self.remove_button, self.edit_general_button):
            clip_actions.addWidget(button)
        self.save_button.hide()
        self.cancel_button.hide()
        layout.addWidget(self.clip_actions_group)

        self.subtitle_actions_group = QGroupBox(self)
        subtitle_actions = QHBoxLayout(self.subtitle_actions_group)
        self.generate_subtitles_button = QPushButton(
            self.generate_subtitles_text, self.subtitle_actions_group
        )
        self.edit_subtitles_button = QPushButton(
            self.edit_subtitles_text, self.subtitle_actions_group
        )
        subtitle_actions.addWidget(self.generate_subtitles_button)
        subtitle_actions.addWidget(self.edit_subtitles_button)
        layout.addWidget(self.subtitle_actions_group)

        self.edit_button.clicked.connect(self._request_edit)
        self.save_button.clicked.connect(self.saveRequested.emit)
        self.cancel_button.clicked.connect(self.cancelEditRequested.emit)
        self.preview_button.clicked.connect(self._request_preview)
        self.remove_button.clicked.connect(self._request_remove)
        self.generate_subtitles_button.clicked.connect(self._request_generate_subtitles)
        self.edit_subtitles_button.clicked.connect(self._request_edit_subtitles)
        self.edit_general_button.clicked.connect(self._request_edit_general)
        self.update_buttons()

    @property
    def count(self):
        """Nombre de segments conservés dans la liste."""
        return self.items.count()

    def clips(self):
        """Retourne les clips dans l'ordre d'affichage."""
        return [
            self.items.item(i).data(Qt.ItemDataRole.UserRole)
            for i in range(self.items.count())
        ]

    def add_clip(self, clip):
        """Ajoute un clip et le sélectionne sans toucher au lecteur source."""
        item = QListWidgetItem(self._item_text(clip))
        item.setData(Qt.ItemDataRole.UserRole, clip)
        self.items.addItem(item)
        self.items.setCurrentItem(item)
        self.update_buttons()

    def remove_clip(self, clip):
        """Retire le clip demandé si la liste le contient encore."""
        for index in range(self.items.count()):
            item = self.items.item(index)
            if item.data(Qt.ItemDataRole.UserRole) == clip:
                self.items.takeItem(index)
                break
        self.update_buttons()

    def replace_clip(self, old_clip, new_clip):
        """Met à jour un clip existant sans perdre sa sélection."""
        for index in range(self.items.count()):
            item = self.items.item(index)
            if item.data(Qt.ItemDataRole.UserRole) == old_clip:
                item.setData(Qt.ItemDataRole.UserRole, new_clip)
                item.setText(self._item_text(new_clip))
                self.items.setCurrentItem(item)
                break
        self.update_buttons()

    def select_clip(self, clip):
        """Sélectionne le clip demandé dans la liste."""
        for index in range(self.items.count()):
            item = self.items.item(index)
            if item.data(Qt.ItemDataRole.UserRole) == clip:
                self.items.setCurrentItem(item)
                return

    def clear(self):
        """Efface tous les clips lors du changement de vidéo."""
        self.items.clear()
        self.update_buttons()

    def set_texts(self, title, clip_label, edit, save, cancel, preview, remove, empty,
                  clip_actions=None, subtitle_actions=None):
        """Actualise les libellés de la liste selon la langue de l'interface."""
        self.title_text = title
        self.edit_text = edit
        self.save_text = save
        self.cancel_text = cancel
        self.preview_text = preview
        self.remove_text = remove
        self.empty_text = empty
        self.clip_label = clip_label
        self.title_label.setText(title)
        self.empty_label.setText(empty)
        if clip_actions is not None:
            self.clip_actions_group.setTitle(clip_actions)
        if subtitle_actions is not None:
            self.subtitle_actions_group.setTitle(subtitle_actions)
        self.edit_button.setText(edit)
        self.save_button.setText(save)
        self.cancel_button.setText(cancel)
        self.preview_button.setText(preview)
        self.remove_button.setText(remove)
        self._refresh_items()
        self.update_buttons()

    def update_buttons(self):
        """Active les actions pertinentes selon la sélection et le mode d'édition."""
        selected = self.items.currentItem() is not None
        self.empty_label.setVisible(self.items.count() == 0)
        self.edit_button.setEnabled(selected and self.has_video and not self.is_editing)
        self.save_button.setEnabled(self.is_editing and self.edit_valid)
        self.cancel_button.setEnabled(self.is_editing)
        self.preview_button.setEnabled(selected and self.has_video and not self.is_editing)
        self.remove_button.setEnabled(selected and not self.is_editing)
        actions_enabled = selected and self.has_video and not self.is_editing and not self.transcription_busy
        self.generate_subtitles_button.setEnabled(actions_enabled)
        self.edit_subtitles_button.setEnabled(actions_enabled)
        self.edit_general_button.setEnabled(selected and self.has_video and not self.is_editing)
        self.edit_button.setVisible(not self.is_editing)
        self.save_button.setVisible(self.is_editing)
        self.cancel_button.setVisible(self.is_editing)

    def set_editing(self, editing, valid=False):
        self.is_editing = bool(editing)
        self.edit_valid = bool(valid) and self.is_editing
        self.update_buttons()

    def set_edit_valid(self, valid):
        self.edit_valid = bool(valid) and self.is_editing
        self.update_buttons()

    def set_video_available(self, available):
        self.has_video = bool(available)
        self.update_buttons()

    def set_transcription_busy(self, busy):
        self.transcription_busy = bool(busy)
        self.update_buttons()

    def _selection_changed(self, current, previous):
        self.update_buttons()

    def _refresh_items(self):
        for index in range(self.items.count()):
            item = self.items.item(index)
            clip = item.data(Qt.ItemDataRole.UserRole)
            item.setText(self._item_text(clip))

    def _item_text(self, clip):
        return (
            f"{self.clip_label} {clip.number}: "
            f"{format_milliseconds(clip.start_ms)} – {format_milliseconds(clip.end_ms)}"
        )

    def _request_edit(self):
        item = self.items.currentItem()
        if item is not None:
            self.editRequested.emit(item.data(Qt.ItemDataRole.UserRole))

    def _request_preview(self):
        item = self.items.currentItem()
        if item is not None:
            self.previewRequested.emit(item.data(Qt.ItemDataRole.UserRole))

    def _request_remove(self):
        item = self.items.currentItem()
        if item is not None:
            self.removeRequested.emit(item.data(Qt.ItemDataRole.UserRole))

    def _request_generate_subtitles(self):
        item = self.items.currentItem()
        if item is not None:
            self.generateSubtitlesRequested.emit(item.data(Qt.ItemDataRole.UserRole))

    def _request_edit_subtitles(self):
        item = self.items.currentItem()
        if item is not None:
            self.editSubtitlesRequested.emit(item.data(Qt.ItemDataRole.UserRole))

    def _request_edit_general(self):
        item = self.items.currentItem()
        if item is not None:
            self.editGeneralRequested.emit(item.data(Qt.ItemDataRole.UserRole))

