"""Lecteur indépendant pour prévisualiser un intervalle sans déplacer la VOD."""

from PySide6.QtCore import QUrl
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink
from PySide6.QtWidgets import QLabel, QPushButton, QVBoxLayout, QWidget

from app.models.clip import Clip
from app.ui.video_player import VideoDisplayWidget
from app.utils import format_milliseconds


class ClipPreview(QWidget):
    """Lit uniquement le clip choisi depuis la vidéo source d'origine."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.video_path = ""
        self.active_clip = None
        self.pending_clip = None
        self.waiting_for_seek = False
        self._preview_active_overlays = None
        self.title_text = "Clip preview"
        self.play_text = "Play / pause"
        self.stop_text = "Stop preview"
        self.empty_text = "Select a clip to preview"

        self.player = QMediaPlayer(self)
        self.audio_output = QAudioOutput(self)
        self.video_sink = QVideoSink(self)
        self.player.setAudioOutput(self.audio_output)
        self.player.setVideoSink(self.video_sink)
        self.video_widget = VideoDisplayWidget(self, minimum_size=(0, 0))
        self.video_sink.videoFrameChanged.connect(self.video_widget.set_frame)
        self.video_widget.clicked.connect(self.toggle_playback)

        layout = QVBoxLayout(self)
        self.title_label = QLabel(self.title_text, self)
        self.status_label = QLabel(self.empty_text, self)
        self.play_button = QPushButton(self.play_text, self)
        self.stop_button = QPushButton(self.stop_text, self)
        layout.addWidget(self.title_label)
        layout.addWidget(self.video_widget, 1)
        layout.addWidget(self.status_label)
        layout.addWidget(self.play_button)
        layout.addWidget(self.stop_button)

        self.player.positionChanged.connect(self._position_changed)
        self.player.seekableChanged.connect(self._seekable_changed)
        self.player.mediaStatusChanged.connect(self._media_status_changed)
        self.player.errorOccurred.connect(self._show_player_error)
        self.play_button.clicked.connect(self.toggle_playback)
        self.stop_button.clicked.connect(self.stop)
        self.play_button.setEnabled(False)
        self.stop_button.setEnabled(False)

    def set_subtitle_overlay(self, text, font_size=30, position="bottom"):
        """Affiche un sous-titre au-dessus de l'image de l'aperçu."""
        self.video_widget.set_subtitle_overlay(text, font_size, position)

    def set_texts(self, title, play, stop, empty):
        """Actualise les libellés selon la langue active."""
        self.title_text = title
        self.play_text = play
        self.stop_text = stop
        self.empty_text = empty
        self.title_label.setText(title)
        self.play_button.setText(play)
        self.stop_button.setText(stop)
        if self.active_clip is None and self.pending_clip is None:
            self.status_label.setText(empty)

    def set_source(self, video_path):
        """Charge la source sans la décoder entièrement ni modifier le lecteur VOD."""
        self.stop()
        self.video_widget.clear_frame()
        self.video_path = video_path
        self.player.setSource(QUrl.fromLocalFile(video_path) if video_path else QUrl())
        self.status_label.setText(self.empty_text)

    def play_clip(self, clip: Clip):
        """Lance le segment choisi et attend le chargement si la source change."""
        if not self.video_path:
            return
        self.active_clip = clip
        self.play_button.setEnabled(True)
        self.stop_button.setEnabled(True)
        self.status_label.setText(
            f"{format_milliseconds(clip.start_ms)} – {format_milliseconds(clip.end_ms)}"
        )
        self.set_subtitle_overlay("", getattr(clip, "subtitle_font_size", 30),
                                  getattr(clip, "subtitle_position", "bottom"))
        self.video_widget.set_composition(clip.portrait_composition, "portrait")
        self.video_widget.set_video_views(clip.video_views)
        self.video_widget.dual_region = clip.dual_region and not clip.video_views
        self.video_widget.camera_region = clip.camera_region
        self.video_widget.gameplay_region = clip.gameplay_region
        self.video_widget.subtitle_font_family = clip.subtitle_font_family
        self.video_widget.set_layer_order(clip.layer_order)
        self.video_widget.set_overlay_preview_time(0)
        self.video_widget.set_overlay_images(clip.overlays)
        self._preview_active_overlays = None
        expected_source = QUrl.fromLocalFile(self.video_path)
        if self.player.source() != expected_source:
            self.pending_clip = clip
            self.player.setSource(expected_source)
        elif self.player.isSeekable():
            self.pending_clip = None
            self._start_clip(clip)
        else:
            self.pending_clip = clip

    def _media_status_changed(self, status):
        if self.pending_clip is None:
            return
        if status in (
            QMediaPlayer.MediaStatus.LoadedMedia,
            QMediaPlayer.MediaStatus.BufferedMedia,
        ):
            clip = self.pending_clip
            self.pending_clip = None
            self._start_clip(clip)
        elif status == QMediaPlayer.MediaStatus.InvalidMedia:
            self.pending_clip = None
            self.active_clip = None
            self.status_label.setText(self.empty_text)
            self.play_button.setEnabled(False)
            self.stop_button.setEnabled(False)

    def _seekable_changed(self, seekable):
        if seekable and self.pending_clip is not None:
            clip = self.pending_clip
            self.pending_clip = None
            self._start_clip(clip)

    def _start_clip(self, clip):
        self.active_clip = clip
        self.waiting_for_seek = True
        self.player.pause()
        self.player.setPosition(clip.start_ms)
        if self.player.position() == clip.start_ms:
            self.waiting_for_seek = False
            self.player.play()

    def _position_changed(self, position):
        if self.waiting_for_seek and self.active_clip is not None:
            if position >= self.active_clip.start_ms:
                self.waiting_for_seek = False
                self.player.play()
            return
        clip = self.active_clip
        if clip is not None:
            relative = position - clip.start_ms
            active_subtitles = [
                (index, item) for index, item in enumerate(clip.subtitles)
                if item.start_ms <= relative < item.end_ms
            ]
            subtitle_indices = {
                source: index for index, (source, _item) in enumerate(active_subtitles)
            }
            active_overlays = [
                (index, item) for index, item in enumerate(clip.overlays)
                if item.start_ms is None or item.start_ms <= relative < item.end_ms
            ]
            overlay_indices = {
                source: index for index, (source, _item) in enumerate(active_overlays)
            }
            layer_order = tuple(
                (kind, subtitle_indices[source] if kind == "subtitle" else overlay_indices[source])
                for kind, source in clip.layer_order
                if (kind == "subtitle" and source in subtitle_indices)
                or (kind == "overlay" and source in overlay_indices)
            )
            self.video_widget.set_layer_order(layer_order)
            self.video_widget.set_subtitle_overlays(
                tuple(item for _source, item in active_subtitles)
            )
            overlays = tuple(item for _source, item in active_overlays)
            if overlays != self._preview_active_overlays:
                self._preview_active_overlays = overlays
                self.video_widget.set_overlay_images(overlays)
            self.video_widget.set_overlay_preview_time(relative)
            if position >= clip.end_ms:
                self.player.pause()
                self.player.setPosition(clip.end_ms)

    def toggle_playback(self):
        """Bascule lecture/pause en restant dans les limites du clip sélectionné."""
        clip = self.active_clip
        if clip is None:
            return
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
        else:
            if self.player.position() >= clip.end_ms:
                self.player.setPosition(clip.start_ms)
                self.waiting_for_seek = True
            else:
                self.player.play()

    def stop(self):
        """Arrête l'aperçu et libère sa sélection en attente."""
        self.pending_clip = None
        self.active_clip = None
        self.waiting_for_seek = False
        if hasattr(self, "player"):
            self.player.stop()
        if hasattr(self, "play_button"):
            self.play_button.setEnabled(False)
            self.stop_button.setEnabled(False)

    def _show_player_error(self, error, error_string):
        if error != QMediaPlayer.Error.NoError:
            self.status_label.setText(error_string or self.empty_text)

