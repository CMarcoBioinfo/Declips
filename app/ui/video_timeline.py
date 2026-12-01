from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QStyle,
    QStyleOptionSlider,
    QVBoxLayout,
    QWidget,
)

from app.ui.controls import NoWheelComboBox
from app.utils import format_milliseconds


class TimelineSlider(QSlider):
    """Frise dont un clic sur la piste rejoint directement le temps choisi."""

    def __init__(self, orientation, parent=None):
        super().__init__(orientation, parent)
        self.track_pressed = False

    def value_at_x(self, x):
        """Convertit une coordonnée horizontale en position de la frise."""
        option = QStyleOptionSlider()
        self.initStyleOption(option)
        handle = self.style().subControlRect(
            QStyle.ComplexControl.CC_Slider,
            option,
            QStyle.SubControl.SC_SliderHandle,
            self,
        )
        groove = self.style().subControlRect(
            QStyle.ComplexControl.CC_Slider,
            option,
            QStyle.SubControl.SC_SliderGroove,
            self,
        )
        available = max(0, groove.width() - handle.width())
        click_offset = x - groove.x() - handle.width() / 2
        return QStyle.sliderValueFromPosition(
            self.minimum(),
            self.maximum(),
            round(click_offset),
            available,
            option.upsideDown,
        )

    def mousePressEvent(self, event):
        """Saute au point cliqué, ou conserve le comportement natif sur la poignée."""
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return

        option = QStyleOptionSlider()
        self.initStyleOption(option)
        handle = self.style().subControlRect(
            QStyle.ComplexControl.CC_Slider,
            option,
            QStyle.SubControl.SC_SliderHandle,
            self,
        )

        if handle.contains(event.position().toPoint()):
            self.track_pressed = False
            super().mousePressEvent(event)
            return

        self.track_pressed = True
        self.setSliderDown(True)
        self.setSliderPosition(self.value_at_x(event.position().x()))
        event.accept()

    def mouseMoveEvent(self, event):
        """Met à jour la position pendant le glissement sur la piste."""
        if self.track_pressed:
            self.setSliderPosition(self.value_at_x(event.position().x()))
            event.accept()
            return

        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        """Termine le clic ou le glissement et applique la position finale."""
        if event.button() == Qt.MouseButton.LeftButton and self.track_pressed:
            self.track_pressed = False
            self.setSliderDown(False)
            event.accept()
            return

        super().mouseReleaseEvent(event)


class VideoTimeline(QWidget):
    """Frise de navigation et sélection des limites du clip."""

    seekRequested = Signal(int)
    markersChanged = Signal(object, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.duration = 0
        self.position = 0
        self.start_marker = None
        self.end_marker = None
        self.start_marker_name = "Start"
        self.end_marker_name = "End"
        self.set_start_text = "Set start"
        self.set_end_text = "Set end"
        self._marker_button_states = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        timeline_layout = QHBoxLayout()
        self.current_time_label = QLabel("00:00:00", self)
        self.timeline_slider = TimelineSlider(Qt.Orientation.Horizontal, self)
        self.timeline_slider.setRange(0, 0)
        self.timeline_slider.setEnabled(False)
        self.total_time_label = QLabel("00:00:00", self)
        timeline_layout.addWidget(self.current_time_label)
        timeline_layout.addWidget(self.timeline_slider, 1)
        timeline_layout.addWidget(self.total_time_label)
        layout.addLayout(timeline_layout)

        jump_layout = QHBoxLayout()
        self.jump_label = QLabel("Jump:", self)
        self.jump_seconds_combo = NoWheelComboBox(self)
        self.jump_seconds_combo.setObjectName("jumpSecondsCombo")
        for seconds in (5, 10, 15, 30, 60):
            self.jump_seconds_combo.addItem(f"{seconds} s", seconds)
        self.jump_seconds_combo.setCurrentIndex(2)
        self.backward_button = QPushButton("−", self)
        self.backward_button.setObjectName("seekBackwardButton")
        self.forward_button = QPushButton("+", self)
        self.forward_button.setObjectName("seekForwardButton")
        self.backward_button.setToolTip("Seek backward")
        self.forward_button.setToolTip("Seek forward")
        jump_layout.addWidget(self.backward_button)
        jump_layout.addWidget(self.jump_label)
        jump_layout.addWidget(self.jump_seconds_combo)
        jump_layout.addWidget(self.forward_button)
        jump_layout.addStretch(1)
        layout.addLayout(jump_layout)

        marker_layout = QHBoxLayout()
        self.start_marker_button = QPushButton(self)
        self.start_marker_label = QLabel("—", self)
        self.end_marker_button = QPushButton(self)
        self.end_marker_label = QLabel("—", self)
        marker_layout.addWidget(self.start_marker_button)
        marker_layout.addWidget(self.start_marker_label)
        marker_layout.addStretch(1)
        marker_layout.addWidget(self.end_marker_button)
        marker_layout.addWidget(self.end_marker_label)
        layout.addLayout(marker_layout)

        self.timeline_slider.sliderMoved.connect(self.preview_position)
        self.timeline_slider.sliderReleased.connect(self.seek_to_slider_position)
        self.backward_button.clicked.connect(lambda: self.seek_by_seconds(-1))
        self.forward_button.clicked.connect(lambda: self.seek_by_seconds(1))
        self.jump_seconds_combo.currentIndexChanged.connect(
            self._update_seek_button_states
        )
        self.start_marker_button.clicked.connect(self.mark_start)
        self.end_marker_button.clicked.connect(self.mark_end)
        self._update_seek_button_states()
        self.update_marker_display()

    def set_seek_texts(self, jump_text, backward_text, forward_text):
        """Met à jour les libellés des commandes de déplacement."""
        self.jump_label.setText(jump_text)
        self.backward_button.setToolTip(backward_text)
        self.forward_button.setToolTip(forward_text)
        for index in range(self.jump_seconds_combo.count()):
            seconds = self.jump_seconds_combo.itemData(index)
            self.jump_seconds_combo.setItemText(index, f"{seconds} s")

    def _update_seek_button_states(self):
        """Désactive le déplacement lorsqu'il n'y a pas de vidéo ou de saut possible."""
        has_duration = self.duration > 0
        self.backward_button.setEnabled(has_duration and self.position > 0)
        self.forward_button.setEnabled(has_duration and self.position < self.duration)
        self.jump_seconds_combo.setEnabled(has_duration)

    def seek_by_seconds(self, direction):
        """Demande un déplacement borné à la durée de la vidéo."""
        if self.duration <= 0 or direction not in (-1, 1):
            return
        seconds = self.jump_seconds_combo.currentData()
        target = self.position + direction * seconds * 1_000
        self.seekRequested.emit(max(0, min(target, self.duration)))

    def set_marker_texts(self, start_name, end_name, set_start_text, set_end_text):
        """Met à jour les libellés des repères selon la langue de l'interface."""
        self.start_marker_name = start_name
        self.end_marker_name = end_name
        self.set_start_text = set_start_text
        self.set_end_text = set_end_text
        self.update_marker_display()

    def update_marker_display(self):
        """Affiche les temps mémorisés et active les choix valides."""
        start_time = (
            format_milliseconds(self.start_marker)
            if self.start_marker is not None
            else "—"
        )
        end_time = (
            format_milliseconds(self.end_marker)
            if self.end_marker is not None
            else "—"
        )
        start_label = f"{self.start_marker_name}: {start_time}"
        end_label = f"{self.end_marker_name}: {end_time}"
        if self.start_marker_button.text() != self.set_start_text:
            self.start_marker_button.setText(self.set_start_text)
        if self.end_marker_button.text() != self.set_end_text:
            self.end_marker_button.setText(self.set_end_text)
        if self.start_marker_label.text() != start_label:
            self.start_marker_label.setText(start_label)
        if self.end_marker_label.text() != end_label:
            self.end_marker_label.setText(end_label)

        self._update_marker_button_states()

    def _update_marker_button_states(self):
        """Actualise les actions seulement lorsque leur état change."""
        has_duration = self.duration > 0
        button_states = (
            has_duration
            and self.position < self.duration
            and (
                self.end_marker is None
                or self.position <= self.end_marker
                or self.position == self.start_marker
            ),
            has_duration
            and self.position > 0
            and (self.start_marker is None or self.position > self.start_marker),
        )
        if button_states != self._marker_button_states:
            self.start_marker_button.setEnabled(button_states[0])
            self.end_marker_button.setEnabled(button_states[1])
            self._marker_button_states = button_states

    def set_duration(self, duration):
        """Met à jour la durée connue et la borne de la frise."""
        self.duration = max(0, duration)
        self.timeline_slider.setRange(0, self.duration)
        self.timeline_slider.setEnabled(self.duration > 0)
        self.total_time_label.setText(format_milliseconds(self.duration))
        self._update_seek_button_states()
        self.update_marker_display()

    def set_position(self, position):
        """Met à jour l'indicateur courant sans gêner le déplacement manuel."""
        position_changed = position != self.position
        self.position = position
        formatted_position = format_milliseconds(position)
        if self.current_time_label.text() != formatted_position:
            self.current_time_label.setText(formatted_position)
        if not self.timeline_slider.isSliderDown():
            self.timeline_slider.setValue(position)
        if position_changed:
            self._update_marker_button_states()
            self._update_seek_button_states()

    def preview_position(self, position):
        """Affiche le temps sous le curseur pendant le déplacement de la frise."""
        self.current_time_label.setText(format_milliseconds(position))

    def seek_to_slider_position(self):
        """Demande au lecteur de rejoindre la position choisie sur la frise."""
        self.seekRequested.emit(self.timeline_slider.value())

    def set_markers(self, start_ms, end_ms):
        """Charge deux repères valides, par exemple pour éditer un clip."""
        if not 0 <= start_ms < end_ms <= self.duration:
            return False
        self.start_marker = start_ms
        self.end_marker = end_ms
        self.update_marker_display()
        self.markersChanged.emit(self.start_marker, self.end_marker)
        return True

    def mark_start(self):
        """Mémorise la position courante si elle précède la fin."""
        if 0 <= self.position < self.duration and (
            self.end_marker is None or self.position <= self.end_marker
        ):
            self.start_marker = self.position
            self.update_marker_display()
            self.markersChanged.emit(self.start_marker, self.end_marker)

    def mark_end(self):
        """Mémorise la position courante si elle suit le début."""
        if 0 < self.position <= self.duration and (
            self.start_marker is None or self.position > self.start_marker
        ):
            self.end_marker = self.position
            self.update_marker_display()
            self.markersChanged.emit(self.start_marker, self.end_marker)

    def reset_markers(self):
        """Efface les repères après création, édition ou chargement vidéo."""
        self.start_marker = None
        self.end_marker = None
        self.update_marker_display()
        self.markersChanged.emit(self.start_marker, self.end_marker)
