from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink
from PySide6.QtWidgets import QSizePolicy, QVBoxLayout, QWidget


class VideoDisplayWidget(QWidget):
    """Peint la vidéo et ses pictogrammes dans une seule surface Qt."""

    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(480, 270)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setAutoFillBackground(True)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.frame_image = None
        self.indicator = None

    def set_frame(self, frame):
        """Mémorise l'image décodée et programme son affichage."""
        self.frame_image = frame.toImage() if frame.isValid() else None
        self.update()

    def clear_frame(self):
        """Efface l'image courante et programme le redessin du fond noir."""
        self.frame_image = None
        self.update()

    def set_indicator(self, indicator):
        """Choisit le pictogramme à peindre, ou None pour le masquer."""
        self.indicator = indicator
        self.update()

    def paintEvent(self, event):
        """Peint un fond noir, l'image ajustée et un pictogramme vectoriel."""
        painter = QPainter(self)
        painter.fillRect(self.rect(), Qt.GlobalColor.black)

        if self.frame_image is not None and not self.frame_image.isNull():
            image_size = self.frame_image.size()
            image_size.scale(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
            target = self.rect()
            target.setSize(image_size)
            target.moveCenter(self.rect().center())
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawImage(target, self.frame_image)

        if self.indicator:
            self._paint_indicator(painter)

        painter.end()

    def _paint_indicator(self, painter):
        """Dessine play/pause sans dépendre d'une police ou d'un widget superposé."""
        diameter = min(84, self.width() // 3, self.height() // 3)
        if diameter <= 0:
            return

        bounds = self.rect()
        center = bounds.center()
        radius = diameter / 2
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0, 145))
        painter.drawEllipse(center, radius, radius)
        painter.setBrush(QColor(255, 255, 255, 235))

        icon_size = diameter * 0.38
        path = QPainterPath()
        if self.indicator == "play":
            path.moveTo(center.x() - icon_size * 0.35, center.y() - icon_size)
            path.lineTo(center.x() + icon_size * 0.85, center.y())
            path.lineTo(center.x() - icon_size * 0.35, center.y() + icon_size)
            path.closeSubpath()
        else:
            bar_width = icon_size * 0.4
            gap = icon_size * 0.25
            path.addRoundedRect(
                center.x() - gap / 2 - bar_width,
                center.y() - icon_size,
                bar_width,
                icon_size * 2,
                2,
                2,
            )
            path.addRoundedRect(
                center.x() + gap / 2,
                center.y() - icon_size,
                bar_width,
                icon_size * 2,
                2,
                2,
            )
        painter.drawPath(path)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


class VideoPlayer(QWidget):
    """Lecteur vidéo avec lecture/pause déclenchée par un clic sur l'image."""

    def __init__(self, parent=None):
        """Crée le lecteur multimédia et sa surface d'affichage."""
        super().__init__(parent)

        self.player = QMediaPlayer(self)
        self.audio_output = QAudioOutput(self)
        self.video_sink = QVideoSink(self)
        self.player.setAudioOutput(self.audio_output)
        self.player.setVideoSink(self.video_sink)

        # La vidéo et les pictogrammes partagent un seul widget dessiné par Qt.
        # Cela évite les problèmes d'empilement entre QVideoWidget et un calque
        # séparé, notamment pendant le déplacement de la fenêtre sous Wayland.
        self.video_widget = VideoDisplayWidget(self)
        self.video_sink.videoFrameChanged.connect(self.video_widget.set_frame)
        self.video_sink.videoFrameChanged.connect(self.show_first_frame)

        self.indicator_timer = QTimer(self)
        self.indicator_timer.setSingleShot(True)
        self.indicator_timer.timeout.connect(self.hide_playback_indicator)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.video_widget)

        self.video_widget.clicked.connect(self.toggle_playback)
        self.player.playbackStateChanged.connect(self.update_playback_indicator)
        self.loading_first_frame = False

    def hide_playback_indicator(self):
        """Efface le pictogramme sans masquer la surface vidéo."""
        self.video_widget.set_indicator(None)

    def update_playback_indicator(self, state):
        """Affiche brièvement pause, ou le triangle tant que la vidéo est en pause."""
        self.indicator_timer.stop()

        if state == QMediaPlayer.PlaybackState.PlayingState:
            self.video_widget.set_indicator("pause")
            self.indicator_timer.start(500)
        elif not self.loading_first_frame:
            self.video_widget.set_indicator("play")

    def show_first_frame(self, frame):
        """Met en pause après réception de la première image de l'aperçu."""
        if self.loading_first_frame and frame.isValid():
            self.loading_first_frame = False
            self.player.pause()
            self.video_widget.set_indicator("play")

    def set_video(self, video_path):
        """Charge une vidéo locale et affiche sa première image sans continuer la lecture."""
        self.indicator_timer.stop()
        self.loading_first_frame = False

        if video_path:
            self.hide_playback_indicator()
            self.video_widget.clear_frame()
            self.player.setSource(QUrl.fromLocalFile(video_path))

            # Qt décode une image seulement après play(); on lance donc un aperçu
            # temporaire que show_first_frame() arrêtera dès la première image.
            self.loading_first_frame = True
            self.player.play()
        else:
            self.player.stop()
            self.player.setSource(QUrl())
            self.video_widget.clear_frame()
            self.hide_playback_indicator()

    def toggle_playback(self):
        """Bascule entre lecture et pause selon l'état actuel du lecteur."""
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
        else:
            self.player.play()
