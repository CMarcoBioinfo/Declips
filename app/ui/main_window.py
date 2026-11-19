from pathlib import Path

from PySide6.QtCore import QTranslator
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.services.video_probe import VideoProbeWorker
from app.ui.video_player import VideoPlayer

class MainWindow(QWidget):
    """Fenêtre principale pour choisir une vidéo et afficher ses informations."""

    def __init__(self, translator):
        """Initialise les widgets, les connexions et l'état de la fenêtre."""
        super().__init__()

        self.translator = translator
        self.language = "en"
        self.translation_file = (
            Path(__file__).resolve().parents[1]
            / "translations"
            / "app_fr.qm"
        )

        self.welcome_label = QLabel()
        self.language_button = QPushButton()
        self.video_path = ""
        self.video_info = None
        self.probe_error = None
        self.probe_running = False
        self.probe_worker = None
        self.video_info_label = QLabel()
        self.open_video_button = QPushButton()
        self.video_path_label = QLabel()
        self.video_player = VideoPlayer(self)

        layout = QVBoxLayout()
        layout.addWidget(self.welcome_label)
        layout.addWidget(self.open_video_button)
        layout.addWidget(self.video_path_label)
        layout.addWidget(self.video_info_label)
        layout.addWidget(self.language_button)
        layout.addWidget(self.video_player)
        self.setLayout(layout)

        self.open_video_button.clicked.connect(self.select_video)
        self.language_button.clicked.connect(self.switch_language)
        self.update_texts()

    def update_texts(self):
        """Met à jour les textes visibles selon la langue et l'état vidéo."""
        self.setWindowTitle(self.tr("My clip application"))
        self.welcome_label.setText(self.tr("Welcome!"))

        if self.language == "en":
            self.language_button.setText(self.tr("French"))
        else:
            self.language_button.setText(self.tr("English"))
        self.open_video_button.setText(self.tr("Open video"))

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
            duration = self.format_duration(self.video_info["duration_seconds"])
            width = self.video_info["width"]
            height = self.video_info["height"]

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
            self.video_path = file_path
            self.start_video_probe()
            self.video_player.set_video(self.video_path)

    def format_duration(self, seconds):
        """Convertit une durée en secondes au format heures:minutes:secondes."""
        total_seconds = int(round(seconds))
        hours, remainder = divmod(total_seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        return f"{hours:02}:{minutes:02}:{seconds:02}"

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

    def show_video_info(self, video_info):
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


