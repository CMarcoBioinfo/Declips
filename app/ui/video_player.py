from PySide6.QtCore import QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from app.ui.controls import NoWheelComboBox
from app.ui.video_timeline import VideoTimeline


class VideoDisplayWidget(QWidget):
    """Peint la vidéo et ses pictogrammes dans une seule surface Qt."""

    clicked = Signal()
    subtitlePositionChanged = Signal(int, float, float)
    subtitleSelected = Signal(int)

    def __init__(self, parent=None, minimum_size=(480, 270)):
        super().__init__(parent)
        self.setMinimumSize(*minimum_size)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setAutoFillBackground(True)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.frame_image = None
        self.indicator = None
        self.subtitle_text = ""
        self.subtitle_font_size = 30
        self.subtitle_position = "bottom"
        self.subtitle_overlays = []
        self._subtitle_coordinates = []
        self.composition = None
        self.composition_orientation = "portrait"
        self._subtitle_drag_index = None
        self._subtitle_drag_offset = None
        self._subtitle_drag_pointer_offset = None
        self._subtitle_hit_rects = {}
        self._subtitle_source_indices = []
        self.common_subtitle_x = 0.5
        self.common_subtitle_y = 0.88
        self.subtitle_drag_common = False
        self.subtitle_drag_index = 0

    def set_composition(self, composition=None, orientation="portrait"):
        """Actualise le cadrage rapide de l’aperçu d’export."""
        self.composition = composition
        self.composition_orientation = orientation
        self.update()

    def set_subtitle_drag_mode(self, common=True, selected_index=0):
        self.subtitle_drag_common = bool(common)
        self.subtitle_drag_index = selected_index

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
            if self.composition is not None:
                target = self._composition_canvas_rect()
                painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                self._paint_composed_frame(painter, target)
            else:
                image_size = self.frame_image.size()
                image_size.scale(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
                target = self.rect()
                target.setSize(image_size)
                target.moveCenter(self.rect().center())
                painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                painter.drawImage(target, self.frame_image)

        if self.indicator:
            self._paint_indicator(painter)
        if self.subtitle_text or self.subtitle_overlays:
            self._paint_subtitle(painter)
        else:
            self._subtitle_hit_rects = {}

    def _composition_canvas_rect(self):
        """Renvoie le canevas 9:16 ou 16:9 centré dans la surface d’aperçu."""
        aspect = 9 / 16 if self.composition_orientation == "portrait" else 16 / 9
        width, height = self.width(), self.height()
        if width / max(height, 1) > aspect:
            width = round(height * aspect)
        else:
            height = round(width / aspect)
        target = self.rect()
        target.setSize(QSize(width, height))
        target.moveCenter(self.rect().center())
        return target

    def _composition_content_rect(self):
        """Renvoie la zone vidéo, en excluant les bandes de composition."""
        target = self._composition_canvas_rect()
        if self.composition is not None and self.composition.band_height:
            band = round(target.height() * self.composition.band_height)
            target.adjust(0, band, 0, -band)
        return target

    def _paint_composed_frame(self, painter, target):
        """Dessine une composition interactive approchant le canevas d’export."""
        composition = self.composition
        canvas = self._composition_canvas_rect()
        if composition.band_height:
            band = round(canvas.height() * composition.band_height)
            target = canvas.adjusted(0, band, 0, -band)
        else:
            target = canvas
        painter.fillRect(canvas, Qt.GlobalColor.black)
        image = self.frame_image
        target_ratio = target.width() / target.height()

        if composition.mode == "crop":
            source_ratio = image.width() / image.height()
            if source_ratio > target_ratio:
                visible_width = max(1, round(image.height() * target_ratio / composition.zoom))
                visible_height = max(1, round(image.height() / composition.zoom))
            else:
                visible_width = max(1, round(image.width() / composition.zoom))
                visible_height = max(1, round(image.width() / target_ratio / composition.zoom))
            left = round((image.width() - visible_width) * composition.center_x)
            top = round((image.height() - visible_height) * composition.center_y)
            source_rect = image.rect()
            source_rect.setRect(left, top, visible_width, visible_height)
            foreground = image.copy(source_rect).scaled(
                target.size(), Qt.AspectRatioMode.IgnoreAspectRatio,
                Qt.TransformationMode.SmoothTransformation
            )
        else:
            foreground = image.scaled(target.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                      Qt.TransformationMode.SmoothTransformation)

        if composition.mode == "blur":
            background = image.scaled(target.size(), Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                      Qt.TransformationMode.SmoothTransformation)
            blur_size = QSize(max(1, target.width() // 20), max(1, target.height() // 20))
            background = background.scaled(blur_size, Qt.AspectRatioMode.IgnoreAspectRatio,
                                           Qt.TransformationMode.SmoothTransformation)
            background = background.scaled(target.size(), Qt.AspectRatioMode.IgnoreAspectRatio,
                                           Qt.TransformationMode.SmoothTransformation)
            bg_left = (background.width() - target.width()) // 2
            bg_top = (background.height() - target.height()) // 2
            background = background.copy(bg_left, bg_top, target.width(), target.height())
            bg_painter = QPainter(background)
            bg_painter.fillRect(background.rect(), QColor(0, 0, 0, 80))
            bg_painter.end()
            painter.drawImage(target, background)
        elif composition.mode == "solid":
            painter.fillRect(target, QColor(0, 0, 0))
        zoomed = foreground.scaled(round(foreground.width() * composition.zoom),
                                   round(foreground.height() * composition.zoom),
                                   Qt.AspectRatioMode.IgnoreAspectRatio,
                                   Qt.TransformationMode.SmoothTransformation)
        left = target.left() + round((target.width() - zoomed.width()) * composition.center_x)
        top = target.top() + round((target.height() - zoomed.height()) * composition.center_y)
        painter.save()
        painter.setClipRect(target)
        painter.drawImage(left, top, zoomed)
        painter.restore()

    def set_subtitle_overlay(self, text, font_size=30, position="bottom"):
        if isinstance(text, str):
            self.subtitle_text = text
        else:
            self.subtitle_text = "\n".join(str(line) for line in text) if text else ""
        self.subtitle_font_size = font_size
        self.subtitle_position = position
        self.subtitle_overlays = []
        self._subtitle_coordinates = []
        self._subtitle_source_indices = []
        self._subtitle_hit_rects = {}
        self.update()

    def set_subtitle_overlays(self, subtitles, source_indices=None):
        """Affiche les sous-titres actifs et mémorise leur ligne d'origine."""
        subtitles = tuple(subtitles)
        self.subtitle_overlays = [
            (item.text, item.font_size or 30, item.position or "bottom")
            for item in subtitles
        ]
        self._subtitle_coordinates = [
            (item.position_x, item.position_y) for item in subtitles
        ]
        self._subtitle_source_indices = list(
            source_indices if source_indices is not None else range(len(subtitles))
        )
        self._subtitle_hit_rects = {}
        self.subtitle_text = ""
        self.update()

    def _paint_subtitle(self, painter):
        self._subtitle_hit_rects = {}
        if self.subtitle_overlays:
            coordinates = getattr(self, "_subtitle_coordinates", ())
            source_indices = getattr(self, "_subtitle_source_indices", ())
            for index, (text, font_size, position) in enumerate(self.subtitle_overlays):
                position_x, position_y = coordinates[index] if index < len(coordinates) else (None, None)
                source_index = source_indices[index] if index < len(source_indices) else index
                self._paint_subtitle_item(
                    painter, text, font_size, position, position_x, position_y, source_index
                )
            return
        self._paint_subtitle_item(
            painter, self.subtitle_text, self.subtitle_font_size, self.subtitle_position,
            getattr(self, "common_subtitle_x", 0.5), getattr(self, "common_subtitle_y", 0.88), -1
        )

    def _paint_subtitle_item(self, painter, subtitle_text, font_size, position,
                             position_x=None, position_y=None, source_index=None):
        """Dessine des sous-titres centrés, automatiquement ajustés et renvoyés à la ligne."""
        if self.composition is not None:
            # Les coordonnées de position sont exprimées dans le canevas final,
            # bandes comprises, exactement comme les coordonnées ASS à l'export.
            video_rect = self._composition_canvas_rect()
        else:
            image_size = self.frame_image.size() if self.frame_image is not None else self.size()
            image_size.scale(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
            video_rect = self.rect()
            video_rect.setSize(image_size)
            video_rect.moveCenter(self.rect().center())

        margin_x = max(12, video_rect.width() // 14)
        margin_y = max(8, video_rect.height() // 30)
        target = video_rect.adjusted(margin_x, margin_y, -margin_x, -margin_y)
        max_height = max(1, round(target.height() * (0.42 if position == "center" else 0.34)))
        flags = (int(Qt.TextFlag.TextWordWrap) | int(Qt.TextFlag.TextWrapAnywhere) |
                 int(Qt.AlignmentFlag.AlignHCenter) | int(Qt.AlignmentFlag.AlignTop))

        painter.save()
        font = QFont("DejaVu Sans")
        font.setBold(True)
        font.setPixelSize(max(12, round(font_size * video_rect.width() / 1080)))
        bounds = None
        while True:
            painter.setFont(font)
            metrics = painter.fontMetrics()
            bounds = metrics.boundingRect(target.x(), target.y(), target.width(), max_height,
                                          flags, subtitle_text)
            if bounds.height() <= max_height or font.pixelSize() <= 12:
                break
            font.setPixelSize(max(12, font.pixelSize() - 1))

        if position_x is not None and position_y is not None:
            text_rect = target
            text_rect.setWidth(max(1, round(target.width() * 0.86)))
            text_rect.moveCenter(target.center())
            text_rect.moveLeft(round(video_rect.left() + video_rect.width() * position_x - text_rect.width() / 2))
            text_rect.moveTop(round(video_rect.top() + video_rect.height() * position_y - bounds.height() / 2))
            text_rect.setHeight(bounds.height())
        else:
            if position == "top":
                y = target.top()
            elif position == "center":
                y = target.center().y() - bounds.height() // 2
            else:
                y = target.bottom() - bounds.height() + 1
            text_rect = target
            text_rect.setTop(y)
            text_rect.setHeight(bounds.height())
        if source_index is not None:
            hit_rect = painter.fontMetrics().boundingRect(text_rect, flags, subtitle_text)
            self._subtitle_hit_rects[source_index] = hit_rect.adjusted(-10, -6, 10, 6)
        painter.setClipRect(video_rect)
        painter.setPen(QColor(0, 0, 0, 240))
        for dx, dy in ((-2, 0), (2, 0), (0, -2), (0, 2)):
            painter.drawText(text_rect.translated(dx, dy), flags, subtitle_text)
        painter.setPen(Qt.GlobalColor.white)
        painter.drawText(text_rect, flags, subtitle_text)
        painter.restore()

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
            for index, rect in reversed(tuple(self._subtitle_hit_rects.items())):
                if rect.contains(event.position().toPoint()):
                    self.subtitleSelected.emit(index)
                    self._subtitle_drag_index = index
                    self._subtitle_drag_pointer_offset = (
                        event.position().x() - rect.center().x(),
                        event.position().y() - rect.center().y(),
                    )
                    self._subtitle_drag_offset = (event.position().x(), event.position().y())
                    self.grabMouse()
                    event.accept()
                    return
            self.clicked.emit()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._subtitle_drag_offset is not None:
            rect = self._composition_canvas_rect() if self.composition is not None else self.rect()
            offset_x, offset_y = self._subtitle_drag_pointer_offset
            x = min(1.0, max(0.0, (event.position().x() - offset_x - rect.left()) / max(1, rect.width())))
            y = min(1.0, max(0.0, (event.position().y() - offset_y - rect.top()) / max(1, rect.height())))
            self._subtitle_drag_offset = (event.position().x(), event.position().y())
            self.subtitlePositionChanged.emit(self._subtitle_drag_index, x, y)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._subtitle_drag_offset is not None:
            self._subtitle_drag_offset = None
            self._subtitle_drag_pointer_offset = None
            self.releaseMouse()
            event.accept()
            return
        super().mouseReleaseEvent(event)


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

        self.timeline = VideoTimeline(self)
        self.playback_speeds = (0.25, 0.5, 1.0, 1.5, 2.0, 4.0)
        self.playback_speed_label = QLabel("Playback speed", self)
        self.playback_speed_combo = NoWheelComboBox(self)
        self.playback_speed_combo.setObjectName("playbackSpeedCombo")
        self.playback_speed_decimal_separator = "."
        for speed in self.playback_speeds:
            self.playback_speed_combo.addItem(self._format_playback_speed(speed), speed)
        self.playback_speed_combo.setCurrentIndex(self.playback_speeds.index(1.0))

        speed_layout = QHBoxLayout()
        speed_layout.addWidget(self.playback_speed_label)
        speed_layout.addWidget(self.playback_speed_combo)
        speed_layout.addStretch(1)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.video_widget)
        layout.addLayout(speed_layout)
        layout.addWidget(self.timeline)

        self.playback_speed_combo.currentIndexChanged.connect(
            self.set_playback_speed
        )

        self.video_widget.clicked.connect(self.toggle_playback)
        self.player.playbackStateChanged.connect(self.update_playback_indicator)
        self.player.durationChanged.connect(self.timeline.set_duration)
        self.player.positionChanged.connect(self.timeline.set_position)
        self.timeline.seekRequested.connect(self.player.setPosition)
        self.loading_first_frame = False

    def _format_playback_speed(self, speed):
        """Formate une vitesse selon le séparateur décimal de l'interface."""
        value = f"{speed:g}"
        if self.playback_speed_decimal_separator != ".":
            value = value.replace(".", self.playback_speed_decimal_separator)
        return f"×{value}"

    def set_playback_speed_text(self, text):
        """Met à jour le libellé traduit du réglage de vitesse."""
        self.playback_speed_label.setText(text)

    def set_playback_speed_decimal_separator(self, separator):
        """Actualise les libellés de vitesse sans changer la sélection courante."""
        self.playback_speed_decimal_separator = separator
        for index, speed in enumerate(self.playback_speeds):
            self.playback_speed_combo.setItemText(
                index, self._format_playback_speed(speed)
            )

    def set_playback_speed(self, index):
        """Applique au lecteur la vitesse sélectionnée dans la liste."""
        speed = self.playback_speed_combo.itemData(index)
        if speed is not None:
            self.player.setPlaybackRate(float(speed))

    def set_seek_texts(self, jump_text, backward_text, forward_text):
        """Transmet les libellés traduits des commandes de déplacement."""
        self.timeline.set_seek_texts(jump_text, backward_text, forward_text)

    def set_marker_texts(self, start_name, end_name, set_start_text, set_end_text):
        """Transmet les libellés traduits au composant de frise."""
        self.timeline.set_marker_texts(
            start_name, end_name, set_start_text, set_end_text
        )

    def pause(self):
        """Met en pause la VOD sans modifier sa position courante."""
        self.player.pause()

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
        self.timeline.reset_markers()
        new_source = QUrl.fromLocalFile(video_path) if video_path else QUrl()
        same_source = bool(video_path) and self.player.source() == new_source

        # Qt peut ne pas réémettre durationChanged pour la même source :
        # conserver alors la durée évite de désactiver la frise au rechargement.
        if not same_source:
            self.timeline.set_duration(0)
        self.timeline.set_position(0)

        if video_path:
            self.hide_playback_indicator()
            self.video_widget.clear_frame()
            self.player.setSource(new_source)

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
