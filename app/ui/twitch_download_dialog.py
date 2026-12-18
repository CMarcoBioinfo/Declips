"""Dialogue de recherche et de téléchargement de VOD Twitch."""

from pathlib import Path

from PySide6.QtCore import QStandardPaths
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QProgressBar, QPushButton, QVBoxLayout,
)

from app.services.twitch_download import TwitchWorker
from app.ui.controls import NoWheelComboBox


class TwitchDownloadDialog(QDialog):
    """Recherche les VOD d'une chaîne et télécharge celle sélectionnée."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.worker = None
        self.vods = ()
        self.downloaded_path = None
        downloads = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.DownloadLocation
        )
        self.default_folder = downloads or str(Path.home() / "Downloads")

        layout = QVBoxLayout(self)
        self.channel_label = QLabel()
        self.channel_edit = QLineEdit()
        self.channel_edit.setPlaceholderText("https://www.twitch.tv/asghans")
        channel_row = QHBoxLayout()
        channel_row.addWidget(self.channel_edit, 1)
        self.search_button = QPushButton()
        channel_row.addWidget(self.search_button)
        layout.addWidget(self.channel_label)
        layout.addLayout(channel_row)

        self.vod_label = QLabel()
        self.vod_combo = NoWheelComboBox()
        self.vod_combo.setEnabled(False)
        layout.addWidget(self.vod_label)
        layout.addWidget(self.vod_combo)

        self.folder_label = QLabel()
        folder_row = QHBoxLayout()
        self.folder_edit = QLineEdit(self.default_folder)
        self.folder_button = QPushButton()
        folder_row.addWidget(self.folder_edit, 1)
        folder_row.addWidget(self.folder_button)
        layout.addWidget(self.folder_label)
        layout.addLayout(folder_row)

        self.notice_label = QLabel()
        self.notice_label.setWordWrap(True)
        layout.addWidget(self.notice_label)
        self.status_label = QLabel()
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.hide()
        layout.addWidget(self.progress_bar)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.download_button = QPushButton()
        self.cancel_button = QPushButton()
        buttons.addWidget(self.download_button)
        buttons.addWidget(self.cancel_button)
        layout.addLayout(buttons)

        self.search_button.clicked.connect(self.search_vods)
        self.channel_edit.returnPressed.connect(self.search_vods)
        self.folder_button.clicked.connect(self.choose_folder)
        self.download_button.clicked.connect(self.start_download)
        self.cancel_button.clicked.connect(self.cancel_or_close)
        self._set_texts()
        self.resize(620, 330)

    def _set_texts(self):
        self.setWindowTitle(self.tr("Download a Twitch VOD"))
        self.channel_label.setText(self.tr("Twitch channel name or URL"))
        self.search_button.setText(self.tr("Find VODs"))
        self.vod_label.setText(self.tr("Available VODs"))
        self.folder_label.setText(self.tr("Download folder"))
        self.folder_button.setText(self.tr("Browse…"))
        self.notice_label.setText(self.tr(
            "Only publicly accessible VODs can be downloaded; Twitch login is not configured."
        ))
        self.download_button.setText(self.tr("Download"))
        self.download_button.setEnabled(self.vod_combo.isEnabled() and self.vod_combo.count() > 0)
        self.cancel_button.setText(self.tr("Cancel"))

    def choose_folder(self):
        folder = QFileDialog.getExistingDirectory(
            self, self.tr("Choose download folder"), self.folder_edit.text()
        )
        if folder:
            self.folder_edit.setText(folder)

    def search_vods(self):
        if self.worker is not None:
            return
        self.status_label.setText(self.tr("Searching Twitch VODs…"))
        self.vod_combo.clear()
        self.vods = ()
        self.vod_combo.setEnabled(False)
        self.download_button.setEnabled(False)
        self.search_button.setEnabled(False)
        self.channel_edit.setEnabled(False)
        self.worker = TwitchWorker("list", channel=self.channel_edit.text(), parent=self)
        self._connect_worker()
        self.worker.start()

    def start_download(self):
        if self.worker is not None or not self.vods:
            return
        folder_text = self.folder_edit.text().strip()
        if not folder_text:
            QMessageBox.warning(
                self, self.tr("Download failed"), self.tr("Choose a download folder.")
            )
            return
        folder = Path(folder_text).expanduser()
        self.status_label.setText(self.tr("Preparing download…"))
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.show()
        self.download_button.setEnabled(False)
        self.search_button.setEnabled(False)
        self.channel_edit.setEnabled(False)
        self.folder_edit.setEnabled(False)
        self.folder_button.setEnabled(False)
        self.cancel_button.setText(self.tr("Cancel download"))
        self.worker = TwitchWorker(
            "download", vod=self.vods[self.vod_combo.currentIndex()],
            destination=str(folder), parent=self,
        )
        self._connect_worker()
        self.worker.progress.connect(self._show_progress)
        self.worker.start()

    def _connect_worker(self):
        self.worker.succeeded.connect(self._worker_succeeded)
        self.worker.failed.connect(self._worker_failed)
        self.worker.cancelled.connect(self._worker_cancelled)
        self.worker.finished.connect(self._worker_finished)

    def _worker_succeeded(self, result):
        if isinstance(result, str):
            self.downloaded_path = result
            self.progress_bar.setValue(100)
            self.status_label.setText(self.tr("Download complete."))
            return
        self.vods = tuple(result)
        for vod in self.vods:
            title = vod["title"]
            if vod.get("duration"):
                minutes, seconds = divmod(round(vod["duration"]), 60)
                title += f" — {minutes}:{seconds:02d}"
            if vod.get("timestamp"):
                title += " — " + self._format_date(vod["timestamp"])
            self.vod_combo.addItem(title, vod["id"])
        self.vod_combo.setEnabled(bool(self.vods))
        self.download_button.setEnabled(bool(self.vods))
        if self.vods:
            message = self.tr("Found %1 VOD(s). Select one to download.")
            self.status_label.setText(message.replace("%1", str(len(self.vods))))
        else:
            self.status_label.setText(self.tr("No VODs were found for this channel."))

    @staticmethod
    def _format_date(timestamp):
        from datetime import datetime, timezone
        return datetime.fromtimestamp(timestamp, timezone.utc).strftime("%Y-%m-%d")

    def _worker_failed(self, message):
        self.status_label.setText(self.tr("Twitch operation failed: %1").replace("%1", message))

    def _worker_cancelled(self):
        self.status_label.setText(self.tr("Download cancelled."))

    def _worker_finished(self):
        completed_path = self.downloaded_path
        self.worker = None
        if completed_path:
            self.accept()
            return
        self.search_button.setEnabled(True)
        self.channel_edit.setEnabled(True)
        self.folder_edit.setEnabled(True)
        self.folder_button.setEnabled(True)
        self.download_button.setEnabled(bool(self.vods))
        self.cancel_button.setEnabled(True)
        self.cancel_button.setText(self.tr("Cancel"))
        self.progress_bar.hide()

    def _show_progress(self, percentage, title):
        self.progress_bar.show()
        self.progress_bar.setRange(0, 100 if percentage else 0)
        if percentage:
            self.progress_bar.setValue(percentage)
            text = self.tr("Downloading %1 — %2%")
            self.status_label.setText(text.replace("%1", title).replace("%2", str(percentage)))
        else:
            self.status_label.setText(self.tr("Downloading %1…").replace("%1", title))

    def cancel_or_close(self):
        if self.worker is not None and self.worker.isRunning():
            self.worker.cancel()
            self.cancel_button.setEnabled(False)
            self.status_label.setText(self.tr("Cancelling download…"))
        else:
            self.reject()

    def closeEvent(self, event):
        if self.worker is not None and self.worker.isRunning():
            self.worker.cancel()
            event.ignore()
            return
        super().closeEvent(event)
