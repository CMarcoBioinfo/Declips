"""Dialogue de choix des noms et suivi de l'export FFmpeg."""

from pathlib import Path

from PySide6.QtCore import QSettings, QTimer, QUrl, Qt, Signal
from PySide6.QtMultimedia import QMediaPlayer, QVideoSink
from PySide6.QtWidgets import (QCheckBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
                               QMessageBox, QProgressBar, QPushButton, QVBoxLayout)

from app.ui.controls import NoWheelComboBox
from app.ui.subtitle_dialog import SubtitleDialog
from app.ui.video_player import VideoDisplayWidget
from app.ui.video_timeline import VideoTimeline
from app.services.video_export import (EXPORT_FORMATS, VideoExportWorker,
                                       unique_output_name, validate_output_names)


class ExportDialog(QDialog):
    """Choix du dossier et des noms avant export des clips."""

    progressChanged = Signal(int, int, int, str)
    clipChanged = Signal(object, object)

    def __init__(self, source, clips, parent=None, subtitles=(), edit_clip_callback=None,
                 orientation="portrait"):
        super().__init__(parent)
        self.source, self.clips = Path(source), tuple(clips)
        self.subtitles = tuple(subtitles)
        self.edit_clip_callback = edit_clip_callback
        self.orientation = orientation if orientation in {"portrait", "landscape"} else "portrait"
        self.worker = None
        self.settings = getattr(parent, "settings", None) or QSettings()
        self.progressChanged.connect(self._show_progress)
        self.current_clip_index = 0
        self._preview_media_loaded = False
        self._preview_seek_pending = bool(self.clips)
        self._preview_pause_on_frame = False
        self.preview_player = QMediaPlayer(self)
        self.preview_sink = QVideoSink(self)
        self.preview_player.setVideoSink(self.preview_sink)
        self.preview_sink.videoFrameChanged.connect(self._preview_frame_changed)
        self.preview_player.mediaStatusChanged.connect(self._preview_media_status_changed)
        self.preview_player.seekableChanged.connect(self._seek_preview_to_clip)
        layout = QVBoxLayout(self)
        self.preview_widget = VideoDisplayWidget(self, minimum_size=(320, 220))
        self.preview_widget.setMinimumHeight(300)
        self.preview_play_button = QPushButton(self.tr("Play / pause preview"))
        self.preview_play_button.clicked.connect(self._toggle_preview)
        self.edit_clip_button = QPushButton(self.tr("Edit subtitles"))
        self.edit_clip_button.clicked.connect(self._edit_current_clip)
        self.preview_clip_combo = NoWheelComboBox(self)
        for index, clip in enumerate(self.clips):
            self.preview_clip_combo.addItem(self.tr("Clip %1").replace("%1", str(index + 1)), index)
        preview_header = QHBoxLayout()
        preview_header.addWidget(QLabel(self.tr("Export preview")))
        preview_header.addWidget(self.preview_clip_combo, 1)
        preview_header.addWidget(self.edit_clip_button)
        layout.addLayout(preview_header)
        layout.addWidget(self.preview_widget, 1)
        preview_controls = QHBoxLayout()
        preview_controls.addWidget(self.preview_play_button)
        self.preview_timeline = VideoTimeline(self)
        self.preview_timeline.set_marker_texts(
            self.tr("Clip start"), self.tr("Clip end"),
            self.tr("Clip start"), self.tr("Clip end"),
        )
        self.preview_timeline.set_seek_texts(
            self.tr("Jump:"), self.tr("Seek backward"), self.tr("Seek forward")
        )
        self.preview_timeline.timeline_slider.sliderPressed.connect(
            self.preview_player.pause
        )
        self.preview_timeline.start_marker_button.hide()
        self.preview_timeline.start_marker_label.hide()
        self.preview_timeline.end_marker_button.hide()
        self.preview_timeline.end_marker_label.hide()
        self.preview_timeline.seekRequested.connect(self._seek_preview)
        preview_controls.addWidget(self.preview_timeline, 1)
        self.preview_clip_combo.currentIndexChanged.connect(self._select_preview_clip)
        layout.addLayout(preview_controls)
        self.preview_player.positionChanged.connect(self._preview_position_changed)
        self.preview_player.durationChanged.connect(self._preview_duration_changed)
        self.preview_timeline.backward_button.clicked.connect(
            lambda: self._seek_preview(max(
                0, self.preview_player.position() - self.clips[self.current_clip_index].start_ms
                - self.preview_timeline.jump_seconds_combo.currentData() * 1000
            )) if self.clips else None
        )
        self.preview_timeline.forward_button.clicked.connect(
            lambda: self._seek_preview(
                self.preview_player.position() - self.clips[self.current_clip_index].start_ms
                + self.preview_timeline.jump_seconds_combo.currentData() * 1000
            ) if self.clips else None
        )
        self.preview_timeline.jump_seconds_combo.currentIndexChanged.connect(
            lambda _index: self._update_preview_timeline_seek_controls()
        )
        self.preview_player.positionChanged.connect(
            lambda _position: self._update_preview_timeline_seek_controls()
        )
        self.preview_player.setSource(QUrl.fromLocalFile(str(self.source)))
        self.folder_label = QLabel()
        folder_row = QHBoxLayout()
        self.folder_edit = QLineEdit(str(self.source.parent / "clips"))
        self.folder_button = QPushButton()
        folder_row.addWidget(self.folder_edit, 1)
        folder_row.addWidget(self.folder_button)
        layout.addWidget(self.folder_label)
        layout.addLayout(folder_row)
        self.format_label, self.quality_label = QLabel(), QLabel()
        self.format_combo, self.quality_combo = NoWheelComboBox(self), NoWheelComboBox(self)
        self.format_combo.addItem(self.tr("MP4 — H.264 (most compatible)"), "mp4_h264")
        self.format_combo.addItem(self.tr("MP4 — H.265/HEVC (smaller files)"), "mp4_h265")
        self.format_combo.addItem(self.tr("WebM — VP9 (web)"), "webm_vp9")
        self.quality_combo.addItem(self.tr("480p — Compact"), "480p")
        self.quality_combo.addItem(self.tr("720p — Balanced"), "720p")
        self.quality_combo.addItem(self.tr("1080p — High quality"), "1080p")
        self._restore_export_preferences()
        for label, combo in ((self.format_label, self.format_combo),
                             (self.quality_label, self.quality_combo)):
            row = QHBoxLayout()
            row.addWidget(label)
            row.addWidget(combo, 1)
            layout.addLayout(row)
        self.format_combo.currentIndexChanged.connect(self._refresh_suggested_names)
        self.format_combo.currentIndexChanged.connect(self._save_export_preferences)
        self.quality_combo.currentIndexChanged.connect(self._save_export_preferences)
        self.folder_edit.textChanged.connect(self._save_export_preferences)
        self.names_label = QLabel()
        layout.addWidget(self.names_label)
        self.name_edits = []
        self.clip_checks = []
        for index, _clip in enumerate(self.clips, start=1):
            row = QHBoxLayout()
            check = QCheckBox(self.tr("Export clip %1").replace("%1", str(index)))
            check.setChecked(True)
            label = QLabel()
            edit = QLineEdit()
            label.setText(self.tr("Clip %1 filename").replace("%1", str(index)))
            row.addWidget(check)
            row.addWidget(label)
            row.addWidget(edit, 1)
            layout.addLayout(row)
            self.clip_checks.append(check)
            self.name_edits.append(edit)
        self.select_all_button = QPushButton(self.tr("Select all"))
        self.select_all_button.clicked.connect(lambda: self._set_all_clips_selected(True))
        self.deselect_all_button = QPushButton(self.tr("Deselect all"))
        self.deselect_all_button.clicked.connect(lambda: self._set_all_clips_selected(False))
        selection_row = QHBoxLayout()
        selection_row.addWidget(self.select_all_button)
        selection_row.addWidget(self.deselect_all_button)
        selection_row.addStretch(1)
        layout.addLayout(selection_row)
        self.suggested_names = ()
        self._refresh_suggested_names(self.folder_edit.text())
        self.folder_edit.textChanged.connect(self._refresh_suggested_names)
        self.progress_label = QLabel()
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.hide()
        layout.addWidget(self.progress_label)
        layout.addWidget(self.progress_bar)
        buttons = QHBoxLayout()
        self.export_button, self.cancel_button = QPushButton(), QPushButton()
        buttons.addStretch(1)
        buttons.addWidget(self.export_button)
        buttons.addWidget(self.cancel_button)
        layout.addLayout(buttons)
        self.folder_button.clicked.connect(self.choose_folder)
        self.export_button.clicked.connect(self.start_export)
        self.cancel_button.clicked.connect(self.cancel_or_close)
        self._set_texts()
        self.setMinimumSize(700, 650)
        self.resize(980, 800)
        self._apply_preview_composition()

    def _set_texts(self):
        self.setWindowTitle(self.tr("Export clips"))
        self.folder_label.setText(self.tr("Destination folder"))
        self.folder_button.setText(self.tr("Browse…"))
        self.format_label.setText(self.tr("Export format"))
        self.quality_label.setText(self.tr("Output quality"))
        self.edit_clip_button.setText(self.tr("Edit subtitles"))
        self.names_label.setText(self.tr("Output filenames (editable)"))
        self.select_all_button.setText(self.tr("Select all"))
        self.deselect_all_button.setText(self.tr("Deselect all"))
        self.export_button.setText(self.tr("Export"))
        self.cancel_button.setText(self.tr("Cancel"))

    def _current_composition(self):
        if not self.clips:
            return None
        clip = self.clips[self.current_clip_index]
        return getattr(clip, f"{self.orientation}_composition")

    def _edit_current_clip(self):
        if not self.clips:
            return
        clip = self.clips[self.current_clip_index]
        self.preview_player.pause()
        if self.edit_clip_callback is not None:
            result = self.edit_clip_callback(clip)
        else:
            dialog = SubtitleDialog(clip.subtitles, self, str(self.source), clip)
            if not dialog.exec():
                return
            orientation = dialog.orientation_combo.currentData()
            if orientation in {"portrait", "landscape"}:
                self.orientation = orientation
            result = dialog.clip
        if result is None:
            return
        if isinstance(result, tuple) and len(result) == 2:
            updated, orientation = result
            if orientation in {"portrait", "landscape"}:
                self.orientation = orientation
        else:
            updated = result
        updated_index = self.clips.index(clip)
        if updated != clip:
            mutable = list(self.clips)
            mutable[updated_index] = updated
            self.clips = tuple(mutable)
            self.clipChanged.emit(clip, updated)
        self._apply_preview_composition()
        self._preview_position_changed(self.preview_player.position())

    def _update_preview_timeline_seek_controls(self):
        """Synchronise les actions de saut avec la position dans le clip."""
        if not self.clips:
            return
        clip = self.clips[self.current_clip_index]
        relative = self.preview_player.position() - clip.start_ms
        jump = self.preview_timeline.jump_seconds_combo.currentData() * 1000
        self.preview_timeline.backward_button.setEnabled(relative > 0)
        self.preview_timeline.forward_button.setEnabled(relative + jump < clip.duration_ms)

    def _select_preview_clip(self, index):
        if index < 0 or index >= len(self.clips):
            return
        self.current_clip_index = index
        self._apply_preview_composition()
        self.preview_player.pause()
        self._preview_seek_pending = True
        self.preview_widget.clear_frame()
        self.preview_widget.set_subtitle_overlays(())
        self.preview_timeline.set_duration(self.clips[index].duration_ms)
        self.preview_timeline.set_position(0)
        self._update_preview_timeline_seek_controls()
        self._seek_preview_to_clip(self.preview_player.isSeekable())

    def _seek_preview_to_clip(self, seekable):
        if not self._preview_media_loaded or not seekable or not self._preview_seek_pending:
            return
        self._preview_seek_pending = False
        clip = self.clips[self.current_clip_index]
        self._preview_waiting_for_frame = True
        self._preview_pause_on_frame = True
        self.preview_player.pause()
        self.preview_player.setPosition(clip.start_ms)
        self.preview_player.play()

    def _preview_media_status_changed(self, status):
        if status in (QMediaPlayer.MediaStatus.LoadedMedia,
                      QMediaPlayer.MediaStatus.BufferedMedia):
            self._preview_media_loaded = True
            self._seek_preview_to_clip(self.preview_player.isSeekable())
        elif status == QMediaPlayer.MediaStatus.InvalidMedia:
            self._preview_media_loaded = False
            self._preview_seek_pending = False
            self._preview_pause_on_frame = False

    def _preview_frame_changed(self, frame):
        if frame.isValid() and self.clips:
            clip = self.clips[self.current_clip_index]
            position = self.preview_player.position()
            if position < clip.start_ms or position >= clip.end_ms:
                return
        self.preview_widget.set_frame(frame)
        if frame.isValid() and self._preview_pause_on_frame:
            self._preview_pause_on_frame = False
            self.preview_player.pause()

    def _apply_preview_composition(self):
        if not self.clips:
            return
        clip = self.clips[self.current_clip_index]
        self.preview_widget.set_composition(self._current_composition(), self.orientation)
        self.preview_widget.set_video_views(clip.video_views)
        self.preview_widget.dual_region = clip.dual_region and not clip.video_views
        self.preview_widget.camera_region = clip.camera_region
        self.preview_widget.gameplay_region = clip.gameplay_region
        self.preview_widget.subtitle_font_family = clip.subtitle_font_family
        self.preview_widget.set_overlay_preview_time(
            self.preview_player.position() - clip.start_ms
        )
        self.preview_widget.set_layer_order(clip.layer_order)
        self.preview_widget.set_overlay_images(clip.overlays)

    def _toggle_preview(self):
        if self.preview_player.isPlaying():
            self.preview_player.pause()
            return
        if not self.clips or not self._preview_media_loaded or not self.preview_player.isSeekable():
            return
        clip = self.clips[self.current_clip_index]
        position = self.preview_player.position()
        if position < clip.start_ms or position >= clip.end_ms:
            self.preview_player.setPosition(clip.start_ms)
        self.preview_player.play()

    def _seek_preview(self, position):
        if not self.clips or not self._preview_media_loaded or not self.preview_player.isSeekable():
            return
        clip = self.clips[self.current_clip_index]
        position = max(clip.start_ms, min(clip.start_ms + position, clip.end_ms - 1))
        self._preview_pause_on_frame = True
        self.preview_player.pause()
        self.preview_player.setPosition(position)

    def _preview_position_changed(self, position):
        if not self.clips:
            return
        clip = self.clips[self.current_clip_index]
        if position < clip.start_ms:
            if self._preview_seek_pending:
                self._seek_preview_to_clip(self.preview_player.isSeekable())
            return
        if position >= clip.end_ms:
            self.preview_player.pause()
            self.preview_player.setPosition(max(clip.start_ms, clip.end_ms - 1))
            self.preview_timeline.set_position(max(0, clip.duration_ms - 1))
            return
        self.preview_timeline.set_position(position - clip.start_ms)
        self._update_preview_timeline_seek_controls()
        relative = position - clip.start_ms
        active_subtitles = [(index, item) for index, item in enumerate(clip.subtitles)
                            if item.start_ms <= relative < item.end_ms]
        subtitles = tuple(item for _index, item in active_subtitles)
        subtitle_indices = {source: index for index, (source, _item)
                            in enumerate(active_subtitles)}
        active_overlays = [(index, item) for index, item in enumerate(clip.overlays)
                           if item.start_ms is None or item.start_ms <= relative < item.end_ms]
        overlay_indices = {source: index for index, (source, _item)
                           in enumerate(active_overlays)}
        layer_order = tuple(
            (kind, subtitle_indices[source] if kind == "subtitle" else overlay_indices[source])
            for kind, source in clip.layer_order
            if (kind == "subtitle" and source in subtitle_indices)
            or (kind == "overlay" and source in overlay_indices)
        )
        self.preview_widget.set_layer_order(layer_order)
        self.preview_widget.set_subtitle_overlays(subtitles)
        overlays = tuple(item for _index, item in active_overlays)
        if overlays != getattr(self, "_preview_active_overlays", None):
            self._preview_active_overlays = overlays
            self.preview_widget.set_overlay_images(overlays)
        self.preview_widget.set_overlay_preview_time(relative)

    def _preview_duration_changed(self, duration):
        if duration and self.clips:
            self.preview_timeline.set_duration(
                self.clips[self.current_clip_index].duration_ms
            )
            self._seek_preview_to_clip(self.preview_player.isSeekable())

    def _restore_export_preferences(self):
        """Restaure les préférences d’export depuis les réglages utilisateur."""
        defaults = {"format": "mp4_h264", "quality": "1080p"}
        for name, combo in (("format", self.format_combo), ("quality", self.quality_combo)):
            value = self.settings.value(f"export/{name}", defaults[name], type=str)
            index = combo.findData(value)
            combo.setCurrentIndex(index if index >= 0 else combo.findData(defaults[name]))
        self.folder_edit.setText(self.settings.value(
            "export/folder", str(self.source.parent / "clips"), type=str
        ))

    def _save_export_preferences(self):
        for name, combo in (("format", self.format_combo), ("quality", self.quality_combo)):
            self.settings.setValue(f"export/{name}", combo.currentData())
        self.settings.setValue("export/folder", self.folder_edit.text())


    def _refresh_suggested_names(self, *_args):
        """Actualise dossiers et extensions sans écraser les noms saisis."""
        folder = self.folder_edit.text()
        extension = EXPORT_FORMATS[self.format_combo.currentData()]["extension"]
        previous = self.suggested_names
        reserved = []
        suggested = []
        for index, edit in enumerate(self.name_edits, start=1):
            current = edit.text()
            default_name = previous[index - 1] if index <= len(previous) else ""
            if not previous or current == default_name:
                requested = f"clip_{index:03}{extension}"
            else:
                path = Path(current)
                requested = f"{path.stem}{extension}"
            name = unique_output_name(folder, requested, reserved, check_files=False)
            suggested.append(name)
            reserved.append(name)
            if not previous or current == default_name:
                edit.setText(name)
        self.suggested_names = tuple(suggested)

    def _set_all_clips_selected(self, selected):
        for checkbox in self.clip_checks:
            checkbox.setChecked(selected)

    def choose_folder(self):
        folder = QFileDialog.getExistingDirectory(self, self.tr("Choose destination folder"), self.folder_edit.text())
        if folder:
            self.folder_edit.setText(folder)

    def start_export(self):
        folder = Path(self.folder_edit.text().strip()).expanduser()
        try:
            video_format = self.format_combo.currentData()
            quality = self.quality_combo.currentData()
            selected = [index for index, check in enumerate(self.clip_checks) if check.isChecked()]
            if not selected:
                raise ValueError(self.tr("Select at least one clip to export."))
            clips = [self.clips[index] for index in selected]
            names = validate_output_names([self.name_edits[index].text() for index in selected], video_format)
            folder.mkdir(parents=True, exist_ok=True)
            reserved = []
            available_names = []
            for name in names:
                available = unique_output_name(folder, name, reserved, check_files=False)
                available_names.append(available)
                reserved.append(available)
            names = validate_output_names(available_names, video_format)
            for index, name in zip(selected, names):
                self.name_edits[index].setText(name)
            existing_names = tuple(name for name in names if (folder / name).exists())
            if existing_names:
                files = "\n".join(existing_names)
                answer = QMessageBox.question(
                    self, self.tr("Replace existing files?"),
                    self.tr("These files already exist and will be replaced: %1").replace("%1", files),
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                if answer != QMessageBox.StandardButton.Yes:
                    return
            self.worker = VideoExportWorker(self.source, clips, folder, names,
                                            self.progressChanged.emit, self.subtitles,
                                            video_format, quality, self.orientation,
                                            overwrite=existing_names)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, self.tr("Cannot export clips"), str(error))
            return
        self.progress_bar.show()
        self.export_button.setEnabled(False)
        self.folder_button.setEnabled(False)
        self.folder_edit.setEnabled(False)
        self.format_combo.setEnabled(False)
        self.quality_combo.setEnabled(False)
        self.edit_clip_button.setEnabled(False)
        for edit in self.name_edits:
            edit.setEnabled(False)
        for checkbox in self.clip_checks:
            checkbox.setEnabled(False)
        self.select_all_button.setEnabled(False)
        self.deselect_all_button.setEnabled(False)
        self.cancel_button.setText(self.tr("Cancel export"))
        self.progress_label.setText(self.tr("Preparing export…"))
        self.worker.start()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._check_worker)
        self.timer.start(100)

    def _show_progress(self, overall, current, total, filename):
        text = self.tr("Exporting clip %1 of %2: %3")
        self.progress_bar.setValue(overall)
        self.progress_label.setText(text.replace("%1", str(current)).replace("%2", str(total)).replace("%3", filename))

    def _check_worker(self):
        if self.worker is None or self.worker.is_alive():
            return
        self.timer.stop()
        if self.worker.error:
            QMessageBox.critical(self, self.tr("Export failed"), str(self.worker.error))
        elif self.worker.cancelled:
            message = self.tr("Export cancelled.")
            if self.worker.exported:
                message += "\n" + self.tr("Completed files: %1").replace("%1", ", ".join(p.name for p in self.worker.exported))
            QMessageBox.information(self, self.tr("Export cancelled"), message)
        else:
            self.progress_bar.setValue(100)
            text = self.tr("Exported files: %1").replace("%1", ", ".join(p.name for p in self.worker.exported))
            QMessageBox.information(self, self.tr("Export complete"), text)
        self.accept()

    def cancel_or_close(self):
        if self.worker is not None and self.worker.is_alive():
            self.worker.cancel()
            self.cancel_button.setEnabled(False)
            self.progress_label.setText(self.tr("Cancelling export…"))
        else:
            self.reject()


    def closeEvent(self, event):
        """Arrête l’aperçu et protège l’annulation de l’export en cours."""
        if self.worker is not None and self.worker.is_alive():
            self.worker.cancel()
            event.ignore()
            return
        self.preview_player.stop()
        super().closeEvent(event)
