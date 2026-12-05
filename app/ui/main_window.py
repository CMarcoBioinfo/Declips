from pathlib import Path

from PySide6.QtCore import QSettings, QTranslator, Qt
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from app.models.clip import Clip
from app.models.project import Project
from app.models.subtitle import Subtitle
from app.services.subtitle_transcription import SubtitleTranscriptionWorker
from app.models.video_info import VideoInfo
from app.services.video_probe import VideoProbeWorker
from app.ui.export_dialog import ExportDialog
from app.ui.subtitle_dialog import SubtitleDialog
from app.ui.twitch_download_dialog import TwitchDownloadDialog
from app.ui.clip_list import ClipList
from app.ui.clip_preview import ClipPreview
from app.ui.video_player import VideoPlayer
from app.utils.runtime_paths import resource_path


class MainWindow(QWidget):
    """Fenêtre principale pour choisir une vidéo et afficher ses informations."""

    def __init__(self, translator):
        """Initialise les widgets, les connexions et l'état de la fenêtre."""
        super().__init__()

        self.translator = translator
        self.settings = QSettings()
        self.language = self.settings.value("ui/language", "en", type=str)
        if self.language not in {"en", "fr"}:
            self.language = "en"
        self.translation_file = resource_path("app", "translations", "app_fr.qm")
        if self.language == "fr" and self.translator.load(str(self.translation_file)):
            QApplication.instance().installTranslator(self.translator)

        self.brand_label = QLabel("Declips")
        self.welcome_label = QLabel()
        self.language_button = QPushButton()
        self.language_button.setFixedWidth(48)
        self.language_button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.video_path = ""
        self.video_info = None
        self.probe_error = None
        self.probe_running = False
        self.probe_worker = None
        self.video_info_label = QLabel()
        self.subtitles_label = QLabel()
        self.transcription_worker = None
        self.transcribing_clip = None
        self.open_video_button = QPushButton()
        self.twitch_download_button = QPushButton()
        self.open_project_button = QPushButton()
        self.save_project_button = QPushButton()
        self.export_button = QPushButton()
        self.video_path_label = QLabel()
        self.video_player = VideoPlayer(self)
        self.clip_list = ClipList(self)
        self.clip_preview = ClipPreview(self)
        self.clips = []
        self.editing_clip = None

        layout = QVBoxLayout()
        identity_row = QHBoxLayout()
        self.brand_label.setObjectName("brandLabel")
        self.brand_label.setStyleSheet("font-size: 18px; font-weight: 700;")
        identity_row.addWidget(self.brand_label)
        identity_row.addWidget(self.welcome_label)
        identity_row.addStretch(1)
        identity_row.addWidget(self.language_button)
        layout.addLayout(identity_row)

        project_buttons = QHBoxLayout()
        project_buttons.addWidget(self.open_video_button)
        project_buttons.addWidget(self.twitch_download_button)
        project_buttons.addWidget(self.open_project_button)
        project_buttons.addWidget(self.save_project_button)
        project_buttons.addWidget(self.export_button)
        project_buttons.addStretch(1)
        layout.addLayout(project_buttons)
        layout.addWidget(self.video_path_label)
        layout.addWidget(self.video_info_label)
        layout.addWidget(self.subtitles_label)
        workspace = QHBoxLayout()
        workspace.addWidget(self.video_player, 2)
        right_panel = QVBoxLayout()
        right_panel.addWidget(self.clip_preview, 2)
        right_panel.addWidget(self.clip_list, 1)
        workspace.addLayout(right_panel, 1)
        layout.addLayout(workspace, 1)
        self.setLayout(layout)

        self.open_video_button.clicked.connect(self.select_video)
        self.twitch_download_button.clicked.connect(self.download_twitch_vod)
        self.open_project_button.clicked.connect(self.open_project)
        self.save_project_button.clicked.connect(self.save_project)
        self.export_button.clicked.connect(self.export_clips)
        self.language_button.clicked.connect(self.switch_language)
        self.clip_list.editRequested.connect(self.edit_clip)
        self.clip_list.saveRequested.connect(self.save_clip_edit)
        self.clip_list.cancelEditRequested.connect(self.cancel_clip_edit)
        self.clip_list.previewRequested.connect(self.preview_clip)
        self.clip_list.removeRequested.connect(self.remove_clip)
        self.clip_list.generateSubtitlesRequested.connect(self.transcribe_subtitles)
        self.clip_list.editSubtitlesRequested.connect(self.edit_subtitles)
        self.clip_list.editGeneralRequested.connect(self.edit_general)
        self.video_player.timeline.markersChanged.connect(self.update_clip_add_state)
        self.clip_list.set_video_available(False)
        self._restore_preferences()
        self.update_texts()

    def _restore_preferences(self):
        """Restaure les réglages généraux conservés par QSettings."""
        speed = self.settings.value("playback/speed", 1.0, type=float)
        speed_index = self.video_player.playback_speed_combo.findData(speed)
        if speed_index >= 0:
            self.video_player.playback_speed_combo.setCurrentIndex(speed_index)
        jump = self.settings.value("playback/jump_seconds", 15, type=int)
        jump_index = self.video_player.timeline.jump_seconds_combo.findData(jump)
        if jump_index >= 0:
            self.video_player.timeline.jump_seconds_combo.setCurrentIndex(jump_index)
        self.video_player.playback_speed_combo.currentIndexChanged.connect(
            lambda index: self.settings.setValue(
                "playback/speed", self.video_player.playback_speed_combo.itemData(index)
            )
        )
        self.video_player.timeline.jump_seconds_combo.currentIndexChanged.connect(
            lambda index: self.settings.setValue(
                "playback/jump_seconds",
                self.video_player.timeline.jump_seconds_combo.itemData(index),
            )
        )
        geometry = self.settings.value("window/geometry")
        if geometry:
            self.restoreGeometry(geometry)

    def update_texts(self):
        """Met à jour les textes visibles selon la langue et l'état vidéo."""
        self.setWindowTitle(self.tr("Declips — Video clip editor"))
        self.welcome_label.setText(self.tr("Welcome!"))
        self.welcome_label.setVisible(not bool(self.video_path))
        self.language_button.setText(self.language.upper())
        self.language_button.setToolTip(self.tr("Switch interface language"))
        self.language_button.setAccessibleName(self.tr("Switch interface language"))
        self.open_video_button.setText(self.tr("Open video"))
        self.twitch_download_button.setText(self.tr("Download Twitch VOD"))
        self.open_project_button.setText(self.tr("Open project"))
        self.save_project_button.setText(self.tr("Save project"))
        self.save_project_button.setEnabled(bool(self.video_path))
        self.export_button.setText(self.tr("Export clips"))
        self.export_button.setEnabled(bool(self.video_path and self.clips))
        self.video_player.set_playback_speed_text(self.tr("Playback speed"))
        seek_texts = (
            ("Saut :", "Reculer", "Avancer")
            if self.language == "fr"
            else ("Jump:", "Seek backward", "Seek forward")
        )
        self.video_player.set_seek_texts(*seek_texts)
        self.video_player.set_playback_speed_decimal_separator(
            "," if self.language == "fr" else "."
        )
        self.video_player.set_marker_texts(
            self.tr("Start"),
            self.tr("End"),
            self.tr("Set start"),
            self.tr("Set end"),
        )
        self.clip_list.set_texts(
            self.tr("Clips"),
            self.tr("Clip"),
            self.tr("Edit clip"),
            self.tr("Save changes"),
            self.tr("Cancel editing"),
            self.tr("Preview clip"),
            self.tr("Remove clip"),
            self.tr("No clips"),
            self.tr("Clip actions"),
            self.tr("Subtitle actions"),
        )
        self.clip_list.generate_subtitles_button.setText(self.tr("Generate subtitles"))
        self.clip_list.edit_subtitles_button.setText(self.tr("Edit subtitles"))
        self.clip_list.edit_general_button.setText(self.tr("Edit general settings"))
        self.clip_list.set_transcription_busy(self.transcription_worker is not None)
        self.clip_preview.set_texts(
            self.tr("Clip preview"),
            self.tr("Play / pause preview"),
            self.tr("Stop preview"),
            self.tr("Select a clip to preview"),
        )

        if self.video_path:
            self.video_path_label.setText(self.video_path)
        else:
            self.video_path_label.setText(self.tr("No video selected"))

        if self.probe_running:
            self.video_info_label.setText(self.tr("Analyzing video..."))
        elif self.probe_error:
            error_messages = {
                "ffprobe_not_found": self.tr("ffprobe was not found."),
                "probe_failed": self.tr("Could not read this video."),
                "invalid_metadata": self.tr("Video information is incomplete."),
            }
            self.video_info_label.setText(error_messages[self.probe_error])
        elif self.video_info:
            duration = self.format_duration(self.video_info.duration_seconds)
            width = self.video_info.width
            height = self.video_info.height

            self.video_info_label.setText(
                f'{self.tr("Duration:")} {duration} — '
                f'{self.tr("Resolution:")} {width} × {height}'
            )
        else:
            self.video_info_label.clear()


    def switch_language(self):
        """Bascule entre l'anglais et le français dans l'interface."""
        app = QApplication.instance()

        if self.language == "en":
            if not self.translator.load(str(self.translation_file)):
                print(f"Translation file not found: {self.translation_file}")
                return

            app.installTranslator(self.translator)
            self.language = "fr"
        else:
            app.removeTranslator(self.translator)
            self.language = "en"

        self.settings.setValue("ui/language", self.language)
        self.update_texts()

    def select_video(self):
        """Ouvre le sélecteur de fichiers et lance l'analyse de la vidéo choisie."""
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            self.tr("Select a video"),
            "",
            self.tr("Video files (*.mp4 *.mov *.mkv *.avi);;All files (*)"),
        )

        if file_path:
            self._load_video(file_path)

    def _load_video(self, file_path):
        """Charge une vidéo locale (sélectionnée ou téléchargée) dans le projet."""
        self.video_path = str(file_path)
        self.clips.clear()
        self.editing_clip = None
        self.clip_list.set_editing(False)
        self.clip_list.clear()
        self.clip_preview.set_source(self.video_path)
        self.clip_list.set_video_available(True)
        self.start_video_probe()
        self.video_player.set_video(self.video_path)
        self.update_texts()

    def download_twitch_vod(self):
        """Ouvre le dialogue Twitch puis charge la VOD téléchargée."""
        dialog = TwitchDownloadDialog(self)
        if dialog.exec() and dialog.downloaded_path:
            self._load_video(dialog.downloaded_path)

    def save_project(self):
        """Enregistre la vidéo courante et ses clips dans un projet JSON."""
        if not self.video_path:
            QMessageBox.information(self, self.tr("No video selected"), self.tr("Open a video before saving a project."))
            return
        default_path = str(Path(self.video_path).with_suffix(".declic.json"))
        file_path, _ = QFileDialog.getSaveFileName(
            self,
            self.tr("Save project"),
            default_path,
            self.tr("Declips projects (*.declic.json *.json);;All files (*)"),
        )
        if not file_path:
            return
        if not file_path.lower().endswith(".json"):
            file_path += ".declic.json"
        try:
            Project(self.video_path, tuple(self.clips)).save(file_path)
        except (OSError, ValueError) as error:
            QMessageBox.critical(self, self.tr("Could not save project"), str(error))
            return
        QMessageBox.information(self, self.tr("Project saved"), self.tr("Project saved successfully."))

    def open_project(self):
        """Ouvre un projet JSON et restaure sa vidéo source et ses clips."""
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            self.tr("Open project"),
            "",
            self.tr("Declips projects (*.declic.json *.json);;All files (*)"),
        )
        if not file_path:
            return
        try:
            project = Project.load(file_path)
            if not Path(project.source).is_file():
                raise ValueError(self.tr("The video's source file could not be found."))
        except (OSError, ValueError) as error:
            QMessageBox.critical(self, self.tr("Could not open project"), str(error))
            return

        self.video_path = project.source
        self.clips = list(project.clips)
        self.editing_clip = None
        self.clip_list.set_editing(False)
        self.clip_list.clear()
        self.clip_preview.stop()
        self.clip_preview.set_source(self.video_path)
        self.clip_list.set_video_available(True)
        self.video_player.timeline.reset_markers()
        self.start_video_probe()
        self.video_player.set_video(self.video_path)
        for clip in self.clips:
            self.clip_list.add_clip(clip)
        self.clip_list.items.setCurrentRow(-1)
        self.update_texts()

    def closeEvent(self, event):
        self.settings.setValue("window/geometry", self.saveGeometry())
        super().closeEvent(event)

    def export_clips(self):
        """Ouvre l'export avec tous les clips du projet, sélection ou non."""
        if not self.video_path or not self.clips:
            return
        orientation = self.settings.value("subtitles/export_orientation", "portrait", type=str)
        dialog = ExportDialog(self.video_path, list(self.clips), self,
                              edit_clip_callback=self._edit_clip_for_export,
                              orientation=orientation)
        dialog.clipChanged.connect(self._save_export_clip)
        dialog.exec()

    def _edit_clip_for_export(self, clip):
        """Ouvre l’éditeur de sous-titres et de composition pour le clip choisi."""
        dialog = SubtitleDialog(clip.subtitles, self, self.video_path, clip)
        orientation_index = dialog.orientation_combo.findData(self.settings.value(
            "subtitles/export_orientation", "portrait", type=str
        ))
        if orientation_index >= 0:
            dialog.orientation_combo.setCurrentIndex(orientation_index)
        if not dialog.exec():
            return None
        updated = getattr(dialog, "clip", None)
        if not isinstance(updated, Clip):
            updated = Clip(clip.start_ms, clip.end_ms, clip.number, dialog.subtitles,
                           clip.subtitle_font_size, clip.subtitle_position,
                           clip.portrait_composition, clip.landscape_composition,
                           clip.subtitle_x, clip.subtitle_y, clip.subtitle_font_family,
                           clip.overlays, clip.dual_region, clip.camera_region, clip.gameplay_region, clip.video_views)
        orientation = dialog.orientation_combo.currentData()
        self.settings.setValue("subtitles/export_orientation", orientation)
        return updated, orientation

    def _save_export_clip(self, original, updated):
        """Conserve les modifications du dialogue d’export dans le projet."""
        if original not in self.clips:
            return
        self._replace_clip(original, updated)

    def edit_subtitles(self, clip=None, initial_tab=0):
        """Ouvre l'éditeur du clip sur l'onglet demandé."""
        clip = clip or self._selected_clip()
        if clip is None:
            return
        dialog = SubtitleDialog(
            clip.subtitles, self, self.video_path, clip, initial_tab=initial_tab
        )
        orientation_index = dialog.orientation_combo.findData(self.settings.value(
            "subtitles/export_orientation", "portrait", type=str
        ))
        if orientation_index >= 0:
            dialog.orientation_combo.setCurrentIndex(orientation_index)
        if dialog.exec():
            self.settings.setValue("subtitles/export_orientation", dialog.orientation_combo.currentData())
            dialog_clip = getattr(dialog, "clip", None)
            updated = (dialog_clip if isinstance(dialog_clip, Clip) else
                       Clip(clip.start_ms, clip.end_ms, clip.number, dialog.subtitles,
                            clip.subtitle_font_size, clip.subtitle_position,
                            clip.portrait_composition, clip.landscape_composition,
                            clip.subtitle_x, clip.subtitle_y, clip.subtitle_font_family,
                            clip.overlays, clip.dual_region, clip.camera_region, clip.gameplay_region, clip.video_views))
            self._replace_clip(clip, updated)

    def edit_general(self, clip=None):
        """Ouvre directement l'onglet Général de l'éditeur du clip choisi."""
        self.edit_subtitles(clip, initial_tab=1)

    def transcribe_subtitles(self, clip=None):
        """Transcrit seulement le clip choisi et édite ses résultats."""
        clip = clip or self._selected_clip()
        if not self.video_path or clip is None or self.transcription_worker is not None:
            return
        self.transcribing_clip = clip
        self.subtitles_label.setText(self.tr("Transcribing subtitles…"))
        self.transcription_worker = SubtitleTranscriptionWorker(
            self.video_path, clip, parent=self
        )
        self.transcription_worker.succeeded.connect(self._transcription_succeeded)
        self.transcription_worker.failed.connect(self._transcription_failed)
        self.transcription_worker.finished.connect(self._transcription_finished)
        self.update_texts()
        self.transcription_worker.start()

    def _transcription_succeeded(self, rows):
        clip = self.transcribing_clip
        if clip not in self.clips:
            return
        subtitles = tuple(Subtitle(start, end, text) for start, end, text in rows)
        updated = Clip(clip.start_ms, clip.end_ms, clip.number, subtitles,
                       clip.subtitle_font_size, clip.subtitle_position,
                       clip.portrait_composition, clip.landscape_composition,
                       clip.subtitle_x, clip.subtitle_y, clip.subtitle_font_family,
                       clip.overlays, clip.dual_region, clip.camera_region, clip.gameplay_region, clip.video_views)
        self._replace_clip(clip, updated)
        self.edit_subtitles(updated)

    def _transcription_failed(self, error):
        messages = {
            "dependency_missing": self.tr("Automatic subtitles require faster-whisper. Install requirements.txt and retry."),
            "ffmpeg_missing": self.tr("FFmpeg is required to extract audio for a clip."),
            "no_speech": self.tr("No speech was detected in this clip."),
        }
        QMessageBox.warning(self, self.tr("Subtitle transcription failed"), messages.get(error, error))

    def _transcription_finished(self):
        self.transcription_worker = None
        self.transcribing_clip = None
        self.subtitles_label.clear()
        self.update_texts()

    def _selected_clip(self):
        item = self.clip_list.items.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def _replace_clip(self, old_clip, new_clip):
        if old_clip not in self.clips:
            return
        self.clips[self.clips.index(old_clip)] = new_clip
        self.clip_list.replace_clip(old_clip, new_clip)

    def format_duration(self, seconds):
        """Convertit une durée en secondes au format heures:minutes:secondes."""
        total_seconds = int(round(seconds))
        hours, remainder = divmod(total_seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        return f"{hours:02}:{minutes:02}:{seconds:02}"

    def update_clip_add_state(self, start_ms, end_ms):
        """Crée un clip complet automatiquement ou valide l'édition courante."""
        valid = (
            bool(self.video_path)
            and start_ms is not None
            and end_ms is not None
            and 0 <= start_ms < end_ms <= self.video_player.timeline.duration
        )
        if self.editing_clip is not None:
            self.clip_list.set_edit_valid(valid)
        elif valid:
            self.add_clip()

    def add_clip(self):
        """Crée le clip des deux repères puis les efface pour le suivant."""
        timeline = self.video_player.timeline
        start_ms, end_ms = timeline.start_marker, timeline.end_marker
        if self.editing_clip is not None or not self.video_path:
            return
        if start_ms is None or end_ms is None:
            return
        if not 0 <= start_ms < end_ms <= timeline.duration:
            return
        clip = Clip(start_ms, end_ms, len(self.clips) + 1)
        self.clips.append(clip)
        self.clip_list.add_clip(clip)
        self.export_button.setEnabled(True)
        timeline.reset_markers()

    def edit_clip(self, clip):
        """Charge les bornes d'un clip dans la frise sans créer de doublon."""
        if clip not in self.clips or not self.video_path:
            return
        self.editing_clip = clip
        self.clip_list.set_editing(True, True)
        timeline = self.video_player.timeline
        timeline.set_markers(clip.start_ms, clip.end_ms)
        self.video_player.pause()
        self.video_player.player.setPosition(clip.start_ms)

    def save_clip_edit(self):
        """Enregistre les nouvelles bornes dans le clip sélectionné."""
        clip = self.editing_clip
        timeline = self.video_player.timeline
        start_ms, end_ms = timeline.start_marker, timeline.end_marker
        if clip is None or start_ms is None or end_ms is None:
            return
        if not 0 <= start_ms < end_ms <= timeline.duration:
            return
        duration = end_ms - start_ms
        subtitles = tuple(
            Subtitle(item.start_ms, min(item.end_ms, duration), item.text,
                    item.font_size, item.position, item.position_x, item.position_y, item.font_family)
            for item in clip.subtitles if item.start_ms < duration
        )
        from app.models.video_overlay import VideoOverlay
        overlays = tuple(
            VideoOverlay(item.path, item.x, item.y, item.width,
                         item.start_ms or 0, min(item.end_ms or duration, duration))
            for item in clip.overlays
            if (item.start_ms or 0) < min(item.end_ms or duration, duration)
        )
        updated_clip = Clip(start_ms, end_ms, clip.number, subtitles,
                             clip.subtitle_font_size, clip.subtitle_position,
                             clip.portrait_composition, clip.landscape_composition,
                             clip.subtitle_x, clip.subtitle_y, clip.subtitle_font_family,
                             overlays, clip.dual_region, clip.camera_region, clip.gameplay_region, clip.video_views)
        index = self.clips.index(clip)
        self.clips[index] = updated_clip
        self.clip_list.replace_clip(clip, updated_clip)
        self.editing_clip = None
        self.clip_list.set_editing(False)
        timeline.reset_markers()

    def cancel_clip_edit(self):
        """Abandonne les bornes modifiées sans toucher au clip original."""
        if self.editing_clip is None:
            return
        self.editing_clip = None
        self.clip_list.set_editing(False)
        self.video_player.timeline.reset_markers()

    def preview_clip(self, clip):
        """Met la VOD en pause sans la déplacer et lit le clip à côté."""
        if not self.video_path or clip not in self.clips:
            return
        self.video_player.pause()
        self.clip_preview.play_clip(clip)

    def remove_clip(self, clip):
        """Retire de la liste le segment sélectionné."""
        if clip in self.clips:
            if self.clip_preview.active_clip == clip:
                self.clip_preview.stop()
            self.clips.remove(clip)
            self.clip_list.remove_clip(clip)
            self.clips = [
                Clip(item.start_ms, item.end_ms, number, item.subtitles,
                     item.subtitle_font_size, item.subtitle_position,
                     item.portrait_composition, item.landscape_composition,
                     item.subtitle_x, item.subtitle_y, item.subtitle_font_family,
                     item.overlays, item.dual_region, item.camera_region, item.gameplay_region, item.video_views)
                for number, item in enumerate(self.clips, start=1)
            ]
            self.clip_list.clear()
            for item in self.clips:
                self.clip_list.add_clip(item)
            self.clip_list.items.setCurrentRow(-1)
            self.export_button.setEnabled(bool(self.video_path and self.clips))

    def start_video_probe(self):
        """Lance l'analyse des métadonnées vidéo dans un fil d'arrière-plan."""
        self.video_info = None
        self.probe_error = None
        self.probe_running = True
        self.open_video_button.setEnabled(False)
        self.update_texts()
        self.probe_worker = VideoProbeWorker(self.video_path, self)
        self.probe_worker.succeeded.connect(self.show_video_info)
        self.probe_worker.failed.connect(self.show_probe_error)
        self.probe_worker.finished.connect(self.probe_finished)
        self.probe_worker.start()

    def show_video_info(self, video_info: VideoInfo):
        """Enregistre les métadonnées reçues et actualise leur affichage."""
        self.video_info = video_info
        self.probe_running = False
        self.update_texts()

    def show_probe_error(self, error_code):
        """Enregistre l'erreur d'analyse reçue et actualise son affichage."""
        self.probe_error = error_code
        self.probe_running = False
        self.update_texts()

    def probe_finished(self):
        """Réactive le bouton d'ouverture et libère la référence au worker."""
        self.open_video_button.setEnabled(True)
        self.probe_worker = None


