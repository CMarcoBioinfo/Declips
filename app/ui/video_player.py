from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import QLabel, QSizePolicy, QVBoxLayout, QWidget


class ClickableVideoWidget(QVideoWidget):
    """Surface vidéo qui signale les clics gauches."""

    clicked = Signal()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()

        super().mousePressEvent(event)


class VideoOverlay(QWidget):
    """Calque transparent qui signale ses redimensionnements."""

    resized = Signal()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.resized.emit()


class VideoPlayer(QWidget):
    """Lecteur vidéo avec lecture/pause déclenchée par un clic sur l'image."""

    def __init__(self, parent=None):
        """Crée le lecteur multimédia et sa surface d'affichage."""
        super().__init__(parent)

        self.player = QMediaPlayer(self)
        self.audio_output = QAudioOutput(self)
        self.player.setAudioOutput(self.audio_output)

        # ##### DÉBUT : SURFACE VIDÉO NOIRE ET ADAPTABLE #####
        self.video_widget = ClickableVideoWidget(self)
        self.video_widget.setMinimumSize(480, 270)
        self.video_widget.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )
        self.video_widget.setAspectRatioMode(Qt.AspectRatioMode.KeepAspectRatio)

        # Demande à Qt de peindre réellement l'arrière-plan noir.
        self.video_widget.setAutoFillBackground(True)
        video_palette = self.video_widget.palette()
        video_palette.setColor(self.video_widget.backgroundRole(), Qt.GlobalColor.black)
        self.video_widget.setPalette(video_palette)
        self.player.setVideoOutput(self.video_widget)
        # ##### FIN : SURFACE VIDÉO NOIRE ET ADAPTABLE #####

        # ##### DÉBUT : CALQUE SUPERPOSÉ POUR L'INDICATEUR #####
        # Une pile place le dessin au-dessus du rendu vidéo, pas derrière lui.
        self.overlay = VideoOverlay(self)
        self.overlay.setMinimumSize(480, 270)
        self.overlay.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )
        self.video_widget.setParent(self.overlay)

        self.playback_indicator = QLabel(self.overlay)
        self.playback_indicator.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.playback_indicator.setStyleSheet(
            "color: rgba(255, 255, 255, 190);"
            "background-color: rgba(0, 0, 0, 90);"
            "border-radius: 42px;"
            "font-size: 54px;"
        )
        self.playback_indicator.setFixedSize(84, 84)
        self.playback_indicator.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.playback_indicator.hide()

        # Le minuteur masque le symbole pause après un bref retour visuel.
        self.indicator_timer = QTimer(self)
        self.indicator_timer.setSingleShot(True)
        self.indicator_timer.timeout.connect(self.playback_indicator.hide)

        # Le lecteur et l'espace autour de l'image restent noirs.
        self.setAutoFillBackground(True)
        player_palette = self.palette()
        player_palette.setColor(self.backgroundRole(), Qt.GlobalColor.black)
        self.setPalette(player_palette)
        # ##### FIN : CALQUE SUPERPOSÉ POUR L'INDICATEUR #####

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.overlay)

        # La surface vidéo signale le clic ; le lecteur bascule lecture/pause.
        self.video_widget.clicked.connect(self.toggle_playback)
        self.overlay.resized.connect(self.center_playback_indicator)
        self.center_playback_indicator()
        self.player.playbackStateChanged.connect(self.update_playback_indicator)
        self.video_widget.videoSink().videoFrameChanged.connect(self.show_first_frame)
        # ##### FIN DES MODIFICATIONS DE L'AFFICHAGE DU LECTEUR #####

        # Utilisé pour distinguer le démarrage temporaire de l'aperçu d'une lecture demandée.
        self.loading_first_frame = False

    def center_playback_indicator(self):
        """Place l'indicateur au milieu du calque, au-dessus de la vidéo."""
        x = (self.overlay.width() - self.playback_indicator.width()) // 2
        y = (self.overlay.height() - self.playback_indicator.height()) // 2
        self.video_widget.setGeometry(self.overlay.rect())
        self.playback_indicator.move(x, y)
        self.playback_indicator.raise_()

    def update_playback_indicator(self, state):
        """Affiche brièvement pause, ou le triangle tant que la vidéo est en pause."""
        self.indicator_timer.stop()

        if state == QMediaPlayer.PlaybackState.PlayingState:
            self.playback_indicator.setText("Ⅱ")
            self.playback_indicator.show()
            self.indicator_timer.start(500)
        else:
            self.playback_indicator.setText("▶")
            if not self.loading_first_frame:
                self.playback_indicator.show()

    def show_first_frame(self, frame):
        """Met en pause après réception de la première image de l'aperçu."""
        if self.loading_first_frame and frame.isValid():
            self.loading_first_frame = False
            self.player.pause()
            self.playback_indicator.setText("▶")
            self.playback_indicator.show()

    def set_video(self, video_path):
        """Charge une vidéo locale et affiche sa première image sans continuer la lecture."""
        self.indicator_timer.stop()
        self.loading_first_frame = False

        if video_path:
            self.playback_indicator.hide()
            self.player.setSource(QUrl.fromLocalFile(video_path))

            # Qt décode une image seulement après play(); on lance donc un aperçu
            # temporaire que show_first_frame() arrêtera dès la première image.
            self.loading_first_frame = True
            self.player.play()
        else:
            self.player.stop()
            self.player.setSource(QUrl())
            self.playback_indicator.hide()

    def toggle_playback(self):
        """Bascule entre lecture et pause selon l'état actuel du lecteur."""
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
        else:
            self.player.play()
