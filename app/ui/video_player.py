from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QFont, QImage, QMovie, QPainter, QPainterPath, QPen
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QStyle,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

from app.ui.controls import NoWheelComboBox
from app.utils.subtitle_layout import layout_subtitle
from app.ui.video_timeline import VideoTimeline


class PlaybackSpeedItemDelegate(QStyledItemDelegate):
    """Peint les lignes du popup avec les couleurs du thème, indépendamment du style natif."""

    def __init__(self, combo, parent=None):
        super().__init__(parent or combo.view())
        self.combo = combo
        self.combo._preserve_popup_delegate = True
        self.surface_color = QColor("white")
        self.text_color = QColor("#20242b")
        self.accent_color = QColor("#3267d5")
        self.highlight_text_color = QColor("white")

    def set_theme_colors(self, colors):
        self.surface_color = QColor(colors["surface"])
        self.text_color = QColor(colors["text"])
        self.accent_color = QColor(colors["accent"])
        self.highlight_text_color = QColor(colors["highlight_text"])
        self.combo.view().viewport().update()

    def paint(self, painter, option, index):
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        selected = (
            index.row() == self.combo.currentIndex()
            or bool(option.state & QStyle.StateFlag.State_Selected)
        )
        active = hovered or selected

        painter.save()
        painter.fillRect(
            option.rect,
            self.accent_color if active else self.surface_color,
        )
        painter.setPen(self.highlight_text_color if active else self.text_color)
        painter.drawText(
            option.rect.adjusted(8, 0, -8, 0),
            int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
            index.data(Qt.ItemDataRole.DisplayRole) or "",
        )
        painter.restore()

    def sizeHint(self, option, index):
        hint = super().sizeHint(option, index)
        hint.setHeight(max(hint.height(), self.combo.fontMetrics().height() + 10))
        return hint


class VideoDisplayWidget(QWidget):
    """Peint la vidéo et ses pictogrammes dans une seule surface Qt."""

    clicked = Signal()
    previewZoomChanged = Signal(int)
    subtitlePositionChanged = Signal(int, float, float)
    subtitleSelected = Signal(int)
    videoViewSelected = Signal(int)
    videoViewChanged = Signal(int, float, float, float, float)
    videoSourceRegionChanged = Signal(int, float, float, float, float)
    overlaySelected = Signal(int)
    overlayPositionChanged = Signal(int, float, float)
    overlayWidthChanged = Signal(int, float)

    def __init__(self, parent=None, minimum_size=(480, 270)):
        super().__init__(parent)
        self.setMinimumSize(*minimum_size)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setAutoFillBackground(True)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.frame_image = None
        self.preview_zoom = 1.0
        self.preview_pan = QPointF()
        self._pan_drag_start = None
        self._pan_start_offset = None
        self._pan_button = None
        self._pan_drag_moved = False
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
        self.subtitle_drag_enabled = True
        self.subtitle_font_family = "DejaVu Sans"
        self.overlay_images = []
        self.overlay_movies = []
        self._overlay_draw_items = []
        self.overlay_drag_enabled = False
        self._overlay_hit_rects = {}
        self._overlay_drag_index = None
        self._overlay_drag_target_index = -1
        self._overlay_drag_pointer_offset = None
        self._overlay_resize_index = None
        self._overlay_resize_start_x = None
        self._overlay_resize_start_width = None
        self._overlay_resize_handle_rect = QRectF()
        self._preview_relative_ms = 0
        self._selected_overlay = None
        self.layer_order = ()
        self.dual_region = False
        self.camera_region = (0.0, 0.0, 1.0, 0.5)
        self.gameplay_region = (0.0, 0.5, 1.0, 0.5)
        self.subtitle_drag_index = 0
        self.video_views = ()
        self.composition_interaction_enabled = False
        self.selected_video_view = -1
        self._view_drag_index = None
        self._view_drag_mode = None
        self._view_drag_start = None
        self._view_drag_rect = None
        self._view_handle_rects = {}
        self.source_preview_mode = False
        self.source_region_selection_enabled = False
        self.source_region_selection_index = -1
        self._source_region_drag_start = None
        self._source_region_drag_current = None

    def set_composition(self, composition=None, orientation="portrait"):
        """Actualise le cadrage rapide de l’aperçu d’export."""
        self.composition = composition
        self.composition_orientation = orientation
        self.update()

    def set_subtitle_drag_mode(self, common=True, selected_index=0, enabled=True):
        self.subtitle_drag_common = bool(common)
        self.subtitle_drag_index = selected_index
        self.subtitle_drag_enabled = bool(enabled)

    def set_preview_zoom(self, zoom):
        """Agrandit l'aperçu uniquement et conserve une image nette."""
        self.preview_zoom = min(3.0, max(1.0, float(zoom)))
        self.preview_pan = self._clamp_preview_pan(self.preview_pan)
        if self.preview_zoom <= 1:
            self.preview_pan = QPointF()
        self.setCursor(Qt.CursorShape.OpenHandCursor if self.preview_zoom > 1
                       else Qt.CursorShape.ArrowCursor)
        self.previewZoomChanged.emit(round(self.preview_zoom * 100))
        self.update()

    def wheelEvent(self, event):
        """Ajuste le zoom de cet aperçu à la molette."""
        delta = event.angleDelta().y() or event.angleDelta().x()
        if not delta:
            event.ignore()
            return
        steps = max(1, abs(delta) // 120)
        zoom = self.preview_zoom + (0.1 * steps if delta > 0 else -0.1 * steps)
        self.set_preview_zoom(round(zoom, 2))
        event.accept()

    def _clamp_preview_pan(self, offset):
        """Limite le déplacement pour ne jamais perdre entièrement l'aperçu."""
        if self.preview_zoom <= 1:
            return QPointF()
        max_x = self.width() * (self.preview_zoom - 1) / 2
        max_y = self.height() * (self.preview_zoom - 1) / 2
        return QPointF(min(max_x, max(-max_x, offset.x())),
                       min(max_y, max(-max_y, offset.y())))

    def _preview_position(self, position):
        center = QPointF(self.width() / 2, self.height() / 2)
        return center + (position - center - self.preview_pan) / self.preview_zoom

    def _start_preview_pan(self, position, button=Qt.MouseButton.MiddleButton):
        """Démarre le déplacement de la zone agrandie."""
        self._pan_drag_start = QPointF(position)
        self._pan_start_offset = QPointF(self.preview_pan)
        self._pan_button = button
        self._pan_drag_moved = False
        self.setCursor(Qt.CursorShape.ClosedHandCursor)
        self.grabMouse()

    def set_frame(self, frame):
        """Convertit l'image décodée et programme son affichage."""
        self.set_image(frame.toImage() if frame.isValid() else None)

    def set_image(self, image):
        """Mémorise une image Qt partagée et programme son affichage."""
        self.frame_image = image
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
        """Peint la vidéo et les calques, agrandis si le zoom d'aperçu est actif."""
        painter = QPainter(self)
        painter.fillRect(self.rect(), Qt.GlobalColor.black)
        painter.save()
        center = QPointF(self.width() / 2, self.height() / 2)
        painter.translate(center + self.preview_pan)
        painter.scale(self.preview_zoom, self.preview_zoom)
        painter.translate(-center)
        # Interpole proprement les pixels décodés au zoom, sans modifier l'image
        # source ni les paramètres de composition utilisés à l'export.
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        if self.source_preview_mode:
            self._paint_source_regions(painter)
        elif self.frame_image is not None and not self.frame_image.isNull():
            if self.video_views:
                self._paint_video_views(painter)
            elif self.dual_region:
                self._paint_dual_region(painter)
            elif self.composition is not None:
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

        if (not self.source_preview_mode and self.composition_interaction_enabled
                and self.video_views and self.selected_video_view >= 0):
            self._paint_video_view_controls(painter)
        if not self.source_preview_mode and self.indicator:
            self._paint_indicator(painter)
        if (not self.source_preview_mode and
                (self.subtitle_text or self.subtitle_overlays or self._overlay_draw_items_for_current_time())):
            self._paint_layers(painter)
        else:
            self._subtitle_hit_rects = {}
            self._overlay_hit_rects = {}
        painter.restore()

    def set_overlay_drag_index(self, index):
        """Détermine quelle incrustation est sélectionnable et déplaçable."""
        self._overlay_drag_target_index = index
        items = self._overlay_draw_items_for_current_time()
        self._selected_overlay = items[index][0] if 0 <= index < len(items) else None
        self.update()

    def set_overlay_preview_time(self, relative_ms):
        self._preview_relative_ms = max(0, int(relative_ms))
        self.update()

    def set_overlay_drag_enabled(self, enabled):
        """Autorise le glisser-déposer des incrustations dans l’aperçu."""
        self.overlay_drag_enabled = bool(enabled)
        if not self.overlay_drag_enabled:
            self._overlay_drag_index = None
            self._overlay_drag_pointer_offset = None
        self.update()

    def _overlay_rect(self, overlay, image):
        canvas = self._composition_canvas_rect()
        width = max(1, round(canvas.width() * overlay.width))
        height = max(1, round(width * image.height() / max(1, image.width())))
        left = round(canvas.left() + canvas.width() * overlay.x - width / 2)
        top = round(canvas.top() + canvas.height() * overlay.y - height / 2)
        from PySide6.QtCore import QRect
        return QRect(left, top, width, height)

    def _overlay_draw_items_for_current_time(self):
        return tuple(
            (overlay, source, animated)
            for overlay, source, animated in self._overlay_draw_items
            if (overlay.start_ms is None or overlay.start_ms <= self._preview_relative_ms
                < overlay.end_ms or overlay == self._selected_overlay)
        )

    def set_video_views(self, views):
        """Configure les vues personnalisées de l’aperçu de composition."""
        self.video_views = tuple(views)
        if self.selected_video_view >= len(self.video_views):
            self.selected_video_view = len(self.video_views) - 1
        self.update()

    def set_source_region_selection(self, enabled, index=-1, views=()):
        """Active le traçage d’une zone source et affiche les zones existantes."""
        self.source_preview_mode = True
        self.source_region_selection_enabled = bool(enabled)
        self.video_views = tuple(views)
        self.source_region_selection_index = index if 0 <= index < len(self.video_views) else -1
        self.composition = None
        self.dual_region = False
        self.composition_interaction_enabled = False
        self.selected_video_view = -1
        self.update()

    def _source_image_rect(self):
        if self.frame_image is None or self.frame_image.isNull():
            return self.rect()
        size = self.frame_image.size()
        size.scale(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
        target = self.rect()
        target.setSize(size)
        target.moveCenter(self.rect().center())
        return target

    def _paint_source_regions(self, painter):
        if self.frame_image is None or self.frame_image.isNull():
            return
        target = self._source_image_rect()
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawImage(target, self.frame_image)
        if 0 <= self.source_region_selection_index < len(self.video_views):
            view = self.video_views[self.source_region_selection_index]
            rect = target.adjusted(round(target.width() * view.source_x),
                                   round(target.height() * view.source_y),
                                   -round(target.width() * (1 - view.source_x - view.source_width)),
                                   -round(target.height() * (1 - view.source_y - view.source_height)))
            color = QColor(255, 205, 40)
            painter.save()
            painter.setPen(QPen(color, 3))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(rect.adjusted(1, 1, -1, -1))
            painter.restore()
        if self._source_region_drag_start is not None and self._source_region_drag_current is not None:
            painter.save()
            painter.setPen(QPen(QColor(255, 205, 40), 2, Qt.PenStyle.DashLine))
            painter.setBrush(QColor(255, 205, 40, 45))
            left = min(self._source_region_drag_start.x(), self._source_region_drag_current.x())
            top = min(self._source_region_drag_start.y(), self._source_region_drag_current.y())
            width = abs(self._source_region_drag_current.x() - self._source_region_drag_start.x())
            height = abs(self._source_region_drag_current.y() - self._source_region_drag_start.y())
            painter.drawRect(left, top, width, height)
            painter.restore()

    def _source_position(self, point):
        target = self._source_image_rect()
        x = min(1.0, max(0.0, (point.x() - target.left()) / max(1, target.width())))
        y = min(1.0, max(0.0, (point.y() - target.top()) / max(1, target.height())))
        return x, y

    def set_composition_interaction(self, enabled):
        """Active la sélection et l’édition directe des rectangles de vue."""
        self.composition_interaction_enabled = bool(enabled)
        if not self.composition_interaction_enabled:
            self.set_selected_video_view(-1)
        elif self.video_views and self.selected_video_view < 0:
            self.set_selected_video_view(0)
        self.update()

    def set_selected_video_view(self, index):
        """Met en évidence la vue active et ses poignées de redimensionnement."""
        self.selected_video_view = index if 0 <= index < len(self.video_views) else -1
        self.update()

    def _video_view_rect(self, view):
        canvas = self._composition_canvas_rect()
        return canvas.adjusted(round(canvas.width() * view.x),
                               round(canvas.height() * view.y),
                               -round(canvas.width() * (1 - view.x - view.width)),
                               -round(canvas.height() * (1 - view.y - view.height)))

    def _video_view_handle_rect(self, view):
        """Calcule la zone de redimensionnement à partir du rectangle de la vue."""
        rect = self._video_view_rect(view)
        size = max(10, min(16, min(rect.width(), rect.height()) // 5))
        return rect.adjusted(rect.width() - size, rect.height() - size, 0, 0).adjusted(-5, -5, 5, 5)

    def _paint_video_view_controls(self, painter):
        self._view_handle_rects = {}
        for index, view in enumerate(self.video_views):
            rect = self._video_view_rect(view)
            color = QColor(255, 205, 40) if index == self.selected_video_view else QColor(255, 255, 255, 180)
            painter.save()
            painter.setBrush(QColor(color.red(), color.green(), color.blue(), 36 if index == self.selected_video_view else 12))
            painter.setPen(QPen(color, 3 if index == self.selected_video_view else 1))
            painter.drawRect(rect.adjusted(1, 1, -1, -1))
            label_height = min(24, max(0, rect.height() - 6))
            if label_height:
                painter.fillRect(rect.adjusted(3, 3, -3, -(rect.height() - label_height - 3)),
                                 QColor(0, 0, 0, 145))
            painter.setPen(QPen(color))
            painter.drawText(rect.adjusted(8, 4, -8, -4),
                             Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
                             f"{index + 1}. {view.name}")
            if index == self.selected_video_view:
                handle = self._video_view_handle_rect(view)
                painter.fillRect(handle.adjusted(5, 5, -5, -5), color)
                self._view_handle_rects[index] = handle
            painter.restore()

    def _paint_video_views(self, painter):
        canvas = self._composition_canvas_rect()
        painter.fillRect(canvas, Qt.GlobalColor.black)
        image = self.frame_image
        for view in self.video_views:
            left = min(image.width() - 1, round(image.width() * view.source_x))
            top = min(image.height() - 1, round(image.height() * view.source_y))
            source = image.rect()
            source.setRect(
                left,
                top,
                max(1, min(image.width() - left, round(image.width() * view.source_width))),
                max(1, min(image.height() - top, round(image.height() * view.source_height))),
            )
            target = self._video_view_rect_in_canvas(canvas, view)
            # Le fond noir visible autour de l'image indique la zone de sortie ;
            # le média est réduit à l'intérieur sans déformation.
            fitted = self._fit_image_rect(target, source.width(), source.height())
            painter.drawImage(fitted, image, source)

    @staticmethod
    def _cover_source_rect(source, target):
        """Recadre le centre de la source pour remplir la cible sans étirement."""
        from PySide6.QtCore import QRect

        if source.width() <= 0 or source.height() <= 0 or target.width() <= 0 or target.height() <= 0:
            return QRect(source)
        source_ratio = source.width() / source.height()
        target_ratio = target.width() / target.height()
        if source_ratio > target_ratio:
            width = max(1, round(source.height() * target_ratio))
            source.setLeft(source.left() + (source.width() - width) // 2)
            source.setWidth(width)
        elif source_ratio < target_ratio:
            height = max(1, round(source.width() / target_ratio))
            source.setTop(source.top() + (source.height() - height) // 2)
            source.setHeight(height)
        return source

    @staticmethod
    def _fit_image_rect(target, image_width, image_height):
        """Centre une image dans sa zone en conservant son rapport largeur/hauteur."""
        from PySide6.QtCore import QRect

        if image_width <= 0 or image_height <= 0 or target.width() <= 0 or target.height() <= 0:
            return QRect(target)
        scale = min(target.width() / image_width, target.height() / image_height)
        width = min(target.width(), max(1, round(image_width * scale)))
        height = min(target.height(), max(1, round(image_height * scale)))
        fitted = QRect(0, 0, width, height)
        fitted.moveCenter(target.center())
        return fitted

    @staticmethod
    def _video_view_rect_in_canvas(canvas, view):
        return canvas.adjusted(round(canvas.width() * view.x),
                               round(canvas.height() * view.y),
                               -round(canvas.width() * (1 - view.x - view.width)),
                               -round(canvas.height() * (1 - view.y - view.height)))

    def _paint_dual_region(self, painter):
        """Peint la même image dans deux régions choisies du canevas final."""
        canvas = self._composition_canvas_rect()
        painter.fillRect(canvas, Qt.GlobalColor.black)
        image = self.frame_image
        pane_height = canvas.height() // 2
        regions = tuple((view.source_x, view.source_y, view.source_width, view.source_height)
                        for view in self.video_views) if self.video_views else (self.camera_region, self.gameplay_region)
        for index, region in enumerate(regions):
            x, y, width, height = region
            target = canvas.adjusted(0, index * pane_height, 0,
                                     0 if index else -pane_height)
            source = image.rect()
            source.setRect(round(image.width() * x), round(image.height() * y),
                           max(1, round(image.width() * width)),
                           max(1, round(image.height() * height)))
            source = self._cover_source_rect(source, target)
            painter.drawImage(target, image, source)

    def _paint_layers(self, painter):
        """Peint les sous-titres et images selon l’ordre des lignes (première devant)."""
        overlay_items = self._overlay_draw_items_for_current_time()
        subtitle_sources = getattr(self, "_subtitle_source_indices", ())
        text_by_source = {
            (subtitle_sources[index] if index < len(subtitle_sources) else index): index
            for index in range(len(self.subtitle_overlays))
        }
        overlay_by_source = {index: item for index, item in enumerate(overlay_items)}
        default_order = tuple([*(('subtitle', source) for source in text_by_source),
                               *(('overlay', source) for source in overlay_by_source)])
        order = self.layer_order or default_order
        self._subtitle_hit_rects = {}
        self._overlay_hit_rects = {}
        for kind, source in reversed(order):
            if kind == "subtitle" and source in text_by_source:
                index = text_by_source[source]
                text, font_size, position = self.subtitle_overlays[index]
                coordinates = getattr(self, "_subtitle_coordinates", ())
                position_x, position_y = coordinates[index] if index < len(coordinates) else (None, None)
                families = getattr(self, "_subtitle_font_families", ())
                family = families[index] if index < len(families) else None
                colors = getattr(self, "_subtitle_colors", ())
                color = colors[index] if index < len(colors) else None
                self._paint_subtitle_item(painter, text, font_size, position, position_x,
                                          position_y, source, family, color)
            elif kind == "overlay" and source in overlay_by_source:
                index, (overlay, image_source, animated) = source, overlay_by_source[source]
                image = image_source.currentImage() if animated else image_source
                if image.isNull():
                    continue
                rect = self._overlay_rect(overlay, image)
                painter.save()
                painter.setClipRect(self._composition_canvas_rect())
                painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
                painter.drawImage(rect, image)
                painter.restore()
                if self.overlay_drag_enabled and index == self._overlay_drag_target_index:
                    self._overlay_hit_rects[index] = rect
        self._overlay_resize_handle_rect = QRectF()
        if self.overlay_drag_enabled and self._overlay_hit_rects:
            painter.save()
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(255, 205, 40, 210), 2, Qt.PenStyle.DashLine))
            for index, rect in self._overlay_hit_rects.items():
                painter.drawRect(rect.adjusted(1, 1, -1, -1))
                if index == self._overlay_drag_target_index:
                    handle_size = max(12, min(20, min(rect.width(), rect.height()) // 4))
                    handle = QRectF(rect.right() - handle_size / 2,
                                    rect.bottom() - handle_size / 2,
                                    handle_size, handle_size)
                    self._overlay_resize_handle_rect = handle
                    painter.setBrush(QColor(255, 205, 40, 235))
                    painter.setPen(QPen(QColor(20, 20, 20, 230), 1))
                    painter.drawRect(handle)
                    painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.restore()

    def set_layer_order(self, layer_order):
        """Définit l’ordre mixte des couches texte/image de l’aperçu."""
        self.layer_order = tuple(layer_order)
        self.update()

    def set_overlay_images(self, overlays):
        """Charge les fichiers d’image utilisés par les superpositions de l’aperçu."""
        for _overlay, movie in self.overlay_movies:
            movie.stop()
            movie.deleteLater()
        self.overlay_images = []
        self.overlay_movies = []
        self._overlay_draw_items = []
        for overlay in overlays:
            if overlay.path.lower().endswith(".gif"):
                movie = QMovie(overlay.path)
                # Garder uniquement la trame courante : les GIF longs ou haute
                # résolution ne doivent pas être entièrement décodés en mémoire.
                movie.setCacheMode(QMovie.CacheMode.CacheNone)
                if movie.isValid():
                    movie.frameChanged.connect(self.update)
                    movie.start()
                    self.overlay_movies.append((overlay, movie))
                    self._overlay_draw_items.append((overlay, movie, True))
                    continue
            image = QImage(overlay.path)
            if not image.isNull():
                self.overlay_images.append((overlay, image))
                self._overlay_draw_items.append((overlay, image, False))
        self.update()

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

        source_rect = QRectF(image.rect())
        if composition.mode == "crop":
            source_ratio = image.width() / image.height()
            if source_ratio > target_ratio:
                visible_width = image.height() * target_ratio / composition.zoom
                visible_height = image.height() / composition.zoom
            else:
                visible_width = image.width() / composition.zoom
                visible_height = image.width() / target_ratio / composition.zoom
            left = (image.width() - visible_width) * composition.center_x
            top = (image.height() - visible_height) * composition.center_y
            source_rect = QRectF(left, top, visible_width, visible_height)
            destination = QRectF(target)
        else:
            fit = min(target.width() / image.width(), target.height() / image.height())
            fitted_width = image.width() * fit
            fitted_height = image.height() * fit
            destination = QRectF(
                target.left() + (target.width() - fitted_width) * composition.center_x,
                target.top() + (target.height() - fitted_height) * composition.center_y,
                fitted_width * composition.zoom,
                fitted_height * composition.zoom,
            )
            destination.moveLeft(target.left() + (target.width() - destination.width()) * composition.center_x)
            destination.moveTop(target.top() + (target.height() - destination.height()) * composition.center_y)

        painter.save()
        painter.setClipRect(target)
        # Une seule mise à l'échelle depuis l'image originale : ne pas réduire
        # le premier plan à la taille du widget avant le zoom de composition.
        painter.drawImage(destination, image, source_rect)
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
        self._subtitle_font_families = []
        self._subtitle_colors = []
        self._subtitle_hit_rects = {}
        self.update()

    def set_subtitle_overlays(self, subtitles, source_indices=None):
        """Affiche les sous-titres actifs et mémorise leur ligne d'origine."""
        subtitles = tuple(subtitles)
        self.subtitle_overlays = [
            (item.text, item.font_size or 30, item.position or "bottom")
            for item in subtitles
        ]
        self._subtitle_font_families = [item.font_family for item in subtitles]
        self._subtitle_colors = [item.color for item in subtitles]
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
            # Les premières lignes sont au premier plan : les peindre en dernier.
            for index in reversed(range(len(self.subtitle_overlays))):
                text, font_size, position = self.subtitle_overlays[index]
                position_x, position_y = coordinates[index] if index < len(coordinates) else (None, None)
                source_index = source_indices[index] if index < len(source_indices) else index
                family = (self._subtitle_font_families[index]
                          if index < len(self._subtitle_font_families) else None)
                color = (self._subtitle_colors[index]
                         if index < len(self._subtitle_colors) else None)
                self._paint_subtitle_item(
                    painter, text, font_size, position, position_x, position_y, source_index,
                    family, color
                )
            return
        self._paint_subtitle_item(
            painter, self.subtitle_text, self.subtitle_font_size, self.subtitle_position,
            getattr(self, "common_subtitle_x", 0.5), getattr(self, "common_subtitle_y", 0.88), -1
        )

    def _paint_subtitle_item(self, painter, subtitle_text, font_size, position,
                             position_x=None, position_y=None, source_index=None, font_family=None,
                             color=None):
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
        font = QFont(font_family or self.subtitle_font_family)
        font.setBold(True)
        font.setPixelSize(max(1, round(font_size * video_rect.width() / 1080)))
        layout_width = max(1, round(target.width() * (0.86 if position_x is not None else 1.0)))
        subtitle_text, pixel_size, text_height = layout_subtitle(
            subtitle_text, font, layout_width, max_height
        )
        font.setPixelSize(pixel_size)
        painter.setFont(font)
        bounds = painter.fontMetrics().boundingRect(
            target.x(), target.y(), layout_width, max_height, flags, subtitle_text
        )
        bounds.setHeight(text_height)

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
        painter.setPen(QColor(color) if color else Qt.GlobalColor.white)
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
        if (event.button() in (Qt.MouseButton.MiddleButton, Qt.MouseButton.RightButton)
                and self.preview_zoom > 1):
            self._start_preview_pan(event.position(), event.button())
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            point = self._preview_position(event.position()).toPoint()
            if self.source_region_selection_enabled:
                target = self._source_image_rect()
                if target.contains(point) and self.source_region_selection_index >= 0:
                    self._source_region_drag_start = point
                    self._source_region_drag_current = point
                    self.grabMouse()
                    self.update()
                    event.accept()
                    return
                event.accept()
                return
            overlay_index = next(
                (index for index, rect in reversed(tuple(self._overlay_hit_rects.items()))
                 if rect.contains(point)),
                None,
            ) if self.overlay_drag_enabled else None
            if (overlay_index == self._overlay_drag_target_index
                    and self._overlay_resize_handle_rect.contains(QPointF(point))):
                items = self._overlay_draw_items_for_current_time()
                if 0 <= overlay_index < len(items):
                    self._overlay_resize_index = overlay_index
                    self._overlay_resize_start_x = point.x()
                    self._overlay_resize_start_width = items[overlay_index][0].width
                    self.grabMouse()
                    event.accept()
                    return
            if overlay_index is not None:
                items = self._overlay_draw_items_for_current_time()
                overlay = items[overlay_index][0]
                selected_index = next((index for index, item in enumerate(items)
                                       if item[0] == overlay), overlay_index)
                rect = self._overlay_hit_rects[overlay_index]
                self.overlaySelected.emit(selected_index)
                self._overlay_drag_index = selected_index
                preview_position = self._preview_position(event.position())
                self._overlay_drag_pointer_offset = (
                    preview_position.x() - rect.center().x(),
                    preview_position.y() - rect.center().y(),
                )
                self.grabMouse()
                event.accept()
                return
            for index, rect in reversed(tuple(self._subtitle_hit_rects.items())) if self.subtitle_drag_enabled else ():
                if rect.contains(point):
                    self.subtitleSelected.emit(index)
                    self._subtitle_drag_index = index
                    preview_position = self._preview_position(event.position())
                    self._subtitle_drag_pointer_offset = (
                        preview_position.x() - rect.center().x(),
                        preview_position.y() - rect.center().y(),
                    )
                    self._subtitle_drag_offset = (preview_position.x(), preview_position.y())
                    self.grabMouse()
                    event.accept()
                    return
            if self.composition_interaction_enabled and self.video_views:
                hit_index = next(
                    (index for index in reversed(range(len(self.video_views)))
                     if self._video_view_rect(self.video_views[index]).contains(point)),
                    None,
                )
                if hit_index is not None:
                    self.set_selected_video_view(hit_index)
                    self.videoViewSelected.emit(hit_index)
                    self._view_drag_index = hit_index
                    self._view_drag_mode = (
                        "resize" if self._video_view_handle_rect(
                            self.video_views[hit_index]
                        ).contains(point) else "move"
                    )
                    view = self.video_views[hit_index]
                    self._view_drag_start = point
                    self._view_drag_rect = (view.x, view.y, view.width, view.height)
                    self.grabMouse()
                    event.accept()
                    return
            # Le bouton gauche reste réservé au déplacement/réglage des calques.
            # Le panoramique de l'aperçu agrandi se fait avec le bouton droit ou milieu.
            self.clicked.emit()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._overlay_resize_index is not None:
            items = self._overlay_draw_items_for_current_time()
            index = self._overlay_resize_index
            if not 0 <= index < len(items):
                self._overlay_resize_index = None
                self.releaseMouse()
                return
            canvas = self._composition_canvas_rect()
            width = min(0.99, max(0.01, self._overlay_resize_start_width +
                                  (self._preview_position(event.position()).x() -
                                   self._overlay_resize_start_x) / max(1, canvas.width())))
            self.overlayWidthChanged.emit(index, width)
            event.accept()
            return
        if self._pan_drag_start is not None:
            distance = (QPointF(event.position()) - self._pan_drag_start).manhattanLength()
            if self._pan_drag_moved or distance >= QApplication.startDragDistance():
                self._pan_drag_moved = True
                self.preview_pan = self._clamp_preview_pan(
                    self._pan_start_offset + QPointF(event.position()) - self._pan_drag_start
                )
                self.update()
            event.accept()
            return
        if self._source_region_drag_start is not None:
            target = self._source_image_rect()
            point = self._preview_position(event.position()).toPoint()
            self._source_region_drag_current = type(point)(
                min(target.right(), max(target.left(), point.x())),
                min(target.bottom(), max(target.top(), point.y())),
            )
            self.update()
            event.accept()
            return
        if self._overlay_drag_index is not None:
            items = self._overlay_draw_items_for_current_time()
            if not 0 <= self._overlay_drag_index < len(items):
                return
            canvas = self._composition_canvas_rect()
            position = self._preview_position(event.position())
            offset_x, offset_y = self._overlay_drag_pointer_offset
            x = min(0.99, max(0.0, (
                position.x() - offset_x - canvas.left()
            ) / max(1, canvas.width())))
            y = min(0.99, max(0.0, (
                position.y() - offset_y - canvas.top()
            ) / max(1, canvas.height())))
            self.overlayPositionChanged.emit(self._overlay_drag_index, x, y)
            event.accept()
            return
        if self._view_drag_index is not None:
            canvas = self._composition_canvas_rect()
            position = self._preview_position(event.position())
            dx = (position.x() - self._view_drag_start.x()) / max(1, canvas.width())
            dy = (position.y() - self._view_drag_start.y()) / max(1, canvas.height())
            x0, y0, width0, height0 = self._view_drag_rect
            if self._view_drag_mode == "move":
                x = min(1 - width0, max(0, x0 + dx))
                y = min(1 - height0, max(0, y0 + dy))
                width, height = width0, height0
            else:
                min_width = min(0.05, 1 - x0)
                min_height = min(0.05, 1 - y0)
                width = min(1 - x0, max(min_width, width0 + dx))
                height = min(1 - y0, max(min_height, height0 + dy))
                x, y = x0, y0
            self.videoViewChanged.emit(self._view_drag_index, x, y, width, height)
            event.accept()
            return
        if self._subtitle_drag_offset is not None:
            rect = self._composition_canvas_rect() if self.composition is not None else self.rect()
            position = self._preview_position(event.position())
            offset_x, offset_y = self._subtitle_drag_pointer_offset
            x = min(1.0, max(0.0, (position.x() - offset_x - rect.left()) / max(1, rect.width())))
            y = min(1.0, max(0.0, (position.y() - offset_y - rect.top()) / max(1, rect.height())))
            self._subtitle_drag_offset = (position.x(), position.y())
            self.subtitlePositionChanged.emit(self._subtitle_drag_index, x, y)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._overlay_resize_index is not None and event.button() == Qt.MouseButton.LeftButton:
            self._overlay_resize_index = None
            self._overlay_resize_start_x = None
            self._overlay_resize_start_width = None
            self.releaseMouse()
            self.update()
            event.accept()
            return
        if self._pan_drag_start is not None:
            pan_button = self._pan_button
            click_without_pan = pan_button == Qt.MouseButton.LeftButton and not self._pan_drag_moved
            self._pan_drag_start = None
            self._pan_start_offset = None
            self._pan_button = None
            self._pan_drag_moved = False
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            self.releaseMouse()
            if click_without_pan:
                self.clicked.emit()
            event.accept()
            return
        if self._source_region_drag_start is not None:
            start_x, start_y = self._source_position(self._source_region_drag_start)
            end_x, end_y = self._source_position(self._source_region_drag_current)
            left, right = sorted((start_x, end_x))
            top, bottom = sorted((start_y, end_y))
            if right - left >= 0.01 and bottom - top >= 0.01:
                self.videoSourceRegionChanged.emit(
                    self.source_region_selection_index, left, top, right - left, bottom - top
                )
            self._source_region_drag_start = None
            self._source_region_drag_current = None
            self.releaseMouse()
            self.update()
            event.accept()
            return
        if self._overlay_drag_index is not None:
            self._overlay_drag_index = None
            self._overlay_drag_pointer_offset = None
            self.releaseMouse()
            event.accept()
            return
        if self._view_drag_index is not None:
            self._view_drag_index = None
            self._view_drag_mode = None
            self._view_drag_start = None
            self.releaseMouse()
            event.accept()
            return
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
        self.playback_speed_delegate = PlaybackSpeedItemDelegate(self.playback_speed_combo)
        self.playback_speed_combo.setItemDelegate(self.playback_speed_delegate)
        speed_view = self.playback_speed_combo.view()
        speed_view.setMouseTracking(True)
        speed_view.viewport().setMouseTracking(True)
        speed_view.viewport().setAttribute(Qt.WidgetAttribute.WA_Hover, True)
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
