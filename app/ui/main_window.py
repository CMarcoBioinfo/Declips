import json
from pathlib import Path

from PySide6.QtCore import QEvent, QSettings, Qt
from PySide6.QtGui import QAction, QColor, QKeySequence, QPalette, QUndoCommand, QUndoStack
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QColorDialog,
    QDialog,
    QDialogButtonBox,
    QAbstractSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QStyle,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from app.models.clip import Clip
from app.models.project import Project
from app.models.subtitle import Subtitle
from app.models.video_info import VideoInfo
from app.services.video_probe import VideoProbeWorker
from app.ui.export_dialog import ExportDialog
from app.ui.subtitle_dialog import SubtitleDialog
from app.ui.twitch_download_dialog import TwitchDownloadDialog
from app.ui.clip_list import ClipList
from app.ui.clip_preview import ClipPreview
from app.ui.video_player import VideoPlayer
from app.utils.runtime_paths import resource_path


THEMES = {
    "light": {
        "window": "#f3f5f8", "surface": "#ffffff", "text": "#20242b",
        "muted": "#687386", "accent": "#3267d5", "highlight_text": "#ffffff",
        "border": "#d3d9e3",
    },
    "dark": {
        "window": "#20242b", "surface": "#2b313b", "text": "#edf0f5",
        "muted": "#aab3c2", "accent": "#789cff", "highlight_text": "#111827",
        "border": "#424b59",
    },
    "ocean": {
        "window": "#eaf3f7", "surface": "#ffffff", "text": "#17313e",
        "muted": "#597482", "accent": "#087e9b", "highlight_text": "#ffffff",
        "border": "#bfd6df",
    },
    "forest": {
        "window": "#eef3ed", "surface": "#ffffff", "text": "#26352b",
        "muted": "#627469", "accent": "#39734b", "highlight_text": "#ffffff",
        "border": "#cbd8cc",
    },
}


class _ClipStateCommand(QUndoCommand):
    """Commande annulable qui restaure un état complet de la liste des clips."""

    def __init__(self, window, before, after, text, before_selection, after_selection):
        super().__init__(text)
        self.window = window
        self.before = tuple(before)
        self.after = tuple(after)
        self.before_selection = before_selection
        self.after_selection = after_selection

    def undo(self):
        self.window._set_clips(self.before, self.before_selection)

    def redo(self):
        self.window._set_clips(self.after, self.after_selection)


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
        self.theme = self.settings.value("ui/theme", "light", type=str)
        self.custom_themes = self._load_custom_themes()
        if self.theme not in (*THEMES, "custom") and not (
            self.theme.startswith("custom:") and self.theme[7:] in self.custom_themes
        ):
            self.theme = "light"
        self.custom_theme_name = ""
        self.custom_theme = self._theme_colors_from_settings()
        if self.theme.startswith("custom:"):
            self.custom_theme_name = self.theme.partition(":")[2]
            if self.custom_theme_name in self.custom_themes:
                self.custom_theme = dict(self.custom_themes[self.custom_theme_name])
            else:
                self.theme = "light"
                self.custom_theme_name = ""
        self.translation_file = resource_path("app", "translations", "app_fr.qm")
        if self.language == "fr" and self.translator.load(str(self.translation_file)):
            QApplication.instance().installTranslator(self.translator)

        self.brand_label = QLabel("Declips")
        self.welcome_label = QLabel()
        self.language_button = QPushButton()
        self.language_button.setFixedWidth(48)
        self.language_button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.theme_button = QPushButton("🎨")
        self.theme_button.setFixedWidth(40)
        self.theme_button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.theme_button.setObjectName("themeButton")
        self.video_path = ""
        self.video_info = None
        self.probe_error = None
        self.probe_running = False
        self.probe_worker = None
        self.video_info_label = QLabel()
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
        self.undo_stack = QUndoStack(self)
        self.undo_action = QAction(self.tr("Undo"), self)
        self.undo_action.setShortcut(QKeySequence.StandardKey.Undo)
        self.undo_action.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
        self.undo_action.triggered.connect(self._undo_focused_action)
        self.redo_action = QAction(self.tr("Redo"), self)
        self.redo_action.setShortcuts((QKeySequence.StandardKey.Redo, QKeySequence("Ctrl+Y")))
        self.redo_action.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
        self.redo_action.triggered.connect(self._redo_focused_action)
        self.addAction(self.undo_action)
        self.addAction(self.redo_action)
        self.undo_button = QToolButton(self)
        self.undo_button.setObjectName("undoButton")
        self.undo_button.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_ArrowBack))
        self.undo_button.setAutoRaise(True)
        self.redo_button = QToolButton(self)
        self.redo_button.setObjectName("redoButton")
        self.redo_button.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_ArrowForward))
        self.redo_button.setAutoRaise(True)
        self.undo_button.clicked.connect(lambda: self.undo_action.trigger())
        self.redo_button.clicked.connect(lambda: self.redo_action.trigger())
        self.undo_stack.canUndoChanged.connect(self._update_undo_actions)
        self.undo_stack.canRedoChanged.connect(self._update_undo_actions)
        QApplication.instance().focusChanged.connect(self._update_undo_actions)

        layout = QVBoxLayout()
        identity_row = QHBoxLayout()
        self.brand_label.setObjectName("brandLabel")
        self.brand_label.setStyleSheet("font-size: 18px; font-weight: 700;")
        identity_row.addWidget(self.brand_label)
        identity_row.addWidget(self.welcome_label)
        identity_row.addStretch(1)
        identity_row.addWidget(self.undo_button)
        identity_row.addWidget(self.redo_button)
        identity_row.addWidget(self.language_button)
        identity_row.addWidget(self.theme_button)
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
        workspace = QHBoxLayout()
        workspace.addWidget(self.video_player, 2)
        right_panel = QVBoxLayout()
        right_panel.addWidget(self.clip_preview, 2)
        right_panel.addWidget(self.clip_list, 1)
        workspace.addLayout(right_panel, 1)
        layout.addLayout(workspace, 1)
        self.setObjectName("mainWindow")
        self.setLayout(layout)

        self.open_video_button.clicked.connect(self.select_video)
        self.twitch_download_button.clicked.connect(self.download_twitch_vod)
        self.open_project_button.clicked.connect(self.open_project)
        self.save_project_button.clicked.connect(self.save_project)
        self.export_button.clicked.connect(self.export_clips)
        self.language_button.clicked.connect(self.switch_language)
        self.theme_button.clicked.connect(self.show_theme_menu)
        self._apply_theme()
        self.clip_list.editRequested.connect(self.edit_clip)
        self.clip_list.saveRequested.connect(self.save_clip_edit)
        self.clip_list.cancelEditRequested.connect(self.cancel_clip_edit)
        self.clip_list.previewRequested.connect(self.preview_clip)
        self.clip_list.removeRequested.connect(self.remove_clip)
        self.clip_list.editSubtitlesRequested.connect(self.edit_subtitles)
        self.clip_list.editGeneralRequested.connect(self.edit_general)
        self.video_player.timeline.markersChanged.connect(self.update_clip_add_state)
        self.clip_list.set_video_available(False)
        self._restore_preferences()
        self.update_texts()
        self._update_undo_actions()
        self.installEventFilter(self)
        for widget in self.findChildren(QWidget):
            widget.installEventFilter(self)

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
        self.theme_button.setToolTip(self.tr("Change interface theme"))
        self.theme_button.setAccessibleName(self.tr("Change interface theme"))
        self.open_video_button.setText(self.tr("Open video"))
        self.twitch_download_button.setText(self.tr("Download Twitch VOD"))
        self.open_project_button.setText(self.tr("Open project"))
        self.save_project_button.setText(self.tr("Save project"))
        self.undo_action.setText(self.tr("Undo"))
        self.redo_action.setText(self.tr("Redo"))
        self.undo_button.setToolTip(self.undo_action.text())
        self.undo_button.setAccessibleName(self.undo_action.text())
        self.redo_button.setToolTip(self.redo_action.text())
        self.redo_button.setAccessibleName(self.redo_action.text())
        self._update_undo_actions()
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
            self.tr("Edit clip boundaries"),
            self.tr("Save changes"),
            self.tr("Cancel editing"),
            self.tr("Preview clip"),
            self.tr("Remove clip"),
            self.tr("No clips"),
            self.tr("Clip actions"),
            self.tr("Subtitle actions"),
        )
        self.clip_list.edit_subtitles_button.setText(self.tr("Edit subtitles"))
        self.clip_list.edit_general_button.setText(self.tr("Edit general settings"))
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

    def _theme_colors_from_settings(self):
        """Charge la palette personnalisée héritée des anciennes versions."""
        return {
            name: self.settings.value(f"ui/theme_custom/{name}", value, type=str)
            for name, value in THEMES["light"].items()
        }

    @staticmethod
    def _valid_theme_colors(colors):
        return (
            isinstance(colors, dict)
            and set(colors) == set(THEMES["light"])
            and all(isinstance(value, str) and QColor(value).isValid() for value in colors.values())
        )

    def _load_custom_themes(self):
        """Charge les thèmes nommés sauvegardés dans les préférences Qt."""
        try:
            stored = json.loads(self.settings.value("ui/custom_themes", "{}", type=str))
        except (TypeError, ValueError):
            return {}
        if not isinstance(stored, dict):
            return {}
        return {
            name: colors for name, colors in stored.items()
            if isinstance(name, str) and name.strip() and self._valid_theme_colors(colors)
        }

    def save_custom_theme(self, name, colors):
        """Enregistre, applique et mémorise un thème personnalisé nommé."""
        name = name.strip()
        if not name:
            raise ValueError("A custom theme must have a name")
        candidate = dict(colors)
        if not self._valid_theme_colors(candidate):
            raise ValueError("A custom theme must define every color with a valid QColor value")
        self.custom_themes[name] = candidate
        self.settings.setValue("ui/custom_themes", json.dumps(self.custom_themes, ensure_ascii=False))
        self.custom_theme_name = name
        self.custom_theme = candidate
        self.set_theme(f"custom:{name}")

    def show_theme_menu(self):
        """Affiche les thèmes intégrés, enregistrés et l'option de création."""
        menu = QMenu(self)
        choices = (
            ("light", self.tr("Light")),
            ("dark", self.tr("Dark")),
            ("ocean", self.tr("Ocean")),
            ("forest", self.tr("Forest")),
        )
        for theme_id, label in choices:
            action = menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(self.theme == theme_id)
            action.triggered.connect(lambda checked=False, selected=theme_id: self.set_theme(selected))
        if self.custom_themes:
            menu.addSeparator()
            for name in sorted(self.custom_themes, key=str.casefold):
                theme_id = f"custom:{name}"
                action = menu.addAction(name)
                action.setCheckable(True)
                action.setChecked(self.theme == theme_id)
                action.triggered.connect(
                    lambda checked=False, selected=theme_id: self.set_theme(selected)
                )
            delete_menu = menu.addMenu(self.tr("Delete a custom theme…"))
            for name in sorted(self.custom_themes, key=str.casefold):
                delete_action = delete_menu.addAction(name)
                delete_action.triggered.connect(
                    lambda checked=False, selected=name: self._confirm_delete_custom_theme(selected)
                )
        menu.addSeparator()
        custom_action = menu.addAction(self.tr("Create a custom theme…"))
        custom_action.triggered.connect(self.customize_theme)
        menu.exec(self.theme_button.mapToGlobal(self.theme_button.rect().bottomLeft()))

    def _confirm_delete_custom_theme(self, name):
        """Demande confirmation avant de supprimer un thème utilisateur."""
        answer = QMessageBox.question(
            self,
            self.tr("Delete custom theme"),
            self.tr("Delete the theme ‘%s’?") % name,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.delete_custom_theme(name)

    def delete_custom_theme(self, name):
        """Supprime un thème enregistré et repasse au thème clair s'il était actif."""
        if name not in self.custom_themes:
            return False
        was_active = self.theme == f"custom:{name}"
        del self.custom_themes[name]
        self.settings.setValue("ui/custom_themes", json.dumps(self.custom_themes, ensure_ascii=False))
        if was_active:
            self.custom_theme_name = ""
            self.set_theme("light")
        return True

    def set_theme(self, theme_id, colors=None):
        """Applique et mémorise un thème intégré ou une palette personnalisée."""
        if theme_id in THEMES:
            self.custom_theme_name = ""
        elif theme_id == "custom":
            if colors is None:
                if not self.custom_theme_name:
                    raise ValueError("No saved custom theme is selected")
            else:
                candidate = dict(colors)
                if not self._valid_theme_colors(candidate):
                    raise ValueError("A custom theme must define every color with a valid QColor value")
                self.custom_theme = candidate
                for name, value in candidate.items():
                    self.settings.setValue(f"ui/theme_custom/{name}", value)
        elif theme_id.startswith("custom:") and theme_id[7:] in self.custom_themes:
            self.custom_theme_name = theme_id[7:]
            self.custom_theme = dict(self.custom_themes[self.custom_theme_name])
        else:
            raise ValueError(f"Unknown theme: {theme_id}")
        self.theme = theme_id
        self.settings.setValue("ui/theme", theme_id)
        self._apply_theme()

    def customize_theme(self):
        """Ouvre un éditeur de couleurs puis enregistre le thème sous un nom."""
        dialog = QDialog(self)
        dialog.setWindowTitle(self.tr("Customize theme"))
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel(self.tr("Theme name"), dialog))
        name_input = QLineEdit(self.custom_theme_name, dialog)
        name_input.setPlaceholderText(self.tr("e.g. My theme"))
        layout.addWidget(name_input)
        form = QFormLayout()
        color_buttons = {}
        color_labels = (
            ("window", self.tr("Window background")),
            ("surface", self.tr("Panels and controls")),
            ("text", self.tr("Text")),
            ("muted", self.tr("Secondary text")),
            ("accent", self.tr("Accent color")),
            ("border", self.tr("Borders")),
        )
        for key, label in color_labels:
            button = QPushButton(self.custom_theme[key], dialog)
            button.setProperty("themeColorKey", key)
            button.setStyleSheet(
                f"background-color: {self.custom_theme[key]}; color: "
                f"{'black' if QColor(self.custom_theme[key]).lightness() > 127 else 'white'};"
            )
            button.clicked.connect(
                lambda checked=False, color_key=key, color_button=button:
                self._choose_theme_color(color_key, color_button)
            )
            color_buttons[key] = button
            form.addRow(label, button)
        layout.addLayout(form)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, dialog
        )
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        name = name_input.text().strip()
        if not name:
            QMessageBox.warning(self, self.tr("Theme name required"), self.tr("Enter a name to save this theme."))
            return
        colors = dict(self.custom_theme)
        for key, button in color_buttons.items():
            colors[key] = button.text()
        accent = QColor(colors["accent"])
        colors["highlight_text"] = "#111827" if accent.lightness() > 150 else "#ffffff"
        self.save_custom_theme(name, colors)

    def _choose_theme_color(self, key, button):
        color = QColorDialog.getColor(QColor(self.custom_theme[key]), self, self.tr("Choose color"))
        if color.isValid():
            button.setText(color.name())
            button.setStyleSheet(
                f"background-color: {color.name()}; color: "
                f"{'black' if color.lightness() > 127 else 'white'};"
            )

    def _apply_theme(self):
        """Applique la palette Qt et les styles des contrôles à l'application."""
        colors = self.custom_theme if self.theme == "custom" or self.theme.startswith("custom:") else THEMES[self.theme]
        palette = QPalette()
        palette.setColor(QPalette.ColorRole.Window, QColor(colors["window"]))
        palette.setColor(QPalette.ColorRole.Base, QColor(colors["surface"]))
        palette.setColor(QPalette.ColorRole.AlternateBase, QColor(colors["window"]))
        palette.setColor(QPalette.ColorRole.Button, QColor(colors["surface"]))
        palette.setColor(QPalette.ColorRole.Text, QColor(colors["text"]))
        palette.setColor(QPalette.ColorRole.WindowText, QColor(colors["text"]))
        palette.setColor(QPalette.ColorRole.ButtonText, QColor(colors["text"]))
        palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(colors["muted"]))
        palette.setColor(QPalette.ColorRole.Highlight, QColor(colors["accent"]))
        palette.setColor(QPalette.ColorRole.HighlightedText, QColor(colors["highlight_text"]))
        palette.setColor(QPalette.ColorRole.Mid, QColor(colors["border"]))
        app = QApplication.instance()
        app.setPalette(palette)
        app.setStyleSheet(
            "QWidget#mainWindow { background-color: %(window)s; color: %(text)s; }"
            "QLineEdit, QPlainTextEdit, QComboBox, "
            "QListWidget, QTableWidget, QTreeWidget { background-color: %(surface)s; "
            "border: 1px solid %(border)s; border-radius: 4px; padding: 3px; }"
            "QComboBox QAbstractItemView, QAbstractItemView { "
            "background-color: %(surface)s; color: %(text)s; "
            "selection-background-color: %(accent)s; selection-color: %(highlight_text)s; "
            "border: 1px solid %(border)s; outline: 0; }"
            "QAbstractItemView::item:hover, QAbstractItemView::item:selected, "
            "QMenu::item:hover, QMenu::item:selected { "
            "background-color: %(accent)s; color: %(highlight_text)s; }"
            "QMenu { background-color: %(surface)s; color: %(text)s; "
            "border: 1px solid %(border)s; padding: 3px; }"
            "QMenu::item { background-color: transparent; color: %(text)s; padding: 5px 24px; }"
            "QMenu::item:disabled, QAbstractItemView::item:disabled { color: %(muted)s; }"
            "QMenu::separator { height: 1px; background: %(border)s; margin: 4px 8px; }"
            "QPushButton, QToolButton { background-color: %(surface)s; border: 1px solid %(border)s; "
            "border-radius: 4px; padding: 5px 8px; }"
            "QPushButton:hover, QToolButton:hover { border-color: %(accent)s; }"
            "QPushButton:pressed, QToolButton:pressed { background-color: %(accent)s; "
            "color: %(highlight_text)s; }"
            "QPushButton:disabled, QToolButton:disabled { color: %(muted)s; }"
            "QHeaderView::section, QGroupBox { background-color: %(window)s; border-color: %(border)s; }"
            % colors
        )
        self.setStyleSheet("")
        self.video_player.playback_speed_delegate.set_theme_colors(colors)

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
        self.undo_stack.clear()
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
        default_path = str(Path(self.video_path).with_suffix(".declips.json"))
        file_path, _ = QFileDialog.getSaveFileName(
            self,
            self.tr("Save project"),
            default_path,
            self.tr("Declips projects (*.declips.json *.declic.json *.json);;All files (*)"),
        )
        if not file_path:
            return
        if not file_path.lower().endswith(".json"):
            file_path += ".declips.json"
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
            self.tr("Declips projects (*.declips.json *.declic.json *.json);;All files (*)"),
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

        self.undo_stack.clear()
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
                           clip.overlays, clip.dual_region, clip.camera_region, clip.gameplay_region, clip.video_views,
                           clip.layer_order)
        orientation = dialog.orientation_combo.currentData()
        self.settings.setValue("subtitles/export_orientation", orientation)
        return updated, orientation

    def _save_export_clip(self, original, updated):
        """Conserve les modifications du dialogue d’export dans le projet."""
        if original not in self.clips:
            return
        self._replace_clip(original, updated, self.tr("Edit clip"))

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
        dialog.accepted.connect(lambda: self._save_subtitle_edit(clip, dialog))
        dialog.open()

    def _save_subtitle_edit(self, clip, dialog):
        """Applique les changements du dialogue de sous-titres accepté."""
        self.settings.setValue("subtitles/export_orientation", dialog.orientation_combo.currentData())
        dialog_clip = getattr(dialog, "clip", None)
        updated = (dialog_clip if isinstance(dialog_clip, Clip) else
                   Clip(clip.start_ms, clip.end_ms, clip.number, dialog.subtitles,
                        clip.subtitle_font_size, clip.subtitle_position,
                        clip.portrait_composition, clip.landscape_composition,
                        clip.subtitle_x, clip.subtitle_y, clip.subtitle_font_family,
                        clip.overlays, clip.dual_region, clip.camera_region, clip.gameplay_region, clip.video_views,
                        clip.layer_order))
        self._replace_clip(clip, updated, self.tr("Edit subtitles and settings"))

    def edit_general(self, clip=None):
        """Ouvre directement l'onglet Général de l'éditeur du clip choisi."""
        self.edit_subtitles(clip, initial_tab=1)

    def _selected_clip(self):
        item = self.clip_list.items.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def _update_undo_actions(self, *_args):
        """Synchronise les boutons avec la disponibilité des commandes."""
        editing_boundaries = self.editing_clip is not None
        editor = self._focused_text_editor()
        can_undo = (self.undo_stack.canUndo() or
                    (editor is not None and self._text_editor_has_undo(editor))) and not editing_boundaries
        can_redo = (self.undo_stack.canRedo() or
                    (editor is not None and self._text_editor_has_redo(editor))) and not editing_boundaries
        self.undo_action.setEnabled(can_undo)
        self.redo_action.setEnabled(can_redo)
        self.undo_button.setEnabled(can_undo)
        self.redo_button.setEnabled(can_redo)
        self.undo_action.setText(self.tr("Undo") if not can_undo else
                                 f'{self.tr("Undo")} {self.undo_stack.undoText()}')
        self.redo_action.setText(self.tr("Redo") if not can_redo else
                                 f'{self.tr("Redo")} {self.undo_stack.redoText()}')
        self.undo_button.setToolTip(self.undo_action.text())
        self.redo_button.setToolTip(self.redo_action.text())

    def _selection_index(self):
        clip = self._selected_clip()
        return self.clips.index(clip) if clip in self.clips else -1

    def _focused_text_editor(self):
        focused = QApplication.focusWidget()
        if focused is not None and focused.window() is not self.window():
            return None
        if isinstance(focused, QAbstractSpinBox):
            return focused.lineEdit()
        if isinstance(focused, (QLineEdit, QPlainTextEdit)):
            return focused
        return None

    @staticmethod
    def _text_editor_has_undo(editor):
        return (editor.document().isUndoAvailable()
                if isinstance(editor, QPlainTextEdit) else editor.isUndoAvailable())

    @staticmethod
    def _text_editor_has_redo(editor):
        return (editor.document().isRedoAvailable()
                if isinstance(editor, QPlainTextEdit) else editor.isRedoAvailable())

    def _undo_focused_action(self):
        editor = self._focused_text_editor()
        if editor is not None and self._text_editor_has_undo(editor):
            editor.undo()
            return
        self.undo_stack.undo()

    def _redo_focused_action(self):
        editor = self._focused_text_editor()
        if editor is not None and self._text_editor_has_redo(editor):
            editor.redo()
            return
        self.undo_stack.redo()

    def eventFilter(self, watched, event):
        """Route undo/redo keys consistently when a child widget has focus."""
        if event.type() == QEvent.Type.KeyPress and watched.window() is self.window():
            pressed = QKeySequence(event.keyCombination())
            matches_undo = any(
                shortcut.matches(pressed) == QKeySequence.SequenceMatch.ExactMatch
                for shortcut in self.undo_action.shortcuts()
            )
            matches_redo = any(
                shortcut.matches(pressed) == QKeySequence.SequenceMatch.ExactMatch
                for shortcut in self.redo_action.shortcuts()
            )
            if matches_undo or matches_redo:
                editor = self._focused_text_editor()
                if editor is None or not (
                    self._text_editor_has_undo(editor) if matches_undo
                    else self._text_editor_has_redo(editor)
                ):
                    action = self.undo_action if matches_undo else self.redo_action
                    if action.isEnabled():
                        action.trigger()
                        return True
        return super().eventFilter(watched, event)

    def _set_clips(self, clips, selection_index=-1):
        """Restaure les clips dans le modèle et la liste visible."""
        clips = list(clips)
        active_preview = self.clip_preview.active_clip
        if active_preview is not None and active_preview not in clips:
            self.clip_preview.stop()
        self.clips = clips
        self.clip_list.clear()
        for clip in self.clips:
            self.clip_list.add_clip(clip)
        if 0 <= selection_index < len(self.clips):
            self.clip_list.select_clip(self.clips[selection_index])
        else:
            self.clip_list.items.setCurrentRow(-1)
        self.export_button.setEnabled(bool(self.video_path and self.clips))

    def _record_clip_state(self, before, text, before_selection=-1, after_selection=None):
        """Enregistre un nouvel état uniquement s'il diffère de l'actuel."""
        after = tuple(self.clips)
        if tuple(before) == after:
            return
        if after_selection is None:
            selected = self._selected_clip()
            after_selection = self.clips.index(selected) if selected in self.clips else -1
        self.undo_stack.push(_ClipStateCommand(
            self, before, after, text, before_selection, after_selection
        ))

    def _replace_clip(self, old_clip, new_clip, command_text=None):
        if old_clip not in self.clips:
            return
        before = tuple(self.clips)
        before_selection = self._selection_index()
        self.clips[self.clips.index(old_clip)] = new_clip
        self.clip_list.replace_clip(old_clip, new_clip)
        if command_text:
            self._record_clip_state(before, command_text, before_selection)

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
        before = tuple(self.clips)
        before_selection = self._selection_index()
        clip = Clip(start_ms, end_ms, len(self.clips) + 1)
        self.clips.append(clip)
        self.clip_list.add_clip(clip)
        self.export_button.setEnabled(True)
        self._record_clip_state(before, self.tr("Add clip"), before_selection)
        timeline.reset_markers()

    def edit_clip(self, clip):
        """Charge les bornes d'un clip dans la frise sans créer de doublon."""
        if clip not in self.clips or not self.video_path:
            return
        self.editing_clip = clip
        self.clip_list.set_editing(True, True)
        self._update_undo_actions()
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
        before = tuple(self.clips)
        before_selection = self._selection_index()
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
                             overlays, clip.dual_region, clip.camera_region, clip.gameplay_region, clip.video_views,
                             tuple(layer for layer in clip.layer_order
                                   if layer[0] == "subtitle" or layer[1] < len(overlays)))
        index = self.clips.index(clip)
        self.clips[index] = updated_clip
        self.clip_list.replace_clip(clip, updated_clip)
        self._record_clip_state(before, self.tr("Edit clip boundaries"), before_selection)
        self.editing_clip = None
        self.clip_list.set_editing(False)
        timeline.reset_markers()
        self._update_undo_actions()

    def cancel_clip_edit(self):
        """Abandonne les bornes modifiées sans toucher au clip original."""
        if self.editing_clip is None:
            return
        self.editing_clip = None
        self.clip_list.set_editing(False)
        self.video_player.timeline.reset_markers()
        self._update_undo_actions()

    def preview_clip(self, clip):
        """Met la VOD en pause sans la déplacer et lit le clip à côté."""
        if not self.video_path or clip not in self.clips:
            return
        self.video_player.pause()
        self.clip_preview.play_clip(clip)

    def remove_clip(self, clip):
        """Retire de la liste le segment sélectionné."""
        if clip in self.clips:
            before = tuple(self.clips)
            before_selection = self._selection_index()
            if self.clip_preview.active_clip == clip:
                self.clip_preview.stop()
            self.clips.remove(clip)
            self.clip_list.remove_clip(clip)
            self.clips = [
                Clip(item.start_ms, item.end_ms, number, item.subtitles,
                     item.subtitle_font_size, item.subtitle_position,
                     item.portrait_composition, item.landscape_composition,
                     item.subtitle_x, item.subtitle_y, item.subtitle_font_family,
                     item.overlays, item.dual_region, item.camera_region, item.gameplay_region, item.video_views,
                     item.layer_order)
                for number, item in enumerate(self.clips, start=1)
            ]
            self.clip_list.clear()
            for item in self.clips:
                self.clip_list.add_clip(item)
            self.clip_list.items.setCurrentRow(-1)
            self.export_button.setEnabled(bool(self.video_path and self.clips))
            self._record_clip_state(before, self.tr("Remove clip"), before_selection, -1)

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


