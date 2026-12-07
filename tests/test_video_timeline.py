"""Tests des comportements de la frise et de ses repères vidéo."""

import os
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings, QTranslator
from PySide6.QtWidgets import QApplication

from app.ui.main_window import MainWindow
from app.ui.video_player import VideoPlayer
from app.utils import format_milliseconds


class TimeFormatTests(unittest.TestCase):
    def test_formats_milliseconds_as_hours_minutes_seconds(self):
        cases = (
            (0, "00:00:00"),
            (65_000, "00:01:05"),
            (3_661_999, "01:01:01"),
            (-1_000, "00:00:00"),
        )
        for milliseconds, expected in cases:
            with self.subTest(milliseconds=milliseconds):
                self.assertEqual(format_milliseconds(milliseconds), expected)


class VideoTimelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.video_player = VideoPlayer()
        self.timeline = self.video_player.timeline

    def tearDown(self):
        self.video_player.close()
        self.video_player.deleteLater()
        self.app.processEvents()

    def test_playback_speed_selector_applies_supported_rates(self):
        combo = self.video_player.playback_speed_combo
        expected_speeds = (0.25, 0.5, 1.0, 1.5, 2.0, 4.0)
        self.assertEqual(
            tuple(combo.itemData(index) for index in range(combo.count())),
            expected_speeds,
        )
        self.assertEqual(combo.currentData(), 1.0)

        with patch.object(self.video_player.player, "setPlaybackRate") as set_rate:
            combo.setCurrentIndex(0)
            combo.setCurrentIndex(3)
            combo.setCurrentIndex(5)

        self.assertEqual(
            [call.args[0] for call in set_rate.call_args_list],
            [0.25, 1.5, 4.0],
        )

    def test_duration_and_position_are_displayed_and_enable_timeline(self):
        self.timeline.set_duration(125_000)
        self.timeline.set_position(65_000)

        self.assertTrue(self.timeline.timeline_slider.isEnabled())
        self.assertEqual(self.timeline.timeline_slider.maximum(), 125_000)
        self.assertEqual(self.timeline.current_time_label.text(), "00:01:05")
        self.assertEqual(self.timeline.total_time_label.text(), "00:02:05")
        self.assertEqual(self.timeline.timeline_slider.value(), 65_000)

    def test_position_updates_do_not_refresh_marker_labels(self):
        self.timeline.set_duration(10_000)
        self.timeline.set_position(2_000)
        self.timeline.mark_start()
        self.timeline.set_position(8_000)
        self.timeline.mark_end()
        start_label = self.timeline.start_marker_label.text()
        end_label = self.timeline.end_marker_label.text()

        with patch.object(
            self.timeline,
            "update_marker_display",
            wraps=self.timeline.update_marker_display,
        ) as update:
            self.timeline.set_position(9_000)

        update.assert_not_called()
        self.assertEqual(self.timeline.current_time_label.text(), "00:00:09")
        self.assertEqual(self.timeline.start_marker_label.text(), start_label)
        self.assertEqual(self.timeline.end_marker_label.text(), end_label)
        self.assertFalse(self.timeline.start_marker_button.isEnabled())
        self.assertTrue(self.timeline.end_marker_button.isEnabled())

    def test_initial_zero_position_is_displayed(self):
        self.timeline.set_position(0)
        self.assertEqual(self.timeline.current_time_label.text(), "00:00:00")

    def test_releasing_slider_requests_seek_to_selected_position(self):
        requested_positions = []
        self.timeline.seekRequested.connect(requested_positions.append)
        self.timeline.set_duration(20_000)
        self.timeline.timeline_slider.setValue(7_500)

        self.timeline.timeline_slider.sliderReleased.emit()

        self.assertEqual(requested_positions, [7_500])

    def test_seek_buttons_use_selected_seconds_and_clamp_to_video_bounds(self):
        requested_positions = []
        self.timeline.seekRequested.connect(requested_positions.append)
        self.timeline.set_duration(60_000)
        self.timeline.set_position(20_000)

        self.assertEqual(self.timeline.jump_seconds_combo.currentData(), 15)
        self.timeline.backward_button.click()
        self.timeline.forward_button.click()
        self.timeline.jump_seconds_combo.setCurrentIndex(3)
        self.timeline.forward_button.click()

        self.assertEqual(requested_positions, [5_000, 35_000, 50_000])
        self.assertEqual(
            tuple(
                self.timeline.jump_seconds_combo.itemData(index)
                for index in range(self.timeline.jump_seconds_combo.count())
            ),
            (5, 10, 15, 30, 60),
        )

    def test_seek_buttons_clamp_to_start_and_end_and_disable_without_video(self):
        requested_positions = []
        self.timeline.seekRequested.connect(requested_positions.append)

        self.assertFalse(self.timeline.backward_button.isEnabled())
        self.assertFalse(self.timeline.forward_button.isEnabled())
        self.timeline.backward_button.click()
        self.assertEqual(requested_positions, [])

        self.timeline.set_duration(20_000)
        self.timeline.set_position(5_000)
        self.timeline.backward_button.click()
        self.timeline.set_position(18_000)
        self.timeline.forward_button.click()

        self.assertEqual(requested_positions, [0, 20_000])
        self.timeline.set_duration(0)
        self.assertFalse(self.timeline.backward_button.isEnabled())
        self.assertFalse(self.timeline.forward_button.isEnabled())
        self.assertFalse(self.timeline.jump_seconds_combo.isEnabled())

    def test_markers_are_recorded_in_order_and_invalid_updates_are_ignored(self):
        self.timeline.set_duration(10_000)
        self.timeline.set_position(2_000)
        self.timeline.start_marker_button.click()
        self.timeline.set_position(8_000)
        self.timeline.end_marker_button.click()

        self.assertEqual(self.timeline.start_marker, 2_000)
        self.assertEqual(self.timeline.end_marker, 8_000)
        self.assertEqual(self.timeline.start_marker_label.text(), "Start: 00:00:02")
        self.assertEqual(self.timeline.end_marker_label.text(), "End: 00:00:08")

        self.timeline.set_position(9_000)
        self.timeline.mark_start()
        self.timeline.set_position(1_000)
        self.timeline.mark_end()

        self.assertEqual(self.timeline.start_marker, 2_000)
        self.assertEqual(self.timeline.end_marker, 8_000)

    def test_loading_another_video_resets_markers_and_timeline(self):
        self.timeline.set_duration(10_000)
        self.timeline.set_position(2_000)
        self.timeline.mark_start()
        self.timeline.set_position(8_000)
        self.timeline.mark_end()

        with (
            patch.object(self.video_player.player, "setSource"),
            patch.object(self.video_player.player, "play"),
        ):
            self.video_player.set_video("another-video.mp4")

        self.assertIsNone(self.timeline.start_marker)
        self.assertIsNone(self.timeline.end_marker)
        self.assertEqual(self.timeline.duration, 0)
        self.assertFalse(self.timeline.timeline_slider.isEnabled())


    def test_language_and_playback_preferences_are_restored_for_new_window(self):
        settings = QSettings()
        old_language = settings.value("ui/language")
        old_speed = settings.value("playback/speed")
        old_jump = settings.value("playback/jump_seconds")
        settings.setValue("ui/language", "en")
        settings.setValue("playback/speed", 1.5)
        settings.setValue("playback/jump_seconds", 30)
        translator = QTranslator(self.app)
        window = MainWindow(translator)
        try:
            self.assertEqual(window.language, "en")
            self.assertEqual(window.video_player.playback_speed_combo.currentData(), 1.5)
            self.assertEqual(window.video_player.timeline.jump_seconds_combo.currentData(), 30)
            window.switch_language()
            self.assertEqual(settings.value("ui/language"), "fr")

            restored = MainWindow(QTranslator(self.app))
            try:
                self.assertEqual(restored.language, "fr")
                self.assertEqual(restored.language_button.text(), "FR")
            finally:
                self.app.removeTranslator(restored.translator)
                restored.close()
                restored.deleteLater()
        finally:
            self.app.removeTranslator(window.translator)
            window.close()
            window.deleteLater()
            settings.remove("ui/language") if old_language is None else settings.setValue("ui/language", old_language)
            settings.remove("playback/speed") if old_speed is None else settings.setValue("playback/speed", old_speed)
            settings.remove("playback/jump_seconds") if old_jump is None else settings.setValue("playback/jump_seconds", old_jump)
            settings.sync()
            self.app.processEvents()

    def test_french_translation_updates_marker_labels(self):
        translator = QTranslator(self.app)
        translation_file = (
            Path(__file__).resolve().parents[1]
            / "app"
            / "translations"
            / "app_fr.qm"
        )
        self.assertTrue(translator.load(str(translation_file)))
        window = MainWindow(translator)
        try:
            window.switch_language()

            timeline = window.video_player.timeline
            self.assertEqual(timeline.start_marker_button.text(), "Définir le début")
            self.assertEqual(timeline.end_marker_button.text(), "Définir la fin")
            self.assertEqual(timeline.start_marker_label.text(), "Début: —")
            self.assertEqual(timeline.end_marker_label.text(), "Fin: —")
            self.assertEqual(
                window.video_player.playback_speed_label.text(), "Vitesse de lecture"
            )
            self.assertEqual(timeline.jump_label.text(), "Saut :")
            self.assertEqual(timeline.backward_button.toolTip(), "Reculer")
            self.assertEqual(timeline.forward_button.toolTip(), "Avancer")
            self.assertEqual(
                [
                    timeline.jump_seconds_combo.itemText(index)
                    for index in range(timeline.jump_seconds_combo.count())
                ],
                ["5 s", "10 s", "15 s", "30 s", "60 s"],
            )
            combo = window.video_player.playback_speed_combo
            self.assertEqual(
                [combo.itemText(index) for index in range(combo.count())],
                ["×0,25", "×0,5", "×1", "×1,5", "×2", "×4"],
            )
            combo.setCurrentIndex(3)
            self.assertEqual(combo.currentData(), 1.5)

            window.switch_language()
            self.assertEqual(
                window.video_player.timeline.start_marker_button.text(), "Set start"
            )
            self.assertEqual(window.video_player.timeline.jump_label.text(), "Jump:")
            self.assertEqual(
                window.video_player.timeline.backward_button.toolTip(), "Seek backward"
            )
            self.assertEqual(
                window.video_player.timeline.forward_button.toolTip(), "Seek forward"
            )
            self.assertEqual(
                [combo.itemText(index) for index in range(combo.count())],
                ["×0.25", "×0.5", "×1", "×1.5", "×2", "×4"],
            )
            self.assertEqual(combo.currentData(), 1.5)
        finally:
            if window.language == "fr":
                window.switch_language()
            window.close()
            window.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
