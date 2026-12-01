"""Édition manuelle des textes et des horaires de sous-titres."""

import json
import re

from PySide6.QtCore import QSettings, Qt, QUrl
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QComboBox,
    QSlider,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QInputDialog,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from app.models.clip import Clip
from app.models.subtitle import Subtitle
from app.models.video_composition import VideoComposition
from app.ui.controls import NoWheelComboBox, NoWheelSpinBox
from app.ui.video_player import VideoDisplayWidget
from app.ui.video_timeline import VideoTimeline


_POSITION_PRESETS = (
    ("Top left", 0.12, 0.12),
    ("Top center", 0.5, 0.12),
    ("Top right", 0.88, 0.12),
    ("Center left", 0.12, 0.5),
    ("Center", 0.5, 0.5),
    ("Center right", 0.88, 0.5),
    ("Bottom left", 0.12, 0.88),
    ("Bottom center", 0.5, 0.88),
    ("Bottom right", 0.88, 0.88),
)

_COMPOSITION_PRESETS = (
    ("Portrait — blurred", "portrait", "blur", 1.0, 0.5, 0.5, 0.0),
    ("Portrait — black background", "portrait", "solid", 1.0, 0.5, 0.5, 0.0),
    ("Portrait — fill frame", "portrait", "crop", 1.0, 0.5, 0.5, 0.0),
    ("Landscape — blurred", "landscape", "blur", 1.0, 0.5, 0.5, 0.0),
    ("Landscape — fill frame", "landscape", "crop", 1.0, 0.5, 0.5, 0.0),
)


def _format_time(milliseconds):
    seconds, milliseconds = divmod(milliseconds, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02}.{milliseconds:03}"


def _parse_time(value):
    value = value.strip()
    if not re.fullmatch(r"\d{2,}:\d{2}:\d{2}\.\d{3}", value):
        raise ValueError("Utilisez le format HH:MM:SS.mmm pour les temps.")
    hours, minutes, seconds = value.split(":")
    seconds, milliseconds = seconds.split(".", 1)
    milliseconds = int(milliseconds)
    if int(minutes) > 59 or int(seconds) > 59:
        raise ValueError("Les minutes et secondes doivent être comprises entre 00 et 59.")
    return ((int(hours) * 60 + int(minutes)) * 60 + int(seconds)) * 1000 + milliseconds


class SubtitleDialog(QDialog):
    """Éditeur visuel des sous-titres d'un clip."""

    def __init__(self, subtitles=(), parent=None, source=None, clip=None, initial_tab=0):
        super().__init__(parent)
        self.subtitles = tuple(subtitles)
        self.source = source
        self.clip = clip
        self.settings = getattr(parent, "settings", None) or QSettings()
        self.default_font_size = self.settings.value("subtitles/font_size", 30, type=int)
        self.default_position = self.settings.value("subtitles/position", "bottom", type=str)
        layout = QVBoxLayout(self)
        self.tabs = QTabWidget(self)
        self.subtitles_page = QWidget(self.tabs)
        self.general_page = QWidget(self.tabs)
        self.subtitles_layout = QVBoxLayout(self.subtitles_page)
        self.general_layout = QVBoxLayout(self.general_page)
        self.tabs.addTab(self.subtitles_page, self.tr("Subtitles"))
        self.tabs.addTab(self.general_page, self.tr("General"))
        layout.addWidget(self.tabs, 1)
        self.tabs.setCurrentIndex(max(0, min(initial_tab, self.tabs.count() - 1)))
        self.video_widget = VideoDisplayWidget(self.subtitles_page, minimum_size=(640, 360))
        self.general_video_widget = VideoDisplayWidget(self.general_page, minimum_size=(0, 0))
        self.player = QMediaPlayer(self)
        self.audio_output = QAudioOutput(self)
        self.video_sink = QVideoSink(self)
        self.player.setAudioOutput(self.audio_output)
        self.player.setVideoSink(self.video_sink)
        self.video_sink.videoFrameChanged.connect(self.video_widget.set_frame)
        self.video_sink.videoFrameChanged.connect(self.general_video_widget.set_frame)
        self.player.positionChanged.connect(self._update_preview_subtitle)
        self.video_widget.clicked.connect(self._toggle_preview)
        self.general_video_widget.clicked.connect(self._toggle_preview)
        self.video_widget.subtitleSelected.connect(self._select_subtitle_row)
        self.general_video_widget.subtitleSelected.connect(self._select_subtitle_row)
        self.player.seekableChanged.connect(self._seek_preview_to_clip)
        self.player.mediaStatusChanged.connect(self._preview_media_status_changed)
        self._preview_seek_pending = False
        self._preview_media_loaded = False
        self.player.positionChanged.connect(self._update_preview_timelines)
        self.player.durationChanged.connect(self._update_preview_timeline_duration)
        self.preview_status = QLabel(self.tr("Clip preview"), self.subtitles_page)
        self.preview_button = QPushButton(self.tr("Play preview"), self.subtitles_page)
        self.preview_button.clicked.connect(self._toggle_preview)
        self.subtitle_timeline = VideoTimeline(self.subtitles_page)
        self.subtitle_timeline.set_marker_texts(
            self.tr("Clip start"), self.tr("Clip end"),
            self.tr("Clip start"), self.tr("Clip end"),
        )
        self.subtitle_timeline.set_seek_texts(
            self.tr("Jump:"), self.tr("Seek backward"), self.tr("Seek forward")
        )
        self.subtitle_timeline.timeline_slider.sliderPressed.connect(self.player.pause)
        self.subtitle_timeline.jump_seconds_combo.currentIndexChanged.connect(
            self._sync_preview_timeline_jump
        )
        self.subtitle_timeline.start_marker_button.hide()
        self.subtitle_timeline.start_marker_label.hide()
        self.subtitle_timeline.end_marker_button.hide()
        self.subtitle_timeline.end_marker_label.hide()
        self.subtitle_timeline.seekRequested.connect(self._seek_preview_position)
        self.subtitle_timeline.backward_button.clicked.connect(
            lambda: self._seek_preview_by_seconds(-1)
        )
        self.subtitle_timeline.forward_button.clicked.connect(
            lambda: self._seek_preview_by_seconds(1)
        )
        self.general_preview_status = QLabel(self.tr("Clip preview"), self.general_page)
        self.general_preview_button = QPushButton(self.tr("Play preview"), self.general_page)
        self.general_preview_button.clicked.connect(self._toggle_preview)
        self.general_timeline = VideoTimeline(self.general_page)
        self.general_timeline.set_marker_texts(
            self.tr("Clip start"), self.tr("Clip end"),
            self.tr("Clip start"), self.tr("Clip end"),
        )
        self.general_timeline.set_seek_texts(
            self.tr("Jump:"), self.tr("Seek backward"), self.tr("Seek forward")
        )
        self.general_timeline.timeline_slider.sliderPressed.connect(self.player.pause)
        self.general_timeline.jump_seconds_combo.currentIndexChanged.connect(
            self._sync_preview_timeline_jump
        )
        self.general_timeline.start_marker_button.hide()
        self.general_timeline.start_marker_label.hide()
        self.general_timeline.end_marker_button.hide()
        self.general_timeline.end_marker_label.hide()
        self.general_timeline.seekRequested.connect(self._seek_preview_position)
        self.general_timeline.backward_button.clicked.connect(
            lambda: self._seek_preview_by_seconds(-1)
        )
        self.general_timeline.forward_button.clicked.connect(
            lambda: self._seek_preview_by_seconds(1)
        )
        self.player.durationChanged.connect(self._update_preview_timeline_duration)
        duration = clip.duration_ms if clip else 0
        self.subtitle_timeline.set_duration(duration)
        self.general_timeline.set_duration(duration)
        self.subtitle_timeline.backward_button.clicked.connect(
            lambda: self._seek_preview_by_seconds(-1)
        )
        self.subtitle_timeline.forward_button.clicked.connect(
            lambda: self._seek_preview_by_seconds(1)
        )
        self.general_timeline.backward_button.clicked.connect(
            lambda: self._seek_preview_by_seconds(-1)
        )
        self.general_timeline.forward_button.clicked.connect(
            lambda: self._seek_preview_by_seconds(1)
        )
        general_preview_controls = QHBoxLayout()
        general_preview_controls.addWidget(self.general_preview_status, 1)
        general_preview_controls.addWidget(self.general_preview_button)
        self.general_layout.addLayout(general_preview_controls)
        self.general_layout.addWidget(self.general_timeline)
        self.general_layout.addWidget(self.general_video_widget, 1)
        preview_controls = QHBoxLayout()
        preview_controls.addWidget(self.preview_status, 1)
        preview_controls.addWidget(self.preview_button)
        self.subtitles_layout.addLayout(preview_controls)
        self.subtitles_layout.addWidget(self.subtitle_timeline)
        self.orientation_combo = NoWheelComboBox(self)
        self.orientation_combo.addItem(self.tr("Portrait (vertical)"), "portrait")
        self.orientation_combo.addItem(self.tr("Landscape (horizontal)"), "landscape")
        self.composition_mode = NoWheelComboBox(self)
        self.composition_mode.addItem(self.tr("Blurred background"), "blur")
        self.composition_mode.addItem(self.tr("Solid black background"), "solid")
        self.composition_mode.addItem(self.tr("Fill frame (crop)"), "crop")
        self.zoom_slider = QSlider(Qt.Orientation.Horizontal, self)
        self.zoom_slider.setRange(100, 300)
        self.center_x_slider = QSlider(Qt.Orientation.Horizontal, self)
        self.center_x_slider.setRange(0, 100)
        self.center_y_slider = QSlider(Qt.Orientation.Horizontal, self)
        self.center_y_slider.setRange(0, 100)
        self.band_slider = QSlider(Qt.Orientation.Horizontal, self)
        self.band_slider.setRange(0, 45)
        self.subtitle_x_slider = QSlider(Qt.Orientation.Horizontal, self)
        self.subtitle_x_slider.setRange(0, 100)
        self.subtitle_y_slider = QSlider(Qt.Orientation.Horizontal, self)
        self.subtitle_y_slider.setRange(0, 100)
        self._composition_controls = (
            (self.tr("Video orientation"), self.orientation_combo),
            (self.tr("Frame fill"), self.composition_mode),
            (self.tr("Zoom"), self.zoom_slider),
            (self.tr("Horizontal framing"), self.center_x_slider),
            (self.tr("Vertical framing"), self.center_y_slider),
            (self.tr("Band height"), self.band_slider),
        )
        for label_text, control in self._composition_controls:
            row = QHBoxLayout()
            row.addWidget(QLabel(label_text, self.general_page))
            row.addWidget(control, 1)
            self.general_layout.addLayout(row)
        self.composition_preset_combo = NoWheelComboBox(self.general_page)
        self.save_composition_preset_button = QPushButton(
            self.tr("Save configuration"), self.general_page
        )
        self.delete_composition_preset_button = QPushButton(
            self.tr("Delete saved configuration"), self.general_page
        )
        composition_preset_row = QHBoxLayout()
        composition_preset_row.addWidget(QLabel(self.tr("Configuration preset"), self.general_page))
        composition_preset_row.addWidget(self.composition_preset_combo, 1)
        composition_preset_row.addWidget(self.save_composition_preset_button)
        composition_preset_row.addWidget(self.delete_composition_preset_button)
        self.general_layout.addLayout(composition_preset_row)
        self._populate_composition_presets()
        self.composition_preset_combo.activated.connect(self._apply_composition_preset)
        self.composition_preset_combo.currentIndexChanged.connect(
            self._update_composition_preset_buttons
        )
        self.save_composition_preset_button.clicked.connect(self._save_composition_preset)
        self.delete_composition_preset_button.clicked.connect(self._delete_composition_preset)

        self.position_preset_combo = NoWheelComboBox(self.subtitles_page)
        self.save_position_preset_button = QPushButton(
            self.tr("Save text position"), self.subtitles_page
        )
        self.delete_position_preset_button = QPushButton(
            self.tr("Delete saved position"), self.subtitles_page
        )
        self.position_preset_combo.currentIndexChanged.connect(self._update_position_preset_buttons)
        self.save_position_preset_button.clicked.connect(self._save_position_preset)
        self.delete_position_preset_button.clicked.connect(self._delete_position_preset)
        self._populate_position_presets()
        self._subtitle_position_controls = (
            (self.tr("Position preset"), self.position_preset_combo),
            (self.tr("Position X (select a row or drag its text)"), self.subtitle_x_slider),
            (self.tr("Position Y (select a row or drag its text)"), self.subtitle_y_slider),
        )
        for label_text, control in self._subtitle_position_controls:
            row = QHBoxLayout()
            row.addWidget(QLabel(label_text, self.subtitles_page))
            row.addWidget(control, 1)
            if control is self.position_preset_combo:
                row.addWidget(self.save_position_preset_button)
                row.addWidget(self.delete_position_preset_button)
            self.subtitles_layout.addLayout(row)
        self.orientation_combo.currentIndexChanged.connect(self._load_composition)
        for control in (self.composition_mode, self.zoom_slider, self.center_x_slider,
                        self.center_y_slider, self.band_slider):
            signal = control.currentIndexChanged if isinstance(control, QComboBox) else control.valueChanged
            signal.connect(self._composition_changed)
        self.video_widget.subtitlePositionChanged.connect(self._subtitle_dragged)
        self.general_video_widget.subtitlePositionChanged.connect(self._subtitle_dragged)
        self.table = QTableWidget(0, 4, self.subtitles_page)
        self.table.setHorizontalHeaderLabels((
            self.tr("Start (HH:MM:SS.mmm)"), self.tr("End (HH:MM:SS.mmm)"),
            self.tr("Subtitle text"), self.tr("Size"),
        ))
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.itemChanged.connect(self._refresh_preview)
        self.table.currentCellChanged.connect(self._table_selection_changed)
        self.subtitle_x_slider.valueChanged.connect(self._subtitle_position_changed)
        self.subtitle_y_slider.valueChanged.connect(self._subtitle_position_changed)
        self.position_preset_combo.currentIndexChanged.connect(self._position_preset_changed)
        self.editor_splitter = QSplitter(Qt.Orientation.Vertical, self.subtitles_page)
        self.editor_splitter.addWidget(self.video_widget)
        self.editor_splitter.addWidget(self.table)
        self.editor_splitter.setStretchFactor(0, 3)
        self.editor_splitter.setStretchFactor(1, 2)
        self.subtitles_layout.addWidget(self.editor_splitter, 1)
        buttons = QHBoxLayout()
        self.add_button = QPushButton(self.tr("Add subtitle"), self.subtitles_page)
        self.remove_button = QPushButton(self.tr("Remove selected"), self.subtitles_page)
        buttons.addWidget(self.add_button)
        buttons.addWidget(self.remove_button)
        buttons.addStretch(1)
        self.subtitles_layout.addLayout(buttons)
        global_size_row = QHBoxLayout()
        self.global_size_label = QLabel(self.tr("Apply size to all subtitles"), self.subtitles_page)
        self.global_size_spin = NoWheelSpinBox(self.subtitles_page)
        self.global_size_spin.setRange(12, 96)
        self.global_size_spin.setValue(self.default_font_size)
        self.apply_global_size_button = QPushButton(self.tr("Apply to all"), self.subtitles_page)
        global_size_row.addWidget(self.global_size_label)
        global_size_row.addWidget(self.global_size_spin)
        global_size_row.addWidget(self.apply_global_size_button)
        self.subtitles_layout.addLayout(global_size_row)
        self.button_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, parent=self)
        self.button_box.button(QDialogButtonBox.StandardButton.Ok).setText(self.tr("Save subtitles"))
        self.button_box.button(QDialogButtonBox.StandardButton.Cancel).setText(self.tr("Cancel"))
        layout.addWidget(self.button_box)
        self.add_button.clicked.connect(self.add_subtitle)
        self.remove_button.clicked.connect(self.remove_selected)
        self.apply_global_size_button.clicked.connect(self.apply_size_to_all)
        self.button_box.accepted.connect(self._accept_if_valid)
        self.button_box.rejected.connect(self.reject)
        self._composition_guard = False
        self._position_controls_guard = True
        self.default_x = getattr(clip, "subtitle_x", 0.5)
        self.default_y = getattr(clip, "subtitle_y", 0.88)
        self.initial_default_x = self.default_x
        self.initial_default_y = self.default_y
        self.subtitle_x_slider.setValue(round(self.default_x * 100))
        self.subtitle_y_slider.setValue(round(self.default_y * 100))
        self._position_controls_guard = False
        self.video_widget.common_subtitle_x = self.default_x
        self.video_widget.common_subtitle_y = self.default_y
        self.video_widget.set_composition(getattr(clip, "portrait_composition", None), "portrait")
        self.general_video_widget.set_composition(getattr(clip, "portrait_composition", None), "portrait")
        self._subtitle_custom_positions = []
        self._subtitle_positions = []
        self._default_position_changed = False
        self._position_controls_guard = True
        initial_subtitles = self.subtitles
        self.subtitles = ()
        for subtitle in initial_subtitles:
            self._append(subtitle.start_ms, subtitle.end_ms, subtitle.text,
                         subtitle.font_size or getattr(clip, "subtitle_font_size", self.default_font_size),
                         subtitle.position or getattr(clip, "subtitle_position", self.default_position),
                         subtitle.position_x, subtitle.position_y)
        self._composition_guard = True
        self._position_controls_guard = True
        self.position_preset_combo.setCurrentIndex(self._nearest_position_preset(self.default_x, self.default_y))
        self._position_controls_guard = False
        self._load_composition()
        self.table.setCurrentCell(-1, -1)
        self._position_controls_guard = False
        self._refresh_preview()
        self.setWindowTitle(self.tr("Subtitle editor"))
        self.resize(1000, 850)
        if source:
            self._preview_seek_pending = True
            self.player.setSource(QUrl.fromLocalFile(str(source)))
            self.player.pause()

    def _read_saved_presets(self, key):
        try:
            values = json.loads(self.settings.value(key, "[]", type=str))
        except (TypeError, ValueError):
            return []
        return values if isinstance(values, list) else []

    def _populate_composition_presets(self):
        self.composition_preset_combo.clear()
        self.composition_preset_combo.addItem(self.tr("Choose a configuration…"), None)
        for label, orientation, mode, zoom, center_x, center_y, band in _COMPOSITION_PRESETS:
            self.composition_preset_combo.addItem(self.tr(label), {
                "orientation": orientation, "mode": mode, "zoom": zoom,
                "center_x": center_x, "center_y": center_y, "band_height": band,
                "builtin": True,
            })
        for preset in self._read_saved_presets("subtitles/composition_presets"):
            try:
                self.composition_preset_combo.addItem(preset["name"], {
                **preset["values"], "builtin": False
            })
            except (KeyError, TypeError):
                continue
        custom_values = self.composition_preset_combo.currentData()
        self.delete_composition_preset_button.setEnabled(
            isinstance(custom_values, dict) and not custom_values.get("builtin")
        )

    def _update_composition_preset_buttons(self, *_args):
        values = self.composition_preset_combo.currentData()
        self.delete_composition_preset_button.setEnabled(
            isinstance(values, dict) and not values.get("builtin")
        )

    def _apply_composition_preset(self, index):
        values = self.composition_preset_combo.itemData(index)
        if not isinstance(values, dict):
            return
        try:
            composition = VideoComposition(
                values["mode"], float(values["zoom"]), float(values["center_x"]),
                float(values["center_y"]), float(values["band_height"]),
            )
            orientation = values["orientation"]
            if orientation not in ("portrait", "landscape"):
                return
        except (KeyError, TypeError, ValueError):
            return
        self._composition_guard = False
        self.orientation_combo.setCurrentIndex(self.orientation_combo.findData(orientation))
        self.composition_mode.setCurrentIndex(self.composition_mode.findData(composition.mode))
        self.zoom_slider.setValue(round(composition.zoom * 100))
        self.center_x_slider.setValue(round(composition.center_x * 100))
        self.center_y_slider.setValue(round(composition.center_y * 100))
        self.band_slider.setValue(round(composition.band_height * 100))
        self._composition_guard = True
        self._composition_changed()

    def _save_composition_preset(self):
        name, accepted = QInputDialog.getText(self, self.tr("Save configuration"),
                                              self.tr("Configuration name"))
        name = name.strip()
        if not accepted or not name:
            return
        if any(name.casefold() == self.composition_preset_combo.itemText(index).casefold()
               for index in range(1, len(_COMPOSITION_PRESETS) + 1)):
            QMessageBox.warning(self, self.tr("Configuration name"),
                                self.tr("This name is reserved for a built-in configuration."))
            return
        presets = self._read_saved_presets("subtitles/composition_presets")
        presets = [preset for preset in presets if preset.get("name", "").casefold() != name.casefold()]
        values = {"orientation": self.orientation_combo.currentData(),
                  "mode": self.composition_mode.currentData(),
                  "zoom": self.zoom_slider.value() / 100,
                  "center_x": self.center_x_slider.value() / 100,
                  "center_y": self.center_y_slider.value() / 100,
                  "band_height": self.band_slider.value() / 100}
        presets.append({"name": name, "values": values})
        self.settings.setValue("subtitles/composition_presets", json.dumps(presets, ensure_ascii=False))
        self._populate_composition_presets()
        self.composition_preset_combo.setCurrentIndex(self.composition_preset_combo.count() - 1)

    def _delete_composition_preset(self):
        values = self.composition_preset_combo.currentData()
        if not isinstance(values, dict) or values.get("builtin"):
            return
        name = self.composition_preset_combo.currentText()
        presets = [preset for preset in self._read_saved_presets("subtitles/composition_presets")
                   if preset.get("name") != name]
        self.settings.setValue("subtitles/composition_presets", json.dumps(presets, ensure_ascii=False))
        self._populate_composition_presets()

    def _populate_position_presets(self):
        self.position_preset_combo.clear()
        for index, (label, _x, _y) in enumerate(_POSITION_PRESETS):
            self.position_preset_combo.addItem(self.tr(label), ("builtin", index))
        for preset in self._read_saved_presets("subtitles/position_presets"):
            try:
                x, y = float(preset["x"]), float(preset["y"])
                if 0 <= x <= 1 and 0 <= y <= 1:
                    self.position_preset_combo.addItem(preset["name"], ("custom", x, y))
            except (KeyError, TypeError, ValueError):
                continue
        self._update_position_preset_buttons()

    def _update_position_preset_buttons(self, *_args):
        data = self.position_preset_combo.currentData()
        self.delete_position_preset_button.setEnabled(
            isinstance(data, tuple) and data[0] == "custom"
        )

    def _save_position_preset(self):
        name, accepted = QInputDialog.getText(self, self.tr("Save text position"),
                                              self.tr("Position name"))
        name = name.strip()
        if not accepted or not name:
            return
        if any(name.casefold() == self.position_preset_combo.itemText(index).casefold()
               for index in range(len(_POSITION_PRESETS))):
            QMessageBox.warning(self, self.tr("Position name"),
                                self.tr("This name is reserved for a built-in position."))
            return
        x, y = self.subtitle_x_slider.value() / 100, self.subtitle_y_slider.value() / 100
        presets = self._read_saved_presets("subtitles/position_presets")
        presets = [preset for preset in presets if preset.get("name", "").casefold() != name.casefold()]
        presets.append({"name": name, "x": x, "y": y})
        self.settings.setValue("subtitles/position_presets", json.dumps(presets, ensure_ascii=False))
        self._populate_position_presets()
        self.position_preset_combo.setCurrentIndex(self.position_preset_combo.count() - 1)

    def _delete_position_preset(self):
        data = self.position_preset_combo.currentData()
        if not isinstance(data, tuple) or data[0] != "custom":
            return
        name = self.position_preset_combo.currentText()
        presets = [preset for preset in self._read_saved_presets("subtitles/position_presets")
                   if preset.get("name") != name]
        self.settings.setValue("subtitles/position_presets", json.dumps(presets, ensure_ascii=False))
        self._populate_position_presets()

    def _load_composition(self, *_args):
        if self.clip is None:
            return
        orientation = self.orientation_combo.currentData()
        composition = getattr(self.clip, f"{orientation}_composition")
        self._composition_guard = False
        self.composition_mode.setCurrentIndex(self.composition_mode.findData(composition.mode))
        self.zoom_slider.setValue(round(composition.zoom * 100))
        self.center_x_slider.setValue(round(composition.center_x * 100))
        self.center_y_slider.setValue(round(composition.center_y * 100))
        self.band_slider.setValue(round(composition.band_height * 100))
        self._composition_guard = True
        self.video_widget.set_composition(composition, orientation)
        self.general_video_widget.set_composition(composition, orientation)

    def _composition_changed(self, *_args):
        if not self._composition_guard or self.clip is None:
            return
        orientation = self.orientation_combo.currentData()
        composition = VideoComposition(
            self.composition_mode.currentData(), self.zoom_slider.value() / 100,
            self.center_x_slider.value() / 100, self.center_y_slider.value() / 100,
            self.band_slider.value() / 100,
        )
        self.clip = Clip(self.clip.start_ms, self.clip.end_ms, self.clip.number,
                         self.subtitles, self.default_font_size,
                         self.clip.subtitle_position,
                         composition if orientation == "portrait" else self.clip.portrait_composition,
                         composition if orientation == "landscape" else self.clip.landscape_composition,
                         self.subtitle_x_slider.value() / 100,
                         self.subtitle_y_slider.value() / 100)
        self.video_widget.common_subtitle_x = self.clip.subtitle_x
        self.video_widget.common_subtitle_y = self.clip.subtitle_y
        self.video_widget.set_composition(composition, orientation)
        self.general_video_widget.set_composition(composition, orientation)

    def _table_selection_changed(self, current_row, *_args):
        if 0 <= current_row < self.table.rowCount():
            x, y = self._subtitle_position_for_row(current_row)
            self._position_controls_guard = True
            self.subtitle_x_slider.setValue(round(x * 100))
            self.subtitle_y_slider.setValue(round(y * 100))
            self.position_preset_combo.setCurrentIndex(self._nearest_position_preset(x, y))
            self._position_controls_guard = False
        self._refresh_preview()

    def _subtitle_position_changed(self, *_args):
        if self._position_controls_guard:
            return
        row = self.table.currentRow()
        x, y = self.subtitle_x_slider.value(), self.subtitle_y_slider.value()
        if 0 <= row < self.table.rowCount():
            self._subtitle_custom_positions[row] = (x / 100, y / 100)
        else:
            self.default_x, self.default_y = x / 100, y / 100
            self._default_position_changed = True
            self._subtitle_custom_positions = [
                (self.default_x, self.default_y) for _ in self._subtitle_custom_positions
            ]
        self._position_controls_guard = True
        self.position_preset_combo.setCurrentIndex(self._nearest_position_preset(x / 100, y / 100))
        self._position_controls_guard = False
        self._refresh_preview()

    def _subtitle_position_for_row(self, row):
        return self._subtitle_custom_positions[row]

    @staticmethod
    def _nearest_position_preset(x, y):
        return min(
            range(len(_POSITION_PRESETS)),
            key=lambda index: (_POSITION_PRESETS[index][1] - x) ** 2
            + (_POSITION_PRESETS[index][2] - y) ** 2,
        )

    def _position_preset_changed(self, preset_index):
        if self._position_controls_guard or not 0 <= preset_index < self.position_preset_combo.count():
            return
        data = self.position_preset_combo.itemData(preset_index)
        if isinstance(data, tuple) and data[0] == "custom":
            _kind, x, y = data
        elif isinstance(data, tuple) and data[0] == "builtin":
            _kind, builtin_index = data
            _label, x, y = _POSITION_PRESETS[builtin_index]
        else:
            return
        self._position_controls_guard = True
        row = self.table.currentRow()
        if 0 <= row < self.table.rowCount():
            self._subtitle_custom_positions[row] = (x, y)
            self.subtitle_x_slider.setValue(round(x * 100))
            self.subtitle_y_slider.setValue(round(y * 100))
        else:
            self.default_x, self.default_y = x, y
            self._default_position_changed = True
            self._subtitle_custom_positions = [
                (x, y) for _ in self._subtitle_custom_positions
            ]
            self.subtitle_x_slider.setValue(round(x * 100))
            self.subtitle_y_slider.setValue(round(y * 100))
        self._position_controls_guard = False
        self._refresh_preview()

    def _select_subtitle_row(self, row):
        if 0 <= row < self.table.rowCount():
            self.table.setCurrentCell(row, 2)

    def _subtitle_dragged(self, index, x, y):
        if not self._composition_guard:
            return
        x_value, y_value = round(x * 100), round(y * 100)
        if index < 0:
            self.subtitle_x_slider.setValue(x_value)
            self.subtitle_y_slider.setValue(y_value)
            return
        if index < self.table.rowCount():
            self.table.setCurrentCell(index, 2)
            self._subtitle_custom_positions[index] = (x_value / 100, y_value / 100)
            self._position_controls_guard = True
            self.subtitle_x_slider.setValue(x_value)
            self.subtitle_y_slider.setValue(y_value)
            self.position_preset_combo.setCurrentIndex(
                self._nearest_position_preset(x_value / 100, y_value / 100)
            )
            self._position_controls_guard = False
            self._refresh_preview()

    def _refresh_preview(self, *_args):
        try:
            subtitles = []
            for row in range(self.table.rowCount()):
                start_item, end_item, text_item = (
                    self.table.item(row, column) for column in range(3)
                )
                if start_item and end_item and text_item and text_item.text().strip():
                    size = self.table.cellWidget(row, 3)
                    custom_x, custom_y = self._subtitle_custom_positions[row]
                    subtitles.append(Subtitle(
                        _parse_time(start_item.text()), _parse_time(end_item.text()),
                        text_item.text(), size.value(), self._subtitle_positions[row],
                        custom_x, custom_y,
                    ))
            self.subtitles = tuple(subtitles)
        except (ValueError, AttributeError):
            pass
        selected_row = self.table.currentRow()
        self.video_widget.set_subtitle_drag_mode(False, selected_row if selected_row >= 0 else 0)
        self.general_video_widget.set_subtitle_drag_mode(
            False, selected_row if selected_row >= 0 else 0
        )
        self.video_widget.common_subtitle_x = self.subtitle_x_slider.value() / 100
        self.video_widget.common_subtitle_y = self.subtitle_y_slider.value() / 100
        self.video_widget.common_subtitle_position_enabled = self._default_position_changed
        self.video_widget.set_subtitle_overlays(self.subtitles)
        self.general_video_widget.common_subtitle_x = self.video_widget.common_subtitle_x
        self.general_video_widget.common_subtitle_y = self.video_widget.common_subtitle_y
        self.general_video_widget.common_subtitle_position_enabled = self._default_position_changed
        self.general_video_widget.set_subtitle_overlays(self.subtitles)
        self.general_preview_status.setText(self.preview_status.text())
        self.general_preview_button.setText(self.preview_button.text())
        self._update_preview_subtitle(self.player.position())

    def _preview_media_status_changed(self, status):
        if status in (
            QMediaPlayer.MediaStatus.LoadedMedia,
            QMediaPlayer.MediaStatus.BufferedMedia,
        ):
            self._preview_media_loaded = True
            self._seek_preview_to_clip(self.player.isSeekable())
        elif status == QMediaPlayer.MediaStatus.InvalidMedia:
            self._preview_seek_pending = False
            self._preview_media_loaded = False

    def _sync_preview_timeline_jump(self, index):
        """Conserve un seul intervalle de saut entre les deux frises."""
        seconds = self.subtitle_timeline.jump_seconds_combo.itemData(index)
        if seconds is None:
            return
        for timeline in (self.subtitle_timeline, self.general_timeline):
            other_index = timeline.jump_seconds_combo.findData(seconds)
            if other_index >= 0 and timeline.jump_seconds_combo.currentIndex() != other_index:
                timeline.jump_seconds_combo.setCurrentIndex(other_index)

    def _update_preview_timeline_duration(self, duration):
        """Garde la frise bornée à la durée du clip édité."""
        clip_duration = self.clip.duration_ms if self.clip else duration
        self.subtitle_timeline.set_duration(clip_duration)
        self.general_timeline.set_duration(clip_duration)

    def _update_preview_timelines(self, position_ms):
        """Synchronise les frises avec la position relative au clip."""
        position = position_ms - (self.clip.start_ms if self.clip else 0)
        position = max(0, min(position, self.clip.duration_ms if self.clip else position))
        self.subtitle_timeline.set_position(position)
        self.general_timeline.set_position(position)

    def _seek_preview_position(self, relative_position):
        """Déplace la lecture dans les limites du clip courant."""
        if not self._preview_media_loaded or not self.player.isSeekable():
            return
        start = self.clip.start_ms if self.clip else 0
        end = self.clip.end_ms if self.clip else self.player.duration()
        target = max(start, min(start + relative_position, max(start, end - 1)))
        self.player.pause()
        self.player.setPosition(target)
        self._update_preview_subtitle(target)

    def _seek_preview_by_seconds(self, direction):
        """Déplace la lecture de la durée de saut choisie sur la frise."""
        if direction not in (-1, 1):
            return
        seconds = self.subtitle_timeline.jump_seconds_combo.currentData()
        relative = self.player.position() - (self.clip.start_ms if self.clip else 0)
        self._seek_preview_position(relative + direction * seconds * 1000)

    def _seek_preview_to_clip(self, seekable):
        if seekable and self._preview_media_loaded and self._preview_seek_pending:
            return self._finish_seek_preview_to_clip()

    def _finish_seek_preview_to_clip(self):
        if not self._preview_seek_pending:
            return
        self._preview_seek_pending = False
        self.player.pause()
        self.player.setPosition(self.clip.start_ms if self.clip else 0)
        self._update_preview_subtitle(self.clip.start_ms if self.clip else 0)

    def _toggle_preview(self):
        if not self.source:
            return
        if self.player.isPlaying():
            self.player.pause()
        else:
            start = self.clip.start_ms if self.clip else 0
            end = self.clip.end_ms if self.clip else None
            if end is not None and self.player.position() >= end:
                self.player.setPosition(start)
            self.player.play()

    def _update_preview_subtitle(self, position_ms):
        if self.clip and position_ms >= self.clip.end_ms and self.player.isPlaying():
            self.player.pause()
            self.player.setPosition(self.clip.end_ms)
            self._update_preview_timelines(self.clip.duration_ms)
            self.video_widget.set_subtitle_overlays(())
            self.general_video_widget.set_subtitle_overlays(())
            return
        relative = position_ms - (self.clip.start_ms if self.clip else 0)
        active = [(index, item) for index, item in enumerate(self.subtitles)
                  if item.start_ms <= relative < item.end_ms]
        active_subtitles = [item for _index, item in active]
        active_indices = [index for index, _item in active]
        self.video_widget.set_subtitle_overlays(active_subtitles, active_indices)
        self.general_video_widget.set_subtitle_overlays(active_subtitles, active_indices)

    def closeEvent(self, event):
        self.player.stop()
        super().closeEvent(event)

    def _append(self, start_ms, end_ms, text, font_size=30, position="bottom",
                position_x=None, position_y=None):
        row = self.table.rowCount()
        # Stocker un seul couple X/Y par ligne ; convertir l'ancien alignement
        # vertical en coordonnées dès le chargement, sans contrôle concurrent.
        default_y = {"top": 0.12, "center": 0.5, "bottom": self.default_y}.get(
            position, self.default_y
        )
        self._subtitle_custom_positions.append((
            position_x if position_x is not None else self.default_x,
            position_y if position_y is not None else default_y,
        ))
        self._subtitle_positions.append(position)
        self.table.insertRow(row)
        for column, value in enumerate((_format_time(start_ms), _format_time(end_ms), text)):
            self.table.setItem(row, column, QTableWidgetItem(value))
        size = NoWheelSpinBox(self.table)
        size.setRange(12, 96)
        size.setValue(font_size)
        size.valueChanged.connect(self._refresh_preview)
        self.table.setCellWidget(row, 3, size)

    def apply_size_to_all(self):
        """Applique la taille choisie à chaque sous-titre existant dans le clip."""
        self.default_font_size = self.global_size_spin.value()
        for row in range(self.table.rowCount()):
            self.table.cellWidget(row, 3).setValue(self.global_size_spin.value())
        self._refresh_preview()

    def add_subtitle(self):
        row = self.table.rowCount()
        start = _parse_time(self.table.item(row - 1, 1).text()) if row and self.table.item(row - 1, 1) else 0
        size = self.table.cellWidget(row - 1, 3).value() if row else self.default_font_size
        position = self._subtitle_positions[row - 1] if row else self.default_position
        position_x, position_y = (
            self._subtitle_custom_positions[row - 1] if row else (self.default_x, self.default_y)
        )
        self._append(start, start + 2_000, "", size, position, position_x, position_y)
        self.table.setCurrentCell(row, 2)
        self.table.editItem(self.table.item(row, 2))

    def remove_selected(self):
        rows = sorted({index.row() for index in self.table.selectionModel().selectedRows()}, reverse=True)
        for row in rows:
            self.table.removeRow(row)
            self._subtitle_custom_positions.pop(row)
            self._subtitle_positions.pop(row)

    def _accept_if_valid(self):
        try:
            result = []
            for row in range(self.table.rowCount()):
                start_item, end_item, text_item = (self.table.item(row, column) for column in range(3))
                start = _parse_time(start_item.text())
                end = _parse_time(end_item.text())
                text = text_item.text()
                custom_x, custom_y = self._subtitle_custom_positions[row]
                position = self._subtitle_positions[row]
                result.append(Subtitle(start, end, text, self.table.cellWidget(row, 3).value(),
                                       position, custom_x, custom_y))
            result.sort(key=lambda subtitle: (subtitle.start_ms, subtitle.end_ms))
            self.subtitles = tuple(result)
            if self.clip and any(item.end_ms > self.clip.duration_ms for item in result):
                raise ValueError("Subtitle times must stay within the selected clip.")
        except (ValueError, AttributeError) as error:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.warning(self, self.tr("Invalid subtitles"), str(error))
            return
        self.default_font_size = self.global_size_spin.value()
        self.default_x = self.subtitle_x_slider.value() / 100
        self.default_y = self.subtitle_y_slider.value() / 100
        if self.clip:
            orientation = self.orientation_combo.currentData()
            composition = VideoComposition(
                self.composition_mode.currentData(), self.zoom_slider.value() / 100,
                self.center_x_slider.value() / 100, self.center_y_slider.value() / 100,
                self.band_slider.value() / 100,
            )
            self.clip = Clip(self.clip.start_ms, self.clip.end_ms, self.clip.number,
                             self.subtitles, self.default_font_size,
                             self.clip.subtitle_position,
                             composition if orientation == "portrait" else self.clip.portrait_composition,
                             composition if orientation == "landscape" else self.clip.landscape_composition,
                             self.default_x, self.default_y)
        self.settings.setValue("subtitles/font_size", self.default_font_size)
        if self.subtitles:
            self.default_position = self.subtitles[-1].position
            self.settings.setValue("subtitles/position", self.default_position)
        self.accept()
