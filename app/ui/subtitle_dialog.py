"""Édition manuelle des textes et des horaires de sous-titres."""

import json
import re
from pathlib import Path

from PySide6.QtCore import QEvent, QSettings, Signal, Qt, QUrl, QTimer, QSize
from PySide6.QtGui import QAction, QColor, QFontDatabase, QGuiApplication, QKeySequence, QUndoCommand, QUndoStack
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink
from PySide6.QtWidgets import (
    QApplication,
    QHeaderView,
    QDialog,
    QFileDialog,
    QColorDialog,
    QDialogButtonBox,
    QComboBox,
    QAbstractSpinBox,
    QFormLayout,
    QGroupBox,
    QLineEdit,
    QPlainTextEdit,
    QScrollArea,
    QSizeGrip,
    QStyledItemDelegate,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QInputDialog,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QSplitter,
    QStyle,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from app.models.clip import Clip
from app.models.subtitle import Subtitle
from app.models.video_composition import VideoComposition
from app.models.video_view import VideoView
from app.ui.controls import NoWheelComboBox, NoWheelSlider, NoWheelSpinBox, WheelSlider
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

class _SubtitleTextEdit(QPlainTextEdit):
    """Éditeur multilignes : Entrée insère une ligne, Échap annule."""

    def showEvent(self, event):
        super().showEvent(event)
        # Le delegate peut afficher l'éditeur après son initialisation ; placer
        # explicitement le curseur à la fin respecte le comportement d'édition attendu.
        cursor = self.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        self.setTextCursor(cursor)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.delegate.closeEditor.emit(
                self, QStyledItemDelegate.EndEditHint.RevertModelCache
            )
            event.accept()
            return
        super().keyPressEvent(event)


class _SubtitleRowHeader(QHeaderView):
    """Autorise le réordonnancement uniquement depuis les numéros de lignes."""

    rowMoveRequested = Signal(int, int)

    def __init__(self, parent=None):
        super().__init__(Qt.Orientation.Vertical, parent)
        self._pressed_row = -1
        self._press_position = None
        self._dragging_row = False
        self.setSectionsClickable(True)
        self.setSectionsMovable(False)
        self.setFixedWidth(34)
        self.setDefaultAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setStyleSheet(
            "QHeaderView { background: palette(window); }"
            "QHeaderView::section { background-color: palette(window); "
            "color: palette(text); border: 0; border-bottom: 1px solid palette(mid); "
            "padding: 0 4px; font-weight: 600; }"
            "QHeaderView::section:hover { background-color: palette(alternate-base); }"
        )

    def mousePressEvent(self, event):
        self._pressed_row = self.logicalIndexAt(event.position().toPoint().y())
        self._press_position = event.position().toPoint()
        self._dragging_row = False
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if (self._pressed_row >= 0 and self._press_position is not None
                and event.buttons() & Qt.MouseButton.LeftButton
                and (event.position().toPoint() - self._press_position).manhattanLength()
                >= QApplication.startDragDistance()):
            self._dragging_row = True
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._dragging_row and event.button() == Qt.MouseButton.LeftButton:
            target = self.logicalIndexAt(event.position().toPoint().y())
            if target < 0 and event.position().toPoint().y() >= self.height():
                target = self.count() - 1
            if 0 <= target < self.count() and target != self._pressed_row:
                self.rowMoveRequested.emit(self._pressed_row, target)
            event.accept()
        else:
            super().mouseReleaseEvent(event)
        self._pressed_row = -1
        self._press_position = None
        self._dragging_row = False


class _SubtitleHorizontalHeader(QHeaderView):
    """Header gardant la colonne Couleur fixe et étirant celle du texte."""

    def __init__(self, parent=None):
        super().__init__(Qt.Orientation.Horizontal, parent)
        self._stretch_last_section_requested = False
        # La dernière vraie colonne est la couleur, dont la largeur est fixe.
        # Le tableau reporte donc l’espace disponible sur le texte.
        super().setStretchLastSection(False)

    def setStretchLastSection(self, stretch):
        self._stretch_last_section_requested = bool(stretch)
        super().setStretchLastSection(False)

    def stretchLastSection(self):
        return self._stretch_last_section_requested


class _SubtitleTable(QTableWidget):
    """Tableau dont les lignes se réordonnent depuis leur en-tête numéroté."""

    rowMoveRequested = Signal(int, int)

    def __init__(self, parent=None):
        super().__init__(0, 5, parent)
        self.row_header = _SubtitleRowHeader(self)
        self.setVerticalHeader(self.row_header)
        self.setHorizontalHeader(_SubtitleHorizontalHeader(self))
        self.row_header.rowMoveRequested.connect(self.rowMoveRequested)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.columnCount() < 6:
            return
        # Garder la colonne Couleur à sa largeur choisie et utiliser l’espace
        # libre pour la colonne la plus utile : le texte multilignes.
        other_width = sum(
            self.columnWidth(column)
            for column in range(self.columnCount())
            if column != 2 and not self.isColumnHidden(column)
        )
        available = max(40, self.viewport().width() - other_width)
        if available != self.columnWidth(2):
            self.setColumnWidth(2, available)


class _MultilineDelegate(QStyledItemDelegate):
    """Fournit un éditeur multilignes sans agrandir les lignes au repos."""

    def createEditor(self, parent, option, index):
        editor = _SubtitleTextEdit(parent)
        editor.delegate = self
        editor.setTabChangesFocus(True)
        return editor

    def setEditorData(self, editor, index):
        editor.setPlainText(index.data() or "")

    def setModelData(self, editor, model, index):
        model.setData(index, editor.toPlainText())


_COMPOSITION_PRESETS = (
    ("Portrait — blurred", "portrait", "blur", 1.0, 0.5, 0.5, 0.0),
    ("Portrait — black background", "portrait", "solid", 1.0, 0.5, 0.5, 0.0),
    ("Portrait — fill frame", "portrait", "crop", 1.0, 0.5, 0.5, 0.0),
    ("Landscape — blurred", "landscape", "blur", 1.0, 0.5, 0.5, 0.0),
    ("Landscape — fill frame", "landscape", "crop", 1.0, 0.5, 0.5, 0.0),
)


class _DialogStateCommand(QUndoCommand):
    """Restaure un instantané complet du brouillon du dialogue."""

    def __init__(self, dialog, before, after, text):
        super().__init__(text)
        self.dialog = dialog
        self.before = before
        self.after = after
        self._first_redo = True

    def undo(self):
        self.dialog._restore_edit_state(self.before)

    def redo(self):
        if self._first_redo:
            self._first_redo = False
            return
        self.dialog._restore_edit_state(self.after)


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
        self.setWindowFlags(
            Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint
        )
        self._title_drag_offset = None
        self.title_bar = QWidget(self)
        title_layout = QHBoxLayout(self.title_bar)
        title_layout.setContentsMargins(12, 5, 8, 5)
        self.title_label = QLabel(self.title_bar)
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.title_maximize_button = QToolButton(self.title_bar)
        self.title_maximize_button.setObjectName("subtitleEditorMaximizeButton")
        self.title_maximize_button.setIcon(
            self.style().standardIcon(QStyle.StandardPixmap.SP_TitleBarMaxButton)
        )
        self.title_maximize_button.setToolTip(self.tr("Maximize"))
        self.title_maximize_button.clicked.connect(self._toggle_maximized)
        self.title_close_button = QToolButton(self.title_bar)
        self.title_close_button.setObjectName("subtitleEditorCloseButton")
        self.title_close_button.setIcon(
            self.style().standardIcon(QStyle.StandardPixmap.SP_TitleBarCloseButton)
        )
        self.title_close_button.setToolTip(self.tr("Close"))
        self.title_close_button.clicked.connect(self.reject)
        title_layout.addWidget(self.title_label, 1)
        title_layout.addWidget(self.title_maximize_button)
        title_layout.addWidget(self.title_close_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.title_bar)
        self.content_layout = QVBoxLayout()
        layout.addLayout(self.content_layout, 1)
        self.size_grip = QSizeGrip(self)
        self.size_grip.setFixedSize(16, 16)
        layout.addWidget(self.size_grip, 0, Qt.AlignmentFlag.AlignRight)
        self.title_bar.installEventFilter(self)
        self.title_label.installEventFilter(self)
        self._update_title_maximize_button()
        self.undo_stack = QUndoStack(self)
        self.undo_stack.setUndoLimit(500)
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
        self.undo_stack.canUndoChanged.connect(self._update_dialog_undo_actions)
        self.undo_stack.canRedoChanged.connect(self._update_dialog_undo_actions)
        QApplication.instance().focusChanged.connect(self._update_dialog_undo_actions)
        self._update_dialog_undo_actions()
        self.installEventFilter(self)
        for widget in self.findChildren(QWidget):
            widget.installEventFilter(self)
        self._undo_capture_timer = QTimer(self)
        self._undo_capture_timer.setSingleShot(True)
        self._undo_capture_timer.setInterval(180)
        self._undo_capture_timer.timeout.connect(self._capture_edit_state)
        self._restoring_edit_state = False
        self._last_edit_state = None
        self.subtitles = tuple(subtitles)
        self.source = source
        self.clip = clip
        self.settings = getattr(parent, "settings", None) or QSettings()
        self.default_font_size = self.settings.value("subtitles/font_size", 30, type=int)
        self.default_position = self.settings.value("subtitles/position", "bottom", type=str)
        from app.utils.custom_fonts import load_custom_fonts
        self._custom_font_paths = load_custom_fonts(self.settings)
        self.default_font_family = getattr(
            clip, "subtitle_font_family",
            self.settings.value("subtitles/font_family", "DejaVu Sans", type=str),
        )
        saved_color = QColor(self.settings.value("subtitles/color", "#FFFFFF", type=str))
        self.default_subtitle_color = saved_color.name().upper() if saved_color.isValid() else "#FFFFFF"
        self.transcription_worker = None
        self._overlay_image = None
        self.tabs = QTabWidget(self)
        self.subtitles_page = QWidget(self.tabs)
        self.general_page = QWidget(self.tabs)
        self.subtitles_layout = QVBoxLayout(self.subtitles_page)
        self.general_page_layout = QVBoxLayout(self.general_page)
        self.general_scroll = QScrollArea(self.general_page)
        self.general_scroll.setWidgetResizable(True)
        self.general_content = QWidget(self.general_scroll)
        self.general_layout = QVBoxLayout(self.general_content)
        self.general_scroll.setWidget(self.general_content)
        self.general_page_layout.addWidget(self.general_scroll)
        self.tabs.addTab(self.subtitles_page, self.tr("Subtitles"))
        self.tabs.addTab(self.general_page, self.tr("General"))
        self.content_layout.addWidget(self.tabs, 1)
        self.tabs.setCurrentIndex(max(0, min(initial_tab, self.tabs.count() - 1)))
        self.video_widget = VideoDisplayWidget(self.subtitles_page, minimum_size=(480, 160))
        self.general_video_widget = VideoDisplayWidget(self.general_content, minimum_size=(320, 220))
        self.source_video_widget = VideoDisplayWidget(self.general_content, minimum_size=(320, 220))
        self.subtitle_preview_zoom = self._make_preview_zoom_controls(
            self.video_widget, self.subtitles_page
        )
        self.source_preview_zoom = self._make_preview_zoom_controls(
            self.source_video_widget, self.general_content
        )
        self.output_preview_zoom = self._make_preview_zoom_controls(
            self.general_video_widget, self.general_content
        )
        self.player = QMediaPlayer(self)
        self.audio_output = QAudioOutput(self)
        self.video_sink = QVideoSink(self)
        self.player.setAudioOutput(self.audio_output)
        self.player.setVideoSink(self.video_sink)
        self.video_sink.videoFrameChanged.connect(self._set_preview_frame)
        self.video_sink.videoFrameChanged.connect(self._update_zone_quality_status)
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
        self.general_preview_status = QLabel(self.tr("Clip preview"), self.general_content)
        self.general_preview_button = QPushButton(self.tr("Play preview"), self.general_content)
        self.zone_quality_status = QLabel(self.tr("Select a zone to see its source and output resolution."), self.general_content)
        self.zone_quality_status.setWordWrap(True)
        self.zone_quality_status.setObjectName("zoneQualityStatus")
        self.general_preview_button.clicked.connect(self._toggle_preview)
        self.general_timeline = VideoTimeline(self.general_content)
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
        duration = clip.duration_ms if clip else 0
        self.subtitle_timeline.set_duration(duration)
        self.general_timeline.set_duration(duration)
        self.subtitle_timeline.jump_seconds_combo.currentIndexChanged.connect(
            self._sync_preview_timeline_jump
        )
        general_preview_controls = QHBoxLayout()
        general_preview_controls.addWidget(self.general_preview_status, 1)
        general_preview_controls.addWidget(self.general_preview_button)
        self.general_layout.addLayout(general_preview_controls)
        self.general_layout.addWidget(self.general_timeline)
        self.preview_splitter = QSplitter(Qt.Orientation.Horizontal, self.general_content)
        self.source_preview_panel = QWidget(self.preview_splitter)
        source_preview_column = QVBoxLayout(self.source_preview_panel)
        self.source_preview_title = QLabel(self.tr("1. Source — draw the area to keep"), self.source_preview_panel)
        self.source_preview_title.setObjectName("sourcePreviewTitle")
        source_preview_column.addWidget(self.source_preview_title)
        source_zoom_row = QHBoxLayout()
        source_zoom_row.addWidget(QLabel(self.tr("Preview zoom"), self.source_preview_panel))
        source_zoom_row.addWidget(self.source_preview_zoom[0], 1)
        source_zoom_row.addWidget(self.source_preview_zoom[1])
        source_preview_column.addLayout(source_zoom_row)
        source_preview_column.addWidget(self.source_video_widget, 1)
        self.composition_preview_panel = QWidget(self.preview_splitter)
        composition_preview_column = QVBoxLayout(self.composition_preview_panel)
        self.composition_preview_title = QLabel(self.tr("2. Output — drag to move, corner handle to resize"), self.composition_preview_panel)
        self.composition_preview_title.setObjectName("compositionPreviewTitle")
        composition_preview_column.addWidget(self.composition_preview_title)
        output_zoom_row = QHBoxLayout()
        output_zoom_row.addWidget(QLabel(self.tr("Preview zoom"), self.composition_preview_panel))
        output_zoom_row.addWidget(self.output_preview_zoom[0], 1)
        output_zoom_row.addWidget(self.output_preview_zoom[1])
        composition_preview_column.addLayout(output_zoom_row)
        composition_preview_column.addWidget(self.general_video_widget, 1)
        self.preview_splitter.addWidget(self.source_preview_panel)
        self.preview_splitter.addWidget(self.composition_preview_panel)
        self.preview_splitter.setStretchFactor(0, 1)
        self.preview_splitter.setStretchFactor(1, 1)
        self.preview_splitter.setChildrenCollapsible(False)
        self.general_layout.addWidget(self.preview_splitter, 1)
        self.general_layout.addWidget(self.zone_quality_status)
        preview_controls = QHBoxLayout()
        preview_controls.addWidget(self.preview_status, 1)
        preview_controls.addWidget(QLabel(self.tr("Preview zoom"), self.subtitles_page))
        preview_controls.addWidget(self.subtitle_preview_zoom[0])
        preview_controls.addWidget(self.subtitle_preview_zoom[1])
        preview_controls.addWidget(self.preview_button)
        self.subtitles_layout.insertLayout(0, preview_controls)
        self.subtitles_layout.insertWidget(1, self.subtitle_timeline)
        self.orientation_combo = NoWheelComboBox(self.general_page)
        self.subtitle_options_tabs = QTabWidget(self.subtitles_page)
        self.subtitle_style_page = QWidget(self.subtitle_options_tabs)
        self.subtitle_style_scroll = QScrollArea(self.subtitle_style_page)
        self.subtitle_style_scroll.setWidgetResizable(True)
        self.subtitle_style_content = QWidget(self.subtitle_style_scroll)
        self.subtitle_style_layout = QVBoxLayout(self.subtitle_style_content)
        self.subtitle_style_scroll.setWidget(self.subtitle_style_content)
        style_page_layout = QVBoxLayout(self.subtitle_style_page)
        style_page_layout.setContentsMargins(0, 0, 0, 0)
        style_page_layout.addWidget(self.subtitle_style_scroll)
        self.overlay_page = QWidget(self.subtitle_options_tabs)
        self.overlay_scroll = QScrollArea(self.overlay_page)
        self.overlay_scroll.setWidgetResizable(True)
        self.overlay_content = QWidget(self.overlay_scroll)
        self.overlay_page_layout = QVBoxLayout(self.overlay_page)
        self.overlay_page_layout.setContentsMargins(0, 0, 0, 0)
        self.overlay_page_layout.addWidget(self.overlay_scroll)
        self.overlay_controls = QVBoxLayout(self.overlay_content)
        self.overlay_scroll.setWidget(self.overlay_content)
        self.subtitle_options_tabs.addTab(self.subtitle_style_page, self.tr("Text & style"))
        self.subtitle_options_tabs.addTab(self.overlay_page, self.tr("Image overlays"))
        self.font_combo = NoWheelComboBox(self.subtitle_style_content)
        self.font_combo.setEditable(False)
        available_fonts = sorted(QFontDatabase.families(), key=str.casefold)
        self.font_combo.addItems(available_fonts)
        self.add_font_button = QPushButton(self.tr("Add font…"), self.subtitle_style_content)
        if self.font_combo.findText(self.default_font_family) < 0:
            self.font_combo.addItem(self.default_font_family)
        self.font_combo.setCurrentText(self.default_font_family)
        self.subtitle_style_group = QGroupBox(
            self.tr("Global subtitle style"), self.subtitle_style_content
        )
        self.subtitle_style_group_layout = QVBoxLayout(self.subtitle_style_group)
        font_row = QHBoxLayout()
        font_row.addWidget(QLabel(self.tr("Font for subtitles"), self.subtitle_style_group))
        font_row.addWidget(self.font_combo, 1)
        self.add_font_button.setParent(self.subtitle_style_group)
        font_row.addWidget(self.add_font_button)
        self.add_font_button.clicked.connect(self._add_custom_font)
        self.subtitle_style_group_layout.addLayout(font_row)
        self.global_color_button = QPushButton(self.subtitle_style_group)
        self.global_color_button.clicked.connect(self._choose_global_color)
        color_row = QHBoxLayout()
        color_row.addWidget(QLabel(self.tr("Subtitle color"), self.subtitle_style_group))
        color_row.addWidget(self.global_color_button, 1)
        self.apply_global_color_button = QPushButton(self.tr("Apply to all"), self.subtitle_style_group)
        color_row.addWidget(self.apply_global_color_button)
        self.apply_global_color_button.clicked.connect(self.apply_color_to_all)
        self.subtitle_style_group_layout.addLayout(color_row)
        self.subtitle_style_layout.addWidget(self.subtitle_style_group)
        self.generate_button = QPushButton(self.tr("Generate subtitles"), self.subtitles_page)
        self.generate_button.setEnabled(bool(source and clip))
        self.transcription_model_combo = NoWheelComboBox(self.subtitles_page)
        self.transcription_model_combo.setObjectName("transcriptionModelCombo")
        from app.services.subtitle_transcription import TRANSCRIPTION_MODELS, TRANSCRIPTION_LANGUAGES
        for model in TRANSCRIPTION_MODELS:
            self.transcription_model_combo.addItem(model, model)
        saved_model = self.settings.value("subtitles/transcription_model", "small", type=str)
        model_index = self.transcription_model_combo.findData(saved_model)
        self.transcription_model_combo.setCurrentIndex(model_index if model_index >= 0 else 2)
        self.transcription_language_combo = NoWheelComboBox(self.subtitles_page)
        self.transcription_language_combo.setObjectName("transcriptionLanguageCombo")
        for label, language_code in TRANSCRIPTION_LANGUAGES:
            self.transcription_language_combo.addItem(self.tr(label), language_code)
        saved_language = self.settings.value("subtitles/transcription_language", "", type=str)
        language_index = self.transcription_language_combo.findData(saved_language or None)
        self.transcription_language_combo.setCurrentIndex(max(0, language_index))
        self.transcription_model_combo.setToolTip(self.tr("Larger models can be slower and use more memory."))
        self.transcription_language_combo.setToolTip(self.tr("Choose a language or let the model detect it."))
        self.generate_button.clicked.connect(self.generate_subtitles)
        self.orientation_combo.addItem(self.tr("Portrait (vertical)"), "portrait")
        self.orientation_combo.addItem(self.tr("Landscape (horizontal)"), "landscape")
        self.composition_mode = NoWheelComboBox(self.general_page)
        self.views_label = QLabel(self.tr("Select zone"), self.general_content)
        self.views_combo = NoWheelComboBox(self.general_content)
        self.add_view_button = QPushButton(self.tr("+ Add zone"), self.general_content)
        self.rename_view_button = QPushButton(self.tr("Rename zone"), self.general_content)
        self.remove_view_button = QPushButton(self.tr("Remove zone"), self.general_content)
        self.select_source_region_button = QPushButton(self.tr("Select source area"), self.general_content)
        self.select_source_region_button.setCheckable(True)
        self.select_source_region_button.setToolTip(
            self.tr("Activate this, then drag a rectangle directly on the source preview.")
        )
        self.view_layout_combo = NoWheelComboBox(self.general_content)
        self.view_layout_combo.addItem(self.tr("Stack vertically"), "vertical")
        self.view_layout_combo.addItem(self.tr("Place side by side"), "horizontal")
        self.view_layout_combo.addItem(self.tr("Main area with inset"), "inset")
        self.arrange_views_button = QPushButton(self.tr("Apply layout"), self.general_content)
        self.copy_view_button = QPushButton(self.tr("Copy view"), self.general_content)
        self.paste_view_button = QPushButton(self.tr("Paste view"), self.general_content)
        self.arrange_views_button.clicked.connect(self.arrange_views)
        self.copy_view_button.clicked.connect(self.copy_view)
        self.paste_view_button.clicked.connect(self.paste_view)

        self.video_views_group = QGroupBox(self.tr("Video views (up to 5)"), self.general_content)
        self.video_views_group.setObjectName("videoViewsGroup")
        self.video_views_group.setCheckable(False)
        self.video_views_group.setVisible(True)
        self.composition_enabled_check = self.video_views_group
        self.video_views_layout = QVBoxLayout(self.video_views_group)
        self.zone_workflow_hint = QLabel(
            self.tr("Workflow: add a zone → draw its source crop → move/resize it in the output."),
            self.video_views_group,
        )
        self.zone_workflow_hint.setWordWrap(True)
        self.video_views_layout.addWidget(self.zone_workflow_hint)
        view_select_row = QHBoxLayout()
        view_select_row.addWidget(self.views_label)
        view_select_row.addWidget(self.views_combo, 1)
        self.video_views_layout.addLayout(view_select_row)
        view_action_row = QHBoxLayout()
        view_action_row.addWidget(self.add_view_button)
        view_action_row.addWidget(self.rename_view_button)
        view_action_row.addWidget(self.remove_view_button)
        self.video_views_layout.addLayout(view_action_row)
        self.video_views_layout.addWidget(self.select_source_region_button)
        copy_view_row = QHBoxLayout()
        copy_view_row.addWidget(self.copy_view_button)
        copy_view_row.addWidget(self.paste_view_button)
        self.video_views_layout.addLayout(copy_view_row)
        arrangement_row = QHBoxLayout()
        arrangement_row.addWidget(self.view_layout_combo, 1)
        arrangement_row.addWidget(self.arrange_views_button)
        self.video_views_layout.addLayout(arrangement_row)

        self.view_controls = []
        self.view_control_value_labels = []
        self.view_controls_form = QFormLayout()
        self.view_controls_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        for title, low, high, initial in (
            ("Source left", 0, 99, 0), ("Source top", 0, 99, 0),
            ("Source width", 1, 100, 100), ("Source height", 1, 100, 100),
            ("Output left", 0, 99, 0), ("Output top", 0, 99, 0),
            ("Output width", 1, 100, 100), ("Output height", 1, 100, 100),
        ):
            slider = NoWheelSlider(Qt.Orientation.Horizontal, self.general_content)
            slider.setRange(low, high)
            slider.setValue(initial)
            slider.valueChanged.connect(self._view_control_changed)
            slider.valueChanged.connect(self._schedule_edit_state_capture)
            self.view_controls.append(slider)
            value_label = QLabel(f"{initial}%", self.general_content)
            value_label.setMinimumWidth(38)
            self.view_control_value_labels.append(value_label)
            slider_row = QHBoxLayout()
            slider_row.addWidget(slider, 1)
            slider_row.addWidget(value_label)
            self.view_controls_form.addRow(self.tr(title), slider_row)
        self.video_views_layout.addLayout(self.view_controls_form)
        self.video_views_group.setMinimumWidth(0)
        self.general_layout.addWidget(self.video_views_group)
        self.general_layout.insertWidget(2, self.video_views_group)
        self.views_combo.currentIndexChanged.connect(self._select_view)
        self.general_video_widget.videoViewSelected.connect(self.views_combo.setCurrentIndex)
        self.general_video_widget.videoViewSelected.connect(self._select_view)
        self.general_video_widget.videoViewChanged.connect(self._video_view_dragged)
        self.source_video_widget.videoSourceRegionChanged.connect(self._source_region_selected)
        self.add_view_button.clicked.connect(self.add_view)
        self.rename_view_button.clicked.connect(self.rename_view)
        self.remove_view_button.clicked.connect(self.remove_view)
        self.select_source_region_button.toggled.connect(self._source_region_selection_toggled)
        self.overlay_add_button = QPushButton(self.tr("Add image/GIF overlay"), self.subtitles_page)
        self.overlay_add_button.clicked.connect(self.add_overlay)
        self.overlay_remove_button = QPushButton(self.tr("Remove overlay"), self.subtitles_page)
        self.overlay_remove_button.clicked.connect(self.remove_overlays)
        self._overlay_rows = {}
        self._table_update_guard = False
        self.overlay_x_slider = NoWheelSlider(Qt.Orientation.Horizontal, self.overlay_content)
        self.overlay_y_slider = NoWheelSlider(Qt.Orientation.Horizontal, self.overlay_content)
        self.overlay_width_slider = NoWheelSlider(Qt.Orientation.Horizontal, self.overlay_content)
        self.video_widget.overlayPositionChanged.connect(self._schedule_edit_state_capture)
        for slider, value in ((self.overlay_x_slider, 80), (self.overlay_y_slider, 12),
                              (self.overlay_width_slider, 18)):
            slider.setRange(1, 99)
            slider.setValue(value)
            slider.valueChanged.connect(self._overlay_position_changed)
        self.overlay_controls = self.overlay_content.layout()
        for title, slider in (("Overlay X", self.overlay_x_slider),
                              ("Overlay Y", self.overlay_y_slider),
                              ("Overlay width", self.overlay_width_slider)):
            row = QHBoxLayout()
            row.addWidget(QLabel(self.tr(title), self.overlay_content))
            row.addWidget(slider, 1)
            self.overlay_controls.addLayout(row)
        self.overlay_hint = QLabel(
            self.tr("Select an image row, then drag it in the preview or adjust its position here."),
            self.overlay_content,
        )
        self.overlay_hint.setWordWrap(True)
        self.overlay_controls.addWidget(self.overlay_hint)
        overlay_row = QHBoxLayout()
        overlay_row.addWidget(self.overlay_add_button)
        overlay_row.addWidget(self.overlay_remove_button)
        self.overlay_controls.addLayout(overlay_row)
        self.composition_mode.addItem(self.tr("Blurred background"), "blur")
        self.composition_mode.addItem(self.tr("Solid black background"), "solid")
        self.composition_mode.addItem(self.tr("Fill frame (crop)"), "crop")
        self.zoom_slider = NoWheelSlider(Qt.Orientation.Horizontal, self.general_page)
        self.zoom_slider.setRange(100, 300)
        self.center_x_slider = NoWheelSlider(Qt.Orientation.Horizontal, self.general_page)
        self.center_x_slider.setRange(0, 100)
        self.center_y_slider = NoWheelSlider(Qt.Orientation.Horizontal, self.general_page)
        self.center_y_slider.setRange(0, 100)
        self.band_slider = NoWheelSlider(Qt.Orientation.Horizontal, self.general_page)
        self.band_slider.setRange(0, 45)
        self.subtitle_x_slider = NoWheelSlider(Qt.Orientation.Horizontal, self.subtitles_page)
        self.subtitle_x_slider.setRange(0, 100)
        self.subtitle_y_slider = NoWheelSlider(Qt.Orientation.Horizontal, self.subtitles_page)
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
            self.subtitle_style_layout.addLayout(row)
        self.orientation_combo.currentIndexChanged.connect(self._load_composition)
        for control in (self.composition_mode, self.zoom_slider, self.center_x_slider,
                        self.center_y_slider, self.band_slider):
            signal = control.currentIndexChanged if isinstance(control, QComboBox) else control.valueChanged
            signal.connect(self._composition_changed)
        self.video_widget.subtitlePositionChanged.connect(self._subtitle_dragged)
        self.video_widget.overlaySelected.connect(self._select_overlay_from_preview)
        self.video_widget.subtitlePositionChanged.connect(self._schedule_edit_state_capture)
        self.video_widget.overlayPositionChanged.connect(self._overlay_dragged)
        self.video_widget.overlayPositionChanged.connect(self._schedule_edit_state_capture)
        self.video_widget.overlayWidthChanged.connect(self._overlay_width_dragged)
        self.video_widget.overlayWidthChanged.connect(self._schedule_edit_state_capture)
        self.font_combo.currentTextChanged.connect(self._font_changed)
        self.table = _SubtitleTable(self.subtitles_page)
        self.table.setColumnCount(6)
        reorder_tooltip = self.tr("Drag a row by its number on the left to change its order.")
        self.table.setToolTip(reorder_tooltip)
        self.table.verticalHeader().setToolTip(reorder_tooltip)
        self.table.setHorizontalHeaderLabels((
            self.tr("Start (HH:MM:SS.mmm)"), self.tr("End (HH:MM:SS.mmm)"),
            self.tr("Subtitle text"), self.tr("Size"), self.tr("Font"), self.tr("Color"),
        ))
        header = self.table.horizontalHeader()
        header.setStretchLastSection(True)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        for column, width in ((0, 150), (1, 150), (3, 72), (4, 132), (5, 128)):
            self.table.setColumnWidth(column, width)
        self.table.setItemDelegateForColumn(2, _MultilineDelegate(self.table))
        self.table.itemChanged.connect(self._table_item_changed)
        self.table.itemChanged.connect(self._schedule_edit_state_capture)
        self.table.itemChanged.connect(self._refresh_preview)
        self.table.currentCellChanged.connect(self._table_selection_changed)
        self.table.rowMoveRequested.connect(self._move_table_row)
        self.subtitle_x_slider.valueChanged.connect(self._subtitle_position_changed)
        self.subtitle_y_slider.valueChanged.connect(self._subtitle_position_changed)
        for slider in (self.zoom_slider, self.center_x_slider, self.center_y_slider,
                       self.band_slider, self.subtitle_x_slider, self.subtitle_y_slider,
                       self.overlay_x_slider, self.overlay_y_slider, self.overlay_width_slider):
            slider.valueChanged.connect(self._schedule_edit_state_capture)
        for control in (self.composition_mode, self.orientation_combo):
            control.currentIndexChanged.connect(self._schedule_edit_state_capture)
        self.font_combo.currentTextChanged.connect(self._schedule_edit_state_capture)
        self.position_preset_combo.currentIndexChanged.connect(self._position_preset_changed)
        self.editor_splitter = QSplitter(Qt.Orientation.Vertical, self.subtitles_page)
        self.editor_splitter.addWidget(self.video_widget)
        self.editor_splitter.addWidget(self.table)
        self.editor_splitter.setStretchFactor(0, 3)
        self.editor_splitter.setStretchFactor(1, 2)
        # Garantir assez de hauteur pour conserver un aperçu utilisable, même
        # lorsque la fenêtre est ouverte à sa taille minimale.
        self.editor_splitter.setMinimumHeight(140)
        self.subtitles_layout.addWidget(self.editor_splitter, 1)
        buttons = QHBoxLayout()
        self.add_button = QPushButton(self.tr("Add subtitle"), self.subtitles_page)
        self.remove_button = QPushButton(self.tr("Remove selected"), self.subtitles_page)
        buttons.addWidget(self.add_button)
        buttons.addWidget(self.remove_button)
        buttons.addWidget(self.generate_button)
        buttons.addStretch(1)
        self.subtitles_layout.addLayout(buttons)
        transcription_options = QHBoxLayout()
        transcription_options.addWidget(QLabel(self.tr("Model"), self.subtitles_page))
        transcription_options.addWidget(self.transcription_model_combo)
        transcription_options.addWidget(QLabel(self.tr("Language"), self.subtitles_page))
        transcription_options.addWidget(self.transcription_language_combo)
        transcription_options.addStretch(1)
        self.subtitles_layout.addLayout(transcription_options)
        self.subtitles_layout.addWidget(self.subtitle_options_tabs)
        global_size_row = QHBoxLayout()
        self.global_size_label = QLabel(self.tr("Apply size to all subtitles"), self.subtitles_page)
        self.global_size_spin = NoWheelSpinBox(self.subtitles_page)
        self.global_size_spin.setRange(1, 96)
        self.global_size_spin.setValue(self.default_font_size)
        self.global_size_spin.valueChanged.connect(self._schedule_edit_state_capture)
        self.apply_global_size_button = QPushButton(self.tr("Apply to all"), self.subtitles_page)
        global_size_group = QGroupBox(self.tr("Global subtitle size"), self.subtitle_style_content)
        global_size_layout = QHBoxLayout(global_size_group)
        global_size_layout.addWidget(self.global_size_label)
        global_size_layout.addWidget(self.global_size_spin)
        global_size_layout.addWidget(self.apply_global_size_button)
        self.subtitle_style_layout.addWidget(global_size_group)
        self.button_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, parent=self)
        self.button_box.button(QDialogButtonBox.StandardButton.Ok).setText(self.tr("Save subtitles"))
        self.button_box.button(QDialogButtonBox.StandardButton.Cancel).setText(self.tr("Cancel"))
        self.content_layout.addWidget(self.button_box)
        self.add_button.clicked.connect(self.add_subtitle)
        self.remove_button.clicked.connect(self.remove_selected)
        self.apply_global_size_button.clicked.connect(self.apply_size_to_all)
        font_apply_row = QHBoxLayout()
        self.apply_global_font_button = QPushButton(
            self.tr("Apply font to all subtitles"), self.subtitle_style_group
        )
        font_apply_row.addWidget(self.apply_global_font_button)
        self.subtitle_style_group_layout.addLayout(font_apply_row)
        self.subtitle_style_layout.addStretch(1)
        self.overlay_controls.addStretch(1)
        self.apply_global_font_button.clicked.connect(self.apply_font_to_all)
        self._update_global_color_button()
        self.button_box.accepted.connect(self._accept_if_valid)
        self.button_box.rejected.connect(self.reject)
        self._composition_guard = False
        self._position_controls_guard = True
        self.default_x = getattr(clip, "subtitle_x", 0.5)
        self.default_y = getattr(clip, "subtitle_y", 0.88)
        self._subtitle_custom_positions = []
        self._subtitle_positions = []
        self._layer_rows = []
        self._overlay_rows = {}
        self._preview_active_overlays = None
        self.initial_default_x = self.default_x
        self.initial_default_y = self.default_y
        self.subtitle_x_slider.setValue(round(self.default_x * 100))
        self.subtitle_y_slider.setValue(round(self.default_y * 100))
        self._position_controls_guard = False
        self.video_widget.common_subtitle_x = self.default_x
        self.video_widget.subtitle_font_family = self.default_font_family
        self.video_widget.set_overlay_drag_enabled(True)
        self.video_widget.common_subtitle_y = self.default_y
        self.video_widget.set_composition(getattr(clip, "portrait_composition", None), "portrait")
        if clip is not None:
            self._apply_clip_visual_settings()
            self._refresh_overlay_list()
        self._video_views = list(getattr(clip, "video_views", ()))
        self.views_combo.clear()
        for index, view in enumerate(self._video_views, start=1):
            name = view.name if view.name != "Zone" or len(self._video_views) == 1 else self.tr("Zone %1").replace("%1", str(index))
            self.views_combo.addItem(name, index - 1)
        self._update_view_buttons()
        self._default_position_changed = False
        self._subtitle_custom_positions = []
        self._subtitle_positions = []
        self._preview_active_overlays = None
        self._position_controls_guard = True
        initial_subtitles = self.subtitles
        initial_overlays = tuple(getattr(clip, "overlays", ()))
        self.subtitles = ()
        self._layer_rows = []
        self._overlay_rows = {}
        layer_order = (getattr(clip, "layer_order", ()) if clip is not None else ())
        if not layer_order:
            layer_order = tuple([*(('subtitle', i) for i in range(len(initial_subtitles))),
                                 *(('overlay', i) for i in range(len(initial_overlays)))])
        for kind, index in layer_order:
            if kind == "subtitle":
                subtitle = initial_subtitles[index]
                self.subtitles = (*self.subtitles, subtitle)
                self._append(subtitle.start_ms, subtitle.end_ms, subtitle.text,
                             subtitle.font_size or getattr(clip, "subtitle_font_size", self.default_font_size),
                             subtitle.position or getattr(clip, "subtitle_position", self.default_position),
                             subtitle.position_x, subtitle.position_y, subtitle.font_family,
                             subtitle.color or "#FFFFFF")
            else:
                overlay = initial_overlays[index]
                start = overlay.start_ms if overlay.start_ms is not None else 0
                end = overlay.end_ms if overlay.end_ms is not None else (clip.duration_ms if clip else 2_000)
                self._append_overlay_row(overlay, start, end)
        self._composition_guard = True
        self._position_controls_guard = True
        self.position_preset_combo.setCurrentIndex(self._nearest_position_preset(self.default_x, self.default_y))
        self._position_controls_guard = False
        self._load_composition()
        self.table.setCurrentCell(-1, -1)
        self._position_controls_guard = False
        self._refresh_preview()
        self._update_preview_subtitle(self.player.position())
        self.tabs.currentChanged.connect(self._refresh_tab_previews)
        self._last_edit_state = self._snapshot_edit_state()

        self.setWindowTitle(self.tr("Subtitle editor"))
        self.title_label.setText(self.windowTitle())
        screen = QGuiApplication.primaryScreen()
        available = screen.availableGeometry().size() if screen is not None else QSize(1200, 900)
        initial_width = max(1, min(1100, available.width() - 40))
        initial_height = max(1, min(850, available.height() - 80))
        self.setMinimumSize(min(720, initial_width), min(520, initial_height))
        saved_geometry = self.settings.value("subtitle_editor/geometry")
        restored_geometry = bool(saved_geometry and self.restoreGeometry(saved_geometry))
        if not restored_geometry:
            self.resize(initial_width, initial_height)
        if source:
            self._preview_seek_pending = True
            self.player.setSource(QUrl.fromLocalFile(str(source)))
            self.player.pause()

    def _make_preview_zoom_controls(self, widget, parent):
        """Construit un curseur de zoom d'aperçu indépendant du cadrage exporté."""
        slider = WheelSlider(Qt.Orientation.Horizontal, parent)
        slider.setRange(100, 300)
        slider.setSingleStep(10)
        slider.setPageStep(25)
        slider.setValue(100)
        slider.setToolTip(self.tr(
            "Zoom preview only; does not affect exported video. Drag the empty preview area "
            "to move it, or right-drag anywhere while zoomed; left-drag selects or edits."
        ))
        value_label = QLabel("100%", parent)
        value_label.setMinimumWidth(42)

        def update_zoom(value):
            widget.set_preview_zoom(value / 100)
            value_label.setText(f"{value}%")

        slider.valueChanged.connect(update_zoom)
        widget.previewZoomChanged.connect(slider.setValue)
        return slider, value_label

    def _update_dialog_undo_actions(self, *_args):
        editor = self._focused_text_editor()
        if hasattr(self, "undo_action"):
            can_undo = (self.undo_stack.canUndo() or
                        (editor is not None and self._text_editor_has_undo(editor)))
            self.undo_action.setEnabled(can_undo)
        if hasattr(self, "redo_action"):
            can_redo = (self.undo_stack.canRedo() or
                        (editor is not None and self._text_editor_has_redo(editor)))
            self.redo_action.setEnabled(can_redo)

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
        self._capture_edit_state()
        if self.undo_stack.canUndo():
            self.undo_stack.undo()

    def _redo_focused_action(self):
        editor = self._focused_text_editor()
        if editor is not None and self._text_editor_has_redo(editor):
            editor.redo()
            return
        self._capture_edit_state()
        if self.undo_stack.canRedo():
            self.undo_stack.redo()

    def _toggle_maximized(self):
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()
        self._update_title_maximize_button()

    def _update_title_maximize_button(self):
        if not hasattr(self, "title_maximize_button"):
            return
        maximized = self.isMaximized()
        icon = (QStyle.StandardPixmap.SP_TitleBarNormalButton if maximized
                else QStyle.StandardPixmap.SP_TitleBarMaxButton)
        self.title_maximize_button.setIcon(self.style().standardIcon(icon))
        self.title_maximize_button.setToolTip(
            self.tr("Restore") if maximized else self.tr("Maximize")
        )

    def changeEvent(self, event):
        if event.type() == QEvent.Type.WindowStateChange:
            self._update_title_maximize_button()
        super().changeEvent(event)

    def eventFilter(self, watched, event):
        """Handle the custom title bar and keyboard undo/redo shortcuts."""
        if watched in (self.title_bar, self.title_label):
            if event.type() == QEvent.Type.MouseButtonDblClick:
                if event.button() == Qt.MouseButton.LeftButton:
                    self._toggle_maximized()
                    return True
            if event.type() == QEvent.Type.MouseButtonPress:
                if event.button() == Qt.MouseButton.LeftButton and not self.isMaximized():
                    self._title_drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                    return True
            if event.type() == QEvent.Type.MouseMove and self._title_drag_offset is not None:
                if event.buttons() & Qt.MouseButton.LeftButton and not self.isMaximized():
                    self.move(event.globalPosition().toPoint() - self._title_drag_offset)
                    return True
            if event.type() == QEvent.Type.MouseButtonRelease:
                if event.button() == Qt.MouseButton.LeftButton:
                    self._title_drag_offset = None
                    return True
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

    def _is_text_editor_focused(self):
        focused = QApplication.focusWidget()
        return isinstance(focused, (QLineEdit, QPlainTextEdit)) or (
            isinstance(focused, QAbstractSpinBox) and focused.lineEdit() is not None
            and focused.lineEdit().hasFocus()
        )

    def _snapshot_edit_state(self):
        rows = []
        for row in range(self.table.rowCount()):
            overlay = self._overlay_rows.get(row)
            if overlay is not None:
                size, family, color = 0, "", "#FFFFFF"
            else:
                size = self.table.cellWidget(row, 3).value()
                family = self.table.cellWidget(row, 4).currentText()
                color = self._subtitle_row_color(self.table.cellWidget(row, 5))
            rows.append((
                self.table.item(row, 0).text(), self.table.item(row, 1).text(),
                self.table.item(row, 2).text(), size, family, color,
                self._subtitle_positions[row], self._subtitle_custom_positions[row],
                overlay, self._layer_rows[row],
            ))
        views = tuple(self._video_views)
        clip = self.clip
        overlay_values = tuple(self._overlay_rows[row] for row in sorted(self._overlay_rows))
        if self.clip is not None:
            layer_order = tuple(
                ("overlay", index) if kind == "overlay" else (kind, index)
                for kind, index in self._layer_rows
            )
        else:
            layer_order = ()
        return {
            "rows": tuple(rows), "clip": clip, "subtitles": self.subtitles,
            "overlays": overlay_values, "layer_order": layer_order,
            "default_font_size": self.default_font_size,
            "global_size": self.global_size_spin.value(),
            "default_font_family": self.default_font_family,
            "default_subtitle_color": self.default_subtitle_color,
            "default_position": self.default_position,
            "default_x": self.default_x, "default_y": self.default_y,
            "default_position_changed": self._default_position_changed,
            "composition": (self.composition_mode.currentData(), self.zoom_slider.value(),
                            self.center_x_slider.value(), self.center_y_slider.value(),
                            self.band_slider.value()),
            "orientation": self.orientation_combo.currentData(),
            "subtitle_x": self.subtitle_x_slider.value(),
            "subtitle_y": self.subtitle_y_slider.value(),
            "overlay_x": self.overlay_x_slider.value(),
            "overlay_y": self.overlay_y_slider.value(),
            "overlay_width": self.overlay_width_slider.value(),
            "view_controls": tuple(slider.value() for slider in self.view_controls),
            "views": views, "selected_view": self.views_combo.currentIndex(),
            "dual_region": self.clip.dual_region if self.clip else False,
            "camera_region": self.clip.camera_region if self.clip else None,
            "gameplay_region": self.clip.gameplay_region if self.clip else None,
        }

    def _capture_edit_state(self):
        if self._restoring_edit_state or getattr(self, "_load_state_rows", False) or self._last_edit_state is None:
            return
        current = self._snapshot_edit_state()
        if current == self._last_edit_state:
            return
        self.undo_stack.push(_DialogStateCommand(
            self, self._last_edit_state, current, self.tr("Edit settings")
        ))
        self._last_edit_state = current

    def _schedule_edit_state_capture(self, *_args):
        timer = getattr(self, "_undo_capture_timer", None)
        if not self._restoring_edit_state and timer is not None:
            timer.start()

    def _record_structural_edit(self, text="Edit subtitles"):
        self._undo_capture_timer.stop()
        before = self._last_edit_state
        after = self._snapshot_edit_state()
        if before is None or before == after:
            return
        self.undo_stack.push(_DialogStateCommand(self, before, after, self.tr(text)))
        self._last_edit_state = after

    def _restore_edit_state(self, state):
        self._restoring_edit_state = True
        self._load_state_rows = True
        self._undo_capture_timer.stop()
        self._table_update_guard = True
        self._position_controls_guard = True
        self._composition_guard = True
        self.table.setRowCount(0)
        self._overlay_rows = {}
        self._subtitle_custom_positions = []
        self._subtitle_positions = []
        self._layer_rows = []
        self._video_views = list(state["views"])
        selected_view = state["selected_view"]
        self.views_combo.setCurrentIndex(
            selected_view if 0 <= selected_view < len(self._video_views) else -1
        )
        self.clip = state["clip"]
        self.subtitles = state["subtitles"]
        self.default_font_size = state["default_font_size"]
        self.default_font_family = state["default_font_family"]
        self.default_subtitle_color = state["default_subtitle_color"]
        self.settings.setValue("subtitles/color", self.default_subtitle_color)
        self._update_global_color_button()
        self.default_position = state["default_position"]
        self.default_x, self.default_y = state["default_x"], state["default_y"]
        self._default_position_changed = state["default_position_changed"]
        for row, saved in enumerate(state["rows"]):
            start, end, text, size, family, color, position, coordinates, overlay, layer = saved
            if overlay is None:
                self._append(_parse_time(start), _parse_time(end), text, size, position,
                             coordinates[0], coordinates[1], family, color)
            else:
                self._append_overlay_row(overlay, _parse_time(start), _parse_time(end))
            self._subtitle_positions[row] = position
            self._subtitle_custom_positions[row] = coordinates
            self._layer_rows[row] = layer
        self._table_update_guard = False
        self._composition_guard = True
        self.orientation_combo.setCurrentIndex(max(0, self.orientation_combo.findData(state["orientation"])))
        mode, zoom, center_x, center_y, band = state["composition"]
        self.composition_mode.setCurrentIndex(max(0, self.composition_mode.findData(mode)))
        for slider, value in ((self.zoom_slider, zoom), (self.center_x_slider, center_x),
                              (self.center_y_slider, center_y), (self.band_slider, band),
                              (self.subtitle_x_slider, state["subtitle_x"]),
                              (self.subtitle_y_slider, state["subtitle_y"])):
            slider.setValue(value)
        self.font_combo.setCurrentText(self.default_font_family)
        self.global_size_spin.setValue(state["global_size"])
        self.subtitle_x_slider.setValue(state["subtitle_x"])
        self.subtitle_y_slider.setValue(state["subtitle_y"])
        self.overlay_x_slider.setValue(state["overlay_x"])
        self.overlay_y_slider.setValue(state["overlay_y"])
        self.overlay_width_slider.setValue(state["overlay_width"])
        for slider, value, label in zip(
            self.view_controls, state["view_controls"], self.view_control_value_labels
        ):
            slider.setValue(value)
            label.setText(f"{value}%")
        self._position_controls_guard = False
        self._table_update_guard = False
        if self.clip is not None:
            self.clip = Clip(
                self.clip.start_ms, self.clip.end_ms, self.clip.number, self.subtitles,
                self.default_font_size, self.clip.subtitle_position,
                self.clip.portrait_composition, self.clip.landscape_composition,
                self.default_x, self.default_y, self.default_font_family,
                state["overlays"], state["dual_region"], state["camera_region"],
                state["gameplay_region"], tuple(self._video_views), state["layer_order"])
        self._position_controls_guard = False
        self._apply_clip_visual_settings()
        self._refresh_preview()
        self._refresh_overlay_list()
        self._update_view_buttons()
        self._position_controls_guard = False
        self._composition_guard = True
        self._last_edit_state = self._snapshot_edit_state()
        self._load_state_rows = False
        self._restoring_edit_state = False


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
        self._apply_clip_visual_settings()
        self._refresh_preview()
        self._update_zone_quality_status()

    def _refresh_tab_previews(self, *_args):
        """Synchronise les deux aperçus quand une page devient visible."""
        self._apply_clip_visual_settings()
        self._refresh_preview()

    def _apply_clip_visual_settings(self):
        if self.clip is None:
            return
        self._refresh_overlay_list()
        orientation = self.orientation_combo.currentData()
        composition = getattr(self.clip, f"{orientation}_composition")
        self.video_widget.dual_region = self.clip.dual_region and not self.clip.video_views
        self.video_widget.set_composition(composition, orientation)
        self.video_widget.camera_region = self.clip.camera_region
        self.video_widget.gameplay_region = self.clip.gameplay_region
        self.video_widget.subtitle_font_family = self.font_combo.currentText().strip() or "DejaVu Sans"
        self.video_widget.set_overlay_preview_time(self.player.position() - self.clip.start_ms)
        self.video_widget.set_overlay_images(tuple(
            overlay for _, overlay in sorted(self._overlay_rows.items())
        ))
        self.general_video_widget.dual_region = False
        self.general_video_widget.set_composition(composition, orientation)
        self.video_widget.set_video_views(self.clip.video_views)
        self.general_video_widget.set_video_views(self.clip.video_views)
        self.general_video_widget.set_selected_video_view(self.views_combo.currentIndex())
        self.general_video_widget.set_composition_interaction(bool(self.clip.video_views))
        self.general_video_widget.subtitle_font_family = self.font_combo.currentText().strip() or "DejaVu Sans"
        self.general_video_widget.set_overlay_images(self.clip.overlays)
        self.source_video_widget.set_source_region_selection(
            self.select_source_region_button.isChecked(), self.views_combo.currentIndex(),
            self.clip.video_views,
        )

    def _source_region_selection_toggled(self, enabled):
        index = self.views_combo.currentIndex()
        self.source_video_widget.set_source_region_selection(enabled, index, self._video_views)
        self.select_source_region_button.setText(
            self.tr("Drawing crop… drag on the source preview") if enabled
            else self.tr("Draw crop in source preview")
        )
        self.source_preview_title.setText(
            self.tr("1. SOURCE — drag a rectangle to choose pixels") if enabled
            else self.tr("1. SOURCE — selected zone is outlined")
        )
        self._update_zone_quality_status()

    def _update_zone_quality_status(self, *_args):
        index = self.views_combo.currentIndex()
        if not 0 <= index < len(self._video_views):
            self.zone_quality_status.setText(self.tr("Add a zone to begin. The source preview is not enlarged."))
            return
        view = self._video_views[index]
        image = self.source_video_widget.frame_image
        if image is None or image.isNull():
            self.zone_quality_status.setText(
                self.tr("Selected: %1. Draw the source crop, then place it in the output preview.").replace("%1", view.name)
            )
            return
        crop_width = max(1, round(image.width() * view.source_width))
        crop_height = max(1, round(image.height() * view.source_height))
        orientation = self.orientation_combo.currentData() if hasattr(self, "orientation_combo") else "portrait"
        canvas_width, canvas_height = (1920, 1080) if orientation == "landscape" else (1080, 1920)
        target_width = max(1, round(canvas_width * view.width))
        target_height = max(1, round(canvas_height * view.height))
        scale = min(target_width / crop_width, target_height / crop_height)
        message = self.tr("%1: source crop %2 × %3 px → output area %4 × %5 px at 1080p.")
        for placeholder, value in (("%1", view.name), ("%2", str(crop_width)),
                                   ("%3", str(crop_height)), ("%4", str(target_width)),
                                   ("%5", str(target_height))):
            message = message.replace(placeholder, value)
        if scale > 1.05:
            message += " " + self.tr("This crop must be enlarged; fine detail cannot be recovered from the source.")
        else:
            message += " " + self.tr("The source has enough pixels for this 1080p area; preview softness may be from scaling to fit the editor.")
        self.zone_quality_status.setText(message)

    def _source_region_selected(self, index, x, y, width, height):
        if not 0 <= index < len(self._video_views):
            return
        current = self._video_views[index]
        self._video_views[index] = VideoView(
            x, y, width, height, current.x, current.y, current.width, current.height, current.name
        )
        self.clip = self._clip_with_visual_settings(video_views=tuple(self._video_views))
        self.select_source_region_button.setChecked(False)
        self._select_view(index)
        self.source_preview_title.setText(self.tr("Crop saved — draw again to adjust it."))
        self._record_structural_edit("Change source crop")
        self._apply_clip_visual_settings()

    def rename_view(self):
        index = self.views_combo.currentIndex()
        if not 0 <= index < len(self._video_views):
            return
        name, accepted = QInputDialog.getText(
            self, self.tr("Rename zone"), self.tr("Zone name"),
            text=self._video_views[index].name,
        )
        name = name.strip()
        if not accepted or not name:
            return
        current = self._video_views[index]
        self._video_views[index] = VideoView(
            current.source_x, current.source_y, current.source_width, current.source_height,
            current.x, current.y, current.width, current.height, name,
        )
        self.views_combo.setItemText(index, name)
        self.clip = self._clip_with_visual_settings(video_views=tuple(self._video_views))
        self._record_structural_edit("Rename video view")
        self._apply_clip_visual_settings()

    def _video_view_dragged(self, index, x, y, width, height):
        if not 0 <= index < len(self._video_views):
            return
        current = self._video_views[index]
        self._video_views[index] = VideoView(
            current.source_x, current.source_y, current.source_width, current.source_height,
            x, y, width, height, current.name,
        )
        self.clip = self._clip_with_visual_settings(video_views=tuple(self._video_views))
        self._schedule_edit_state_capture()
        values = (x, y, width, height)
        for slider, value, label in zip(
            self.view_controls[4:], values, self.view_control_value_labels[4:]
        ):
            percent = round(value * 100)
            slider.blockSignals(True)
            slider.setValue(percent)
            slider.blockSignals(False)
            label.setText(f"{percent}%")
        self.general_video_widget.set_video_views(self.clip.video_views)
        self.general_video_widget.set_selected_video_view(index)
        self.source_video_widget.set_source_region_selection(
            self.select_source_region_button.isChecked(), index, self.clip.video_views
        )
        self._update_zone_quality_status()

    def _update_view_buttons(self):
        count = len(self._video_views)
        enabled = bool(count)
        self.video_views_group.setVisible(True)
        self.general_video_widget.set_composition_interaction(enabled)
        self.source_video_widget.set_source_region_selection(
            self.select_source_region_button.isChecked(), self.views_combo.currentIndex(), self._video_views
        )
        self.video_widget.set_composition_interaction(False)
        self.add_view_button.setEnabled(count < 5)
        self.remove_view_button.setEnabled(count > 0)
        self.arrange_views_button.setEnabled(count > 1)
        self.view_layout_combo.setEnabled(count > 1)
        self.views_combo.setEnabled(count > 0)
        self.copy_view_button.setEnabled(count > 0)
        self.paste_view_button.setEnabled(count > 0 and hasattr(self, "_copied_view"))
        for control in self.view_controls:
            control.setEnabled(count > 0)
        self.rename_view_button.setEnabled(count > 0)
        self.select_source_region_button.setEnabled(count > 0)
        if count:
            self._select_view(self.views_combo.currentIndex())

    def _select_view(self, index):
        if not 0 <= index < len(self._video_views):
            return
        view = self._video_views[index]
        values = (view.source_x, view.source_y, view.source_width, view.source_height,
                  view.x, view.y, view.width, view.height)
        for slider, value, value_label in zip(
            self.view_controls, values, self.view_control_value_labels
        ):
            percent = round(value * 100)
            slider.blockSignals(True)
            slider.setValue(percent)
            slider.blockSignals(False)
            value_label.setText(f"{percent}%")
        self._apply_clip_visual_settings()
        self.source_video_widget.set_source_region_selection(
            self.select_source_region_button.isChecked(), index, self._video_views
        )
        title = self.tr("2. OUTPUT — selected: %1; drag to move, corner to resize")
        self.composition_preview_title.setText(title.replace("%1", view.name))
        self._update_zone_quality_status()

    def _view_control_changed(self, *_args):
        if self._restoring_edit_state:
            return
        index = self.views_combo.currentIndex()
        if not 0 <= index < len(self._video_views):
            return
        values = [slider.value() / 100 for slider in self.view_controls]
        values[2] = min(values[2], 1 - values[0])
        values[3] = min(values[3], 1 - values[1])
        values[6] = min(values[6], 1 - values[4])
        values[7] = min(values[7], 1 - values[5])
        for slider, value, value_label in zip(
            self.view_controls, values, self.view_control_value_labels
        ):
            percent = round(value * 100)
            slider.blockSignals(True)
            slider.setValue(percent)
            slider.blockSignals(False)
            value_label.setText(f"{percent}%")
        current = self._video_views[index]
        self._video_views[index] = VideoView(*values[:4], *values[4:], current.name)
        self.clip = self._clip_with_visual_settings(video_views=tuple(self._video_views))
        self._schedule_edit_state_capture()
        self._apply_clip_visual_settings()
        self._update_zone_quality_status()
        self._record_structural_edit("Move video view")

    def copy_view(self):
        index = self.views_combo.currentIndex()
        if 0 <= index < len(self._video_views):
            self._copied_view = self._video_views[index]
            self.paste_view_button.setEnabled(True)

    def paste_view(self):
        index = self.views_combo.currentIndex()
        if not hasattr(self, "_copied_view") or not 0 <= index < len(self._video_views):
            return
        copied = self._copied_view
        current = self._video_views[index]
        self._video_views[index] = VideoView(
            copied.source_x, copied.source_y, copied.source_width, copied.source_height,
            current.x, current.y, current.width, current.height, current.name,
        )
        self.clip = self._clip_with_visual_settings(video_views=tuple(self._video_views))
        self._select_view(index)
        self._apply_clip_visual_settings()
        self._record_structural_edit("Paste video view")

    def add_view(self):
        if self.clip is None or len(self._video_views) >= 5:
            return
        count = len(self._video_views)
        name = self.tr("Zone %1").replace("%1", str(count + 1))
        if count == 0:
            view = VideoView(name=name)
        else:
            inset_positions = ((0.68, 0.05), (0.68, 0.36), (0.68, 0.67), (0.37, 0.67))
            x, y = inset_positions[min(count - 1, len(inset_positions) - 1)]
            view = VideoView(x=x, y=y, width=0.27, height=0.27, name=name)
        self._video_views.append(view)
        self.clip = self._clip_with_visual_settings(video_views=tuple(self._video_views))
        self.view_layout_combo.setCurrentIndex(self.view_layout_combo.findData("inset" if count else "vertical"))
        self.views_combo.addItem(view.name, count)
        self.views_combo.setCurrentIndex(count)
        self._update_view_buttons()
        self.select_source_region_button.setChecked(True)
        self._apply_clip_visual_settings()
        self._record_structural_edit("Add video view")

    def arrange_views(self):
        count = len(self._video_views)
        if count < 2:
            return
        layout = self.view_layout_combo.currentData()
        if layout == "horizontal":
            rects = [(index / count, 0.0, 1 / count, 1.0) for index in range(count)]
        elif layout == "inset":
            rects = [(0.0, 0.0, 1.0, 1.0)] + [
                (0.68, 0.05 + (index - 1) * 0.04, 0.27, 0.27)
                for index in range(1, count)
            ]
        else:
            rects = [(0.0, index / count, 1.0, 1 / count) for index in range(count)]
        self._video_views = [VideoView(view.source_x, view.source_y, view.source_width,
                                       view.source_height, *rect, view.name)
                             for view, rect in zip(self._video_views, rects)]
        self.clip = self._clip_with_visual_settings(video_views=tuple(self._video_views))
        self._select_view(self.views_combo.currentIndex())
        self._apply_clip_visual_settings()
        self._record_structural_edit("Arrange video views")

    def remove_view(self):
        index = self.views_combo.currentIndex()
        if not 0 <= index < len(self._video_views):
            return
        self._video_views.pop(index)
        self.clip = self._clip_with_visual_settings(video_views=tuple(self._video_views))
        self.views_combo.removeItem(index)
        self._update_view_buttons()
        self._apply_clip_visual_settings()
        self._record_structural_edit("Remove video view")

    def _clip_with_visual_settings(self, **changes):
        values = {"subtitle_font_family": self.font_combo.currentText().strip() or "DejaVu Sans",
                  "overlays": tuple(self._overlay_rows[row] for row in sorted(self._overlay_rows)),
                  "dual_region": self.clip.dual_region,
                  "camera_region": self.clip.camera_region,
                  "gameplay_region": self.clip.gameplay_region,
                  "video_views": tuple(self._video_views),
                  "layer_order": self.clip.layer_order}
        values.update(changes)
        return Clip(self.clip.start_ms, self.clip.end_ms, self.clip.number, self.subtitles,
                    self.clip.subtitle_font_size, self.clip.subtitle_position,
                    self.clip.portrait_composition, self.clip.landscape_composition,
                    self.clip.subtitle_x, self.clip.subtitle_y, **values)

    def _select_overlay(self, row):
        """Sélectionne une incrustation en fonction de la ligne active du tableau."""
        overlay = self._overlay_rows.get(row)
        if overlay is None:
            return
        self._position_controls_guard = True
        for slider, value in ((self.overlay_x_slider, overlay.x),
                              (self.overlay_y_slider, overlay.y),
                              (self.overlay_width_slider, overlay.width)):
            slider.setValue(round(value * 100))
        self._position_controls_guard = False

    def _select_overlay_from_preview(self, overlay_index):
        items = self.video_widget._overlay_draw_items_for_current_time()
        if not 0 <= overlay_index < len(items):
            return
        dragged_overlay = items[overlay_index][0]
        row = next((row for row, overlay in self._overlay_rows.items()
                    if overlay == dragged_overlay), -1)
        if row >= 0:
            self.table.setCurrentCell(row, 2)
            self.video_widget.set_overlay_drag_index(overlay_index)
            self.subtitle_options_tabs.setCurrentWidget(self.overlay_page)

    def _overlay_dragged(self, overlay_index, x, y):
        items = self.video_widget._overlay_draw_items_for_current_time()
        if not 0 <= overlay_index < len(items):
            return
        dragged_overlay = items[overlay_index][0]
        row = next((row for row, overlay in self._overlay_rows.items()
                    if overlay == dragged_overlay), -1)
        if row < 0:
            return
        if self.table.currentRow() != row:
            self.table.setCurrentCell(row, 2)
        self.video_widget.set_overlay_drag_index(overlay_index)
        self._position_controls_guard = True
        self.overlay_x_slider.setValue(round(x * 100))
        self.overlay_y_slider.setValue(round(y * 100))
        self._position_controls_guard = False
        self._overlay_position_changed()

    def _overlay_width_dragged(self, overlay_index, width):
        items = self.video_widget._overlay_draw_items_for_current_time()
        if not 0 <= overlay_index < len(items):
            return
        dragged_overlay = items[overlay_index][0]
        row = next((row for row, overlay in self._overlay_rows.items()
                    if overlay == dragged_overlay), -1)
        if row < 0:
            return
        if self.table.currentRow() != row:
            self.table.setCurrentCell(row, 2)
        self.video_widget.set_overlay_drag_index(overlay_index)
        self._position_controls_guard = True
        self.overlay_width_slider.setValue(round(width * 100))
        self._position_controls_guard = False
        self._overlay_position_changed()

    def _overlay_position_changed(self, *_args):
        if self._position_controls_guard:
            return
        row = self.table.currentRow()
        old = self._overlay_rows.get(row)
        if old is None:
            return
        try:
            start = _parse_time(self.table.item(row, 0).text())
            end = _parse_time(self.table.item(row, 1).text())
            if self.clip is not None and end > self.clip.duration_ms:
                return
            from app.models.video_overlay import VideoOverlay
            self._overlay_rows[row] = VideoOverlay(
                old.path, self.overlay_x_slider.value() / 100,
                self.overlay_y_slider.value() / 100,
                self.overlay_width_slider.value() / 100, start, end,
            )
            self._save_overlay_rows()
        except ValueError:
            return
        self._schedule_edit_state_capture()

    def _refresh_overlay_list(self):
        """Met à jour les réglages de position pour l'incrustation sélectionnée."""
        if hasattr(self, "table"):
            row = self.table.currentRow()
            self._select_overlay(row)
            if row in self._overlay_rows and self.clip is not None:
                relative = self.player.position() - self.clip.start_ms
                active_rows = [index for index, overlay in sorted(self._overlay_rows.items())
                               if overlay.start_ms is None or overlay.start_ms <= relative < overlay.end_ms]
                overlay_index = active_rows.index(row) if row in active_rows else -1
                self.video_widget.set_overlay_drag_index(overlay_index)
            else:
                self.video_widget.set_overlay_drag_index(-1)

    def _save_overlay_rows(self):
        if self.clip is None:
            return
        subtitles = []
        overlays = []
        layer_order = []
        normalized_rows = []
        for row, (kind, _old_index) in enumerate(self._layer_rows):
            start = _parse_time(self.table.item(row, 0).text())
            end = _parse_time(self.table.item(row, 1).text())
            if kind == "subtitle":
                custom_x, custom_y = self._subtitle_custom_positions[row]
                size_widget, font_widget = (self.table.cellWidget(row, column) for column in (3, 4))
                previous = self.subtitles[_old_index] if _old_index < len(self.subtitles) else None
                subtitles.append(Subtitle(
                    start, end, self.table.item(row, 2).text(),
                    size_widget.value() if size_widget is not None else (previous.font_size if previous else self.default_font_size),
                    self._subtitle_positions[row], custom_x, custom_y,
                    font_widget.currentText() if font_widget is not None else (previous.font_family if previous else self.default_font_family),
                    self._subtitle_row_color(self.table.cellWidget(row, 5)),
                ))
                layer_order.append(("subtitle", len(subtitles) - 1))
                normalized_rows.append(("subtitle", len(subtitles) - 1))
            else:
                old = self._overlay_rows[row]
                from app.models.video_overlay import VideoOverlay
                overlays.append(VideoOverlay(old.path, old.x, old.y, old.width, start, end))
                layer_order.append(("overlay", len(overlays) - 1))
                normalized_rows.append(("overlay", len(overlays) - 1))
        self.subtitles = tuple(subtitles)
        self._layer_rows = normalized_rows
        self.clip = self._clip_with_visual_settings(overlays=tuple(overlays),
                                                    layer_order=tuple(layer_order))
        self._preview_active_overlays = None
        self._apply_clip_visual_settings()
        self._preview_active_overlays = None
        self._update_preview_subtitle(self.player.position())
        self._refresh_overlay_list()
        self._schedule_edit_state_capture()

    def _append_overlay_row(self, overlay, start_ms, end_ms):
        from app.models.video_overlay import VideoOverlay
        row = self.table.rowCount()
        self._layer_rows.append(("overlay", sum(kind == "overlay" for kind, _index in self._layer_rows)))
        stored = VideoOverlay(overlay.path, overlay.x, overlay.y, overlay.width, start_ms, end_ms)
        self._overlay_rows[row] = stored
        while len(self._subtitle_custom_positions) <= row:
            self._subtitle_custom_positions.append((self.default_x, self.default_y))
            self._subtitle_positions.append(self.default_position)
        self._table_update_guard = True
        self.table.insertRow(row)
        self.table.setItem(row, 0, QTableWidgetItem(_format_time(start_ms)))
        self.table.setItem(row, 1, QTableWidgetItem(_format_time(end_ms)))
        label = QTableWidgetItem(f"🖼 {Path(overlay.path).name}")
        label.setFlags(label.flags() & ~Qt.ItemFlag.ItemIsEditable)
        self.table.setItem(row, 2, label)
        size = NoWheelSpinBox(self.table)
        size.setRange(1, 96)
        size.setEnabled(False)
        font = NoWheelComboBox(self.table)
        font.setEnabled(False)
        color = QPushButton(self.table)
        self._set_color_button(color, "#FFFFFF")
        color.setEnabled(False)
        self.table.setCellWidget(row, 3, size)
        self.table.setCellWidget(row, 4, font)
        self.table.setCellWidget(row, 5, color)
        self._table_update_guard = False

    def add_overlay(self):
        if self.clip is None:
            return
        filename, _ = QFileDialog.getOpenFileName(
            self, self.tr("Choose image or GIF overlay"), "",
            self.tr("Image files (*.png *.jpg *.jpeg *.webp *.gif);;All files (*)"))
        if not filename:
            return
        from app.models.video_overlay import VideoOverlay
        row = self.table.rowCount()
        self._append_overlay_row(VideoOverlay(filename), 0, self.clip.duration_ms)
        self._save_overlay_rows()
        self.table.setCurrentCell(row, 0)
        self._record_structural_edit("Add overlay")

    def remove_overlays(self):
        row = self.table.currentRow()
        if row not in self._overlay_rows:
            return
        self._table_update_guard = True
        self._overlay_rows.pop(row)
        self._subtitle_custom_positions.pop(row)
        self._subtitle_positions.pop(row)
        self.table.removeRow(row)
        self._overlay_rows = {
            old_row - (old_row > row): overlay
            for old_row, overlay in self._overlay_rows.items()
        }
        self._table_update_guard = False
        self._save_overlay_rows()
        self._record_structural_edit("Remove overlay")

    def _add_custom_font(self):
        """Importe une police pour l’aperçu et la conserve pour l’export FFmpeg."""
        filename, _selected_filter = QFileDialog.getOpenFileName(
            self, self.tr("Choose a font file"), "",
            self.tr("Font files (*.ttf *.otf *.ttc)"),
        )
        if not filename:
            return
        try:
            from app.utils.custom_fonts import import_font_file
            destination, families = import_font_file(filename)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, self.tr("Cannot add font"), str(error))
            return
        paths = list(self._custom_font_paths)
        if str(destination) not in paths:
            paths.append(str(destination))
            self._custom_font_paths = paths
            self.settings.setValue("subtitles/custom_font_paths", paths)
        for family in families:
            if self.font_combo.findText(family) < 0:
                self.font_combo.addItem(family)
            for row in range(self.table.rowCount()):
                combo = self.table.cellWidget(row, 4)
                if combo.findText(family) < 0:
                    combo.addItem(family)
        if families:
            self.font_combo.setCurrentText(families[0])
        self._refresh_preview()

    def _font_changed(self, family):
        family = family.strip() or "DejaVu Sans"
        self.default_font_family = family
        row = self.table.currentRow() if hasattr(self, "table") else -1
        if 0 <= row < self.table.rowCount():
            combo = self.table.cellWidget(row, 4)
            if combo.findText(family) < 0:
                combo.addItem(family)
            combo.setCurrentText(family)
        for widget in (self.video_widget, self.general_video_widget):
            widget.subtitle_font_family = family
            widget.update()
        self._schedule_edit_state_capture()

    def generate_subtitles(self):
        """Lance la génération directement depuis l’éditeur du clip courant."""
        if not self.source or self.clip is None or self.transcription_worker is not None:
            return
        from app.services.subtitle_transcription import SubtitleTranscriptionWorker
        model = self.transcription_model_combo.currentData()
        language = self.transcription_language_combo.currentData()
        self.settings.setValue("subtitles/transcription_model", model)
        self.settings.setValue("subtitles/transcription_language", language or "")
        self.generate_button.setEnabled(False)
        self.transcription_model_combo.setEnabled(False)
        self.transcription_language_combo.setEnabled(False)
        self.generate_button.setText(self.tr("Transcribing subtitles…"))
        self.transcription_worker = SubtitleTranscriptionWorker(
            self.source, self.clip, model_size=model, language=language, parent=self
        )
        self.transcription_worker.succeeded.connect(self._transcription_succeeded)
        self.transcription_worker.failed.connect(self._transcription_failed)
        self.transcription_worker.finished.connect(self._transcription_finished)
        self.transcription_worker.start()

    def _transcription_succeeded(self, rows):
        self.table.setRowCount(0)
        self._subtitle_custom_positions.clear()
        self._subtitle_positions.clear()
        self.subtitles = ()
        self._layer_rows.clear()
        for start, end, text in rows:
            self._append(start, end, text, self.default_font_size,
                         self.default_position, self.default_x, self.default_y,
                         self.default_font_family)
        self._refresh_preview()
        self._schedule_edit_state_capture()

    def _transcription_failed(self, error):
        messages = {
            "dependency_missing": self.tr("Automatic subtitles require faster-whisper. Install requirements.txt and retry."),
            "ffmpeg_missing": self.tr("FFmpeg is required to extract audio for a clip."),
            "no_speech": self.tr("No speech was detected in this clip."),
        }
        QMessageBox.warning(self, self.tr("Subtitle transcription failed"), messages.get(error, error))

    def _transcription_finished(self):
        self.transcription_worker = None
        self.generate_button.setEnabled(True)
        self.transcription_model_combo.setEnabled(True)
        self.transcription_language_combo.setEnabled(True)
        self.generate_button.setText(self.tr("Generate subtitles"))

    def _composition_changed(self, *_args):
        if not self._composition_guard or self.clip is None:
            return
        orientation = self.orientation_combo.currentData()
        composition = VideoComposition(
            self.composition_mode.currentData(), self.zoom_slider.value() / 100,
            self.center_x_slider.value() / 100, self.center_y_slider.value() / 100,
            self.band_slider.value() / 100,
        )
        visual_clip = self._clip_with_visual_settings()
        self.clip = Clip(visual_clip.start_ms, visual_clip.end_ms, visual_clip.number,
                         self.subtitles, self.default_font_size,
                         visual_clip.subtitle_position,
                         composition if orientation == "portrait" else visual_clip.portrait_composition,
                         composition if orientation == "landscape" else visual_clip.landscape_composition,
                         self.subtitle_x_slider.value() / 100,
                         self.subtitle_y_slider.value() / 100,
                         visual_clip.subtitle_font_family, visual_clip.overlays,
                         visual_clip.dual_region, visual_clip.camera_region, visual_clip.gameplay_region,
                         visual_clip.video_views, visual_clip.layer_order)
        self.video_widget.common_subtitle_x = self.clip.subtitle_x
        self.video_widget.common_subtitle_y = self.clip.subtitle_y
        self.video_widget.set_composition(composition, orientation)
        self.general_video_widget.set_composition(composition, orientation)
        self.video_widget.set_video_views(self.clip.video_views)
        self.general_video_widget.set_video_views(self.clip.video_views)
        self._refresh_preview()
        self._schedule_edit_state_capture()

    def _table_selection_changed(self, current_row, *_args):
        self._select_overlay(current_row)
        if (0 <= current_row < self.table.rowCount()
                and current_row not in self._overlay_rows
                and current_row < len(self._subtitle_custom_positions)):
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
        if row in self._overlay_rows:
            return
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
        self._schedule_edit_state_capture()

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
        self._schedule_edit_state_capture()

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

    def _table_item_changed(self, item):
        if self._table_update_guard:
            return
        row = item.row()
        overlay = self._overlay_rows.get(row)
        if overlay is None or item.column() not in (0, 1):
            return
        try:
            start = _parse_time(self.table.item(row, 0).text())
            end = _parse_time(self.table.item(row, 1).text())
            if self.clip is not None and end > self.clip.duration_ms:
                return
            from app.models.video_overlay import VideoOverlay
            updated = VideoOverlay(overlay.path, overlay.x, overlay.y, overlay.width, start, end)
            self._overlay_rows[row] = updated
            self._save_overlay_rows()
        except ValueError:
            pass

    def _refresh_preview(self, *_args):
        if self._table_update_guard:
            return
        try:
            subtitles = []
            for row in range(self.table.rowCount()):
                start_item, end_item, text_item = (
                    self.table.item(row, column) for column in range(3)
                )
                if row in self._overlay_rows:
                    continue
                if start_item and end_item and text_item and text_item.text().strip():
                    size = self.table.cellWidget(row, 3)
                    custom_x, custom_y = self._subtitle_custom_positions[row]
                    subtitles.append(Subtitle(
                        _parse_time(start_item.text()), _parse_time(end_item.text()),
                        text_item.text(), size.value(), self._subtitle_positions[row],
                        custom_x, custom_y, self.table.cellWidget(row, 4).currentText(),
                        self._subtitle_row_color(self.table.cellWidget(row, 5)),
                    ))
            self.subtitles = tuple(subtitles)
        except (ValueError, AttributeError):
            pass
        selected_row = self.table.currentRow()
        self.video_widget.set_subtitle_drag_mode(False, selected_row if selected_row >= 0 else 0)
        composition_active = bool(self._video_views)
        self.video_widget.set_subtitle_drag_mode(
            False, selected_row if selected_row >= 0 else 0, enabled=True
        )
        self.general_video_widget.set_subtitle_drag_mode(
            False, selected_row if selected_row >= 0 else 0, enabled=composition_active
        )
        if not composition_active:
            self.general_video_widget._subtitle_hit_rects = {}
        self.video_widget.common_subtitle_x = self.subtitle_x_slider.value() / 100
        self.video_widget.common_subtitle_y = self.subtitle_y_slider.value() / 100
        self.video_widget.common_subtitle_position_enabled = self._default_position_changed
        preview_subtitles = tuple(
            item for item in self.subtitles
            if item.end_ms > 0
        )
        self.video_widget.set_subtitle_overlays(preview_subtitles)
        self.general_video_widget.common_subtitle_x = self.video_widget.common_subtitle_x
        self.general_video_widget.common_subtitle_y = self.video_widget.common_subtitle_y
        self.general_video_widget.common_subtitle_position_enabled = self._default_position_changed
        self.general_video_widget.subtitle_font_family = self.video_widget.subtitle_font_family
        self.general_video_widget.set_subtitle_drag_mode(
            False, selected_row if selected_row >= 0 else 0
        )
        self.general_video_widget.set_subtitle_overlays(self.subtitles)
        self.video_widget.set_overlay_drag_enabled(True)
        self._update_preview_subtitle(self.player.position())

    def _set_preview_frame(self, frame):
        """Convertit une trame une seule fois pour les trois aperçus."""
        image = frame.toImage() if frame.isValid() else None
        self.video_widget.set_image(image)
        self.general_video_widget.set_image(image)
        self.source_video_widget.set_image(image)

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
        sender = self.sender()
        timelines = (self.subtitle_timeline, self.general_timeline)
        source = next((timeline for timeline in timelines
                       if timeline.jump_seconds_combo is sender), None)
        for target in timelines:
            if target is source:
                continue
            target.jump_seconds_combo.blockSignals(True)
            target.jump_seconds_combo.setCurrentIndex(index)
            target.jump_seconds_combo.blockSignals(False)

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
            self.video_widget.set_overlay_images(())
            self.general_video_widget.set_overlay_images(())
            self.video_widget.set_layer_order(())
            self.general_video_widget.set_layer_order(())
            self._preview_active_overlays = ()
            return
        relative = max(0, position_ms - (self.clip.start_ms if self.clip else 0))
        active = [(index, item) for index, item in enumerate(self.subtitles)
                  if item.start_ms <= relative < item.end_ms]
        active_subtitles = [item for _index, item in active]
        active_indices = [index for index, _item in active]
        active_overlay_rows = [row for row, overlay in sorted(self._overlay_rows.items())
                               if overlay.start_ms is None or overlay.start_ms <= relative < overlay.end_ms
                               or row == self.table.currentRow()]
        overlay_sources = {self._layer_rows[row][1]: index
                           for index, row in enumerate(active_overlay_rows)}
        active_layer_order = tuple(
            (kind, source if kind == "subtitle" else overlay_sources[source])
            for kind, source in self._layer_rows
            if (kind == "subtitle" and source in active_indices)
            or (kind == "overlay" and source in overlay_sources)
        )
        self.video_widget.set_layer_order(active_layer_order)
        self.general_video_widget.set_layer_order(active_layer_order)
        self.video_widget.set_subtitle_overlays(active_subtitles, active_indices)
        self.general_video_widget.set_subtitle_overlays(active_subtitles, active_indices)
        if self.clip is not None:
            self.video_widget.set_overlay_preview_time(relative)
            active_rows = active_overlay_rows
            active_overlays = tuple(self._overlay_rows[row] for row in active_rows)
            if active_overlays != self._preview_active_overlays:
                self._preview_active_overlays = active_overlays
                self.video_widget.set_overlay_images(active_overlays)
                self.general_video_widget.set_overlay_images(active_overlays)
            selected = self.table.currentRow()
            overlay_index = active_rows.index(selected) if selected in active_rows else -1
            self.video_widget.set_overlay_drag_index(overlay_index)

    def _save_window_geometry(self):
        """Mémorise la taille et l’état de la fenêtre à chaque fermeture."""
        self.settings.setValue("subtitle_editor/geometry", self.saveGeometry())

    def done(self, result):
        # accept()/reject() masquent un QDialog sans nécessairement passer par closeEvent.
        self._save_window_geometry()
        super().done(result)

    def closeEvent(self, event):
        self._save_window_geometry()
        if self.transcription_worker is not None and self.transcription_worker.isRunning():
            self.transcription_worker.wait()
        self.player.stop()
        super().closeEvent(event)

    def _append(self, start_ms, end_ms, text, font_size=30, position="bottom",
                position_x=None, position_y=None, font_family=None, color=None):
        row = self.table.rowCount()
        self._layer_rows.append(("subtitle", sum(kind == "subtitle" for kind, _index in self._layer_rows)))
        # Stocker un seul couple X/Y par ligne ; convertir l'ancien alignement
        # vertical en coordonnées dès le chargement, sans contrôle concurrent.
        default_y = {"top": 0.12, "center": 0.5, "bottom": self.default_y}.get(
            position, self.default_y
        )
        while len(self._subtitle_custom_positions) <= row:
            self._subtitle_custom_positions.append((self.default_x, self.default_y))
            self._subtitle_positions.append(self.default_position)
        self._subtitle_custom_positions[row] = (
            position_x if position_x is not None else self.default_x,
            position_y if position_y is not None else default_y,
        )
        self._subtitle_positions[row] = position
        self.table.insertRow(row)
        for column, value in enumerate((_format_time(start_ms), _format_time(end_ms), text)):
            self.table.setItem(row, column, QTableWidgetItem(value))
        size = NoWheelSpinBox(self.table)
        size.setRange(1, 96)
        size.setValue(font_size)
        size.valueChanged.connect(self._refresh_preview)
        size.valueChanged.connect(self._schedule_edit_state_capture)
        self.table.setCellWidget(row, 3, size)
        font = NoWheelComboBox(self.table)
        font.addItems(sorted(QFontDatabase.families(), key=str.casefold))
        family = font_family or self.default_font_family
        if font.findText(family) < 0:
            font.addItem(family)
        font.setCurrentText(family)
        font.currentTextChanged.connect(self._refresh_preview)
        font.currentTextChanged.connect(self._schedule_edit_state_capture)
        self.table.setCellWidget(row, 4, font)
        color_button = QPushButton(self.table)
        color_button.setProperty("subtitleRow", row)
        selected_color = QColor(color or self.default_subtitle_color)
        color_button.setProperty(
            "subtitleColor", selected_color.name().upper() if selected_color.isValid() else "#FFFFFF"
        )
        color_button.clicked.connect(self._choose_row_color)
        color_button.clicked.connect(self._refresh_preview)
        color_button.clicked.connect(self._schedule_edit_state_capture)
        self.table.setCellWidget(row, 5, color_button)
        self._update_color_button(color_button)

    def apply_size_to_all(self):
        """Applique la taille choisie à chaque sous-titre existant dans le clip."""
        self.default_font_size = self.global_size_spin.value()
        for row in range(self.table.rowCount()):
            self.table.cellWidget(row, 3).setValue(self.global_size_spin.value())
        self._refresh_preview()

    @staticmethod
    def _set_color_button(button, color):
        button.setProperty("subtitleColor", color)
        button.setText(color)
        button.setStyleSheet(
            f"QPushButton {{ background-color: {color}; color: "
            f"{'black' if QColor(color).lightness() > 127 else 'white'}; }}"
        )

    def _update_color_button(self, button):
        color = button.property("subtitleColor") or "#FFFFFF"
        self._set_color_button(button, color)

    @staticmethod
    def _subtitle_row_color(button):
        """Retourne la couleur de référence, sans dépendre du texte affiché."""
        color = QColor(button.property("subtitleColor") or "#FFFFFF")
        return color.name().upper() if color.isValid() else "#FFFFFF"

    def _update_global_color_button(self):
        self._set_color_button(self.global_color_button, self.default_subtitle_color)

    def _choose_row_color(self):
        button = self.sender()
        current = QColor(button.property("subtitleColor"))
        color = QColorDialog.getColor(current, self, self.tr("Choose subtitle color"))
        if color.isValid():
            self._set_color_button(button, color.name().upper())
            self._refresh_preview()
            self._schedule_edit_state_capture()

    def _choose_global_color(self):
        color = QColorDialog.getColor(
            QColor(self.default_subtitle_color), self, self.tr("Choose subtitle color")
        )
        if color.isValid():
            self.default_subtitle_color = color.name().upper()
            self.settings.setValue("subtitles/color", self.default_subtitle_color)
            self._update_global_color_button()
            self._schedule_edit_state_capture()

    def apply_color_to_all(self):
        """Applique la couleur par défaut à chaque ligne de sous-titre."""
        for row in range(self.table.rowCount()):
            if row not in self._overlay_rows:
                self._set_color_button(
                    self.table.cellWidget(row, 5), self.default_subtitle_color
                )
        self._refresh_preview()
        self._schedule_edit_state_capture()

    def apply_font_to_all(self):
        """Applique la police globale choisie à chaque ligne du tableau."""
        family = self.font_combo.currentText().strip() or "DejaVu Sans"
        for row in range(self.table.rowCount()):
            combo = self.table.cellWidget(row, 4)
            if combo.findText(family) < 0:
                combo.addItem(family)
            combo.setCurrentText(family)
        self._refresh_preview()

    def add_subtitle(self):
        row = self.table.rowCount()
        start = _parse_time(self.table.item(row - 1, 1).text()) if row and self.table.item(row - 1, 1) else 0
        previous_subtitle_row = next(
            (index for index in range(row - 1, -1, -1) if index not in self._overlay_rows), None
        )
        size = (self.table.cellWidget(previous_subtitle_row, 3).value()
                if previous_subtitle_row is not None else self.default_font_size)
        position = (self._subtitle_positions[previous_subtitle_row]
                    if previous_subtitle_row is not None else self.default_position)
        position_x, position_y = (
            self._subtitle_custom_positions[previous_subtitle_row]
            if previous_subtitle_row is not None else (self.default_x, self.default_y)
        )
        family = (self.table.cellWidget(previous_subtitle_row, 4).currentText()
                  if previous_subtitle_row is not None else self.default_font_family)
        color = (self.table.cellWidget(previous_subtitle_row, 5).property("subtitleColor")
                 if previous_subtitle_row is not None else self.default_subtitle_color)
        self._append(start, start + 2_000, "", size, position, position_x, position_y, family, color)
        self.table.setCurrentCell(row, 2)
        self.table.editItem(self.table.item(row, 2))
        self._record_structural_edit("Add subtitle")

    def remove_selected(self):
        rows = sorted({index.row() for index in self.table.selectionModel().selectedRows()}, reverse=True)
        if not rows and 0 <= self.table.currentRow() < self.table.rowCount():
            rows = [self.table.currentRow()]
        for row in rows:
            self._overlay_rows.pop(row, None)
            self._subtitle_custom_positions.pop(row)
            self._subtitle_positions.pop(row)
            self._layer_rows.pop(row)
            self.table.removeRow(row)
            self._overlay_rows = {
                old_row - (old_row > row): overlay
                for old_row, overlay in self._overlay_rows.items()
            }
        if self.clip is not None:
            self._save_overlay_rows()
        self._refresh_preview()
        self._record_structural_edit("Remove subtitles")

    def _swap_table_rows(self, first, second):
        """Échange deux lignes sans déplacer les widgets Qt entre leurs cases."""
        row_items = [self.table.takeItem(first, column) for column in range(3)]
        target_items = [self.table.takeItem(second, column) for column in range(3)]
        self._layer_rows[first], self._layer_rows[second] = self._layer_rows[second], self._layer_rows[first]

        def widget_state(row, column):
            widget = self.table.cellWidget(row, column)
            if widget is None:
                return None
            if column == 3:
                return ("spin", widget.value(), widget.minimum(), widget.maximum(),
                        widget.isEnabled())
            if column == 4:
                return ("combo", tuple(widget.itemText(index) for index in range(widget.count())),
                        widget.currentText(), widget.isEnabled())
            return ("color", widget.property("subtitleColor"), widget.isEnabled())

        row_widgets = [widget_state(first, column) for column in (3, 4, 5)]
        target_widgets = [widget_state(second, column) for column in (3, 4, 5)]
        for row in (first, second):
            for column in (3, 4, 5):
                self.table.removeCellWidget(row, column)

        for column, item in enumerate(target_items):
            self.table.setItem(first, column, item)
        for column, item in enumerate(row_items):
            self.table.setItem(second, column, item)

        def restore_widgets(row, states):
            for column, state in zip((3, 4, 5), states):
                if state is None:
                    continue
                if state[0] == "spin":
                    _kind, value, minimum, maximum, enabled = state
                    widget = NoWheelSpinBox(self.table)
                    widget.setRange(minimum, maximum)
                    widget.setValue(value)
                    widget.valueChanged.connect(self._refresh_preview)
                elif column == 4:
                    _kind, items, current_text, enabled = state
                    widget = NoWheelComboBox(self.table)
                    widget.addItems(items)
                    widget.setCurrentText(current_text)
                    widget.currentTextChanged.connect(self._refresh_preview)
                else:
                    _kind, color, enabled = state
                    widget = QPushButton(self.table)
                    self._set_color_button(widget, color or "#FFFFFF")
                    widget.clicked.connect(self._choose_row_color)
                    widget.clicked.connect(self._refresh_preview)
                    widget.clicked.connect(self._schedule_edit_state_capture)
                widget.setEnabled(enabled)
                self.table.setCellWidget(row, column, widget)

        restore_widgets(first, target_widgets)
        restore_widgets(second, row_widgets)

        row_overlay = self._overlay_rows.pop(first, None)
        target_overlay = self._overlay_rows.pop(second, None)
        if target_overlay is not None:
            self._overlay_rows[first] = target_overlay
        if row_overlay is not None:
            self._overlay_rows[second] = row_overlay
        self._subtitle_custom_positions[first], self._subtitle_custom_positions[second] = (
            self._subtitle_custom_positions[second], self._subtitle_custom_positions[first]
        )
        self._subtitle_positions[first], self._subtitle_positions[second] = (
            self._subtitle_positions[second], self._subtitle_positions[first]
        )

    def _move_table_row(self, source, target):
        """Déplace une ligne à sa destination de dépôt."""
        if not (0 <= source < self.table.rowCount() and 0 <= target < self.table.rowCount()):
            return
        if source == target:
            return
        self._table_update_guard = True
        step = 1 if target > source else -1
        for current in range(source, target, step):
            self._swap_table_rows(current, current + step)
        self._table_update_guard = False
        self.table.setCurrentCell(target, 2)
        if self.clip is not None:
            self._save_overlay_rows()
        else:
            self._refresh_overlay_list()
        self._refresh_preview()
        self._record_structural_edit("Reorder subtitles")

    def _accept_if_valid(self):
        try:
            result = []
            overlays = []
            layer_order = []
            for row in range(self.table.rowCount()):
                start_item, end_item, text_item = (self.table.item(row, column) for column in range(3))
                start = _parse_time(start_item.text())
                end = _parse_time(end_item.text())
                if row in self._overlay_rows:
                    old = self._overlay_rows[row]
                    from app.models.video_overlay import VideoOverlay
                    overlays.append(VideoOverlay(old.path, old.x, old.y, old.width, start, end))
                    layer_order.append(("overlay", len(overlays) - 1))
                    continue
                text = text_item.text()
                custom_x, custom_y = self._subtitle_custom_positions[row]
                position = self._subtitle_positions[row]
                result.append(Subtitle(start, end, text, self.table.cellWidget(row, 3).value(),
                                       position, custom_x, custom_y,
                                       self.table.cellWidget(row, 4).currentText(),
                                       self.table.cellWidget(row, 5).property("subtitleColor")))
                layer_order.append(("subtitle", len(result) - 1))
            self.subtitles = tuple(result)
            self._layer_rows = list(layer_order)
            if self.clip and any(item.end_ms > self.clip.duration_ms for item in result):
                raise ValueError("Subtitle times must stay within the selected clip.")
            if self.clip and any(item.end_ms > self.clip.duration_ms for item in overlays):
                raise ValueError("Overlay times must stay within the selected clip.")
        except (ValueError, AttributeError) as error:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.warning(self, self.tr("Invalid subtitles"), str(error))
            return
        self.default_font_size = self.global_size_spin.value()
        self.default_font_family = self.font_combo.currentText().strip() or "DejaVu Sans"
        self.settings.setValue("subtitles/font_family", self.default_font_family)
        self.settings.setValue("subtitles/color", self.default_subtitle_color)
        self.default_x = self.subtitle_x_slider.value() / 100
        self.default_y = self.subtitle_y_slider.value() / 100
        if self.clip:
            orientation = self.orientation_combo.currentData()
            composition = VideoComposition(
                self.composition_mode.currentData(), self.zoom_slider.value() / 100,
                self.center_x_slider.value() / 100, self.center_y_slider.value() / 100,
                self.band_slider.value() / 100,
            )
            visual_clip = self._clip_with_visual_settings(overlays=tuple(overlays),
                                                          layer_order=tuple(layer_order))
            self.clip = Clip(visual_clip.start_ms, visual_clip.end_ms, visual_clip.number,
                             self.subtitles, self.default_font_size,
                             visual_clip.subtitle_position,
                             composition if orientation == "portrait" else visual_clip.portrait_composition,
                             composition if orientation == "landscape" else visual_clip.landscape_composition,
                             self.default_x, self.default_y, visual_clip.subtitle_font_family,
                             visual_clip.overlays, visual_clip.dual_region,
                             visual_clip.camera_region, visual_clip.gameplay_region,
                             visual_clip.video_views, visual_clip.layer_order)
        self.settings.setValue("subtitles/font_size", self.default_font_size)
        if self.subtitles:
            self.default_position = self.subtitles[-1].position
            self.settings.setValue("subtitles/position", self.default_position)
        self.accept()
