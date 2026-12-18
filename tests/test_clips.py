"""Tests des clips et de leur aperçu indépendant."""

import os
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QTranslator, QRect, Qt
from PySide6.QtGui import QImage, QPainter, QPalette
from PySide6.QtWidgets import QApplication, QStyle, QStyleOptionViewItem

from app.models.clip import Clip
from app.ui.clip_preview import ClipPreview
from app.ui.main_window import MainWindow


class ClipModelTests(unittest.TestCase):
    def test_clip_validates_interval(self):
        clip = Clip(2_000, 8_000, 1)
        self.assertEqual(clip.duration_ms, 6_000)
        self.assertEqual(clip.subtitle_font_size, 30)
        for start, end, number in ((-1, 100, 1), (100, 100, 1), (0, 100, 0)):
            with self.subTest(start=start, end=end, number=number):
                with self.assertRaises(ValueError):
                    Clip(start, end, number)


class ClipWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.windows = []

    def tearDown(self):
        for window in self.windows:
            window.close()
            window.deleteLater()
        self.windows.clear()
        self.app.processEvents()

    def make_window(self):
        window = MainWindow(QTranslator(self.app))
        window.video_path = "/tmp/source.mp4"
        window.clip_list.set_video_available(True)
        self.windows.append(window)
        return window

    def test_valid_markers_create_clips_automatically_in_either_order(self):
        window = self.make_window()
        timeline = window.video_player.timeline
        timeline.set_duration(20_000)

        timeline.set_position(2_000)
        timeline.mark_start()
        self.assertEqual(window.clips, [])
        timeline.set_position(8_000)
        timeline.mark_end()
        self.assertEqual(window.clips, [Clip(2_000, 8_000, 1)])
        self.assertIsNone(timeline.start_marker)
        self.assertIsNone(timeline.end_marker)
        self.assertEqual(timeline.position, 8_000)

        timeline.set_position(15_000)
        timeline.mark_end()
        timeline.set_position(10_000)
        timeline.mark_start()
        self.assertEqual(
            window.clips,
            [Clip(2_000, 8_000, 1), Clip(10_000, 15_000, 2)],
        )
        self.assertIsNone(timeline.start_marker)
        self.assertIsNone(timeline.end_marker)
        self.assertEqual(window.clip_list.count, 2)
        self.assertEqual(
            window.clip_list.items.item(0).text(),
            "Clip 1: 00:00:02 – 00:00:08",
        )

    def test_export_includes_all_clips_even_when_one_is_selected(self):
        window = self.make_window()
        first = Clip(1_000, 3_000, 1)
        second = Clip(4_000, 6_000, 2)
        window.clips.extend((first, second))
        window.clip_list.add_clip(first)
        window.clip_list.add_clip(second)

        with patch("app.ui.main_window.ExportDialog") as dialog_class:
            window.export_clips()

        dialog_class.assert_called_once_with(
            "/tmp/source.mp4", [first, second], window,
            edit_clip_callback=window._edit_clip_for_export, orientation="portrait",
        )
        dialog_class.return_value.exec.assert_called_once_with()

    def test_start_can_be_set_after_end_even_before_seeking_earlier(self):
        window = self.make_window()
        timeline = window.video_player.timeline
        timeline.set_duration(20_000)
        timeline.set_position(8_000)
        timeline.end_marker_button.click()

        self.assertTrue(timeline.start_marker_button.isEnabled())
        timeline.start_marker_button.click()
        self.assertEqual(timeline.start_marker, 8_000)
        self.assertEqual(timeline.end_marker, 8_000)
        self.assertEqual(window.clips, [])

        timeline.set_position(2_000)
        self.assertTrue(timeline.start_marker_button.isEnabled())
        timeline.start_marker_button.click()

        self.assertEqual(window.clips, [Clip(2_000, 8_000, 1)])
        self.assertIsNone(timeline.start_marker)
        self.assertIsNone(timeline.end_marker)

    def test_start_marker_can_be_repositioned_without_an_end_marker(self):
        window = self.make_window()
        timeline = window.video_player.timeline
        timeline.set_duration(20_000)
        timeline.set_position(3_000)
        timeline.mark_start()
        timeline.set_position(5_000)
        self.assertTrue(timeline.start_marker_button.isEnabled())

        timeline.mark_start()

        self.assertEqual(timeline.start_marker, 5_000)
        self.assertIsNone(timeline.end_marker)

    def test_preview_pauses_source_without_changing_position(self):
        window = self.make_window()
        clip = Clip(3_000, 7_000, 1)
        window.clips.append(clip)
        source_position = 12_000
        with (
            patch.object(window.video_player, "pause") as pause_source,
            patch.object(window.clip_preview, "play_clip") as play_preview,
            patch.object(window.video_player.player, "setPosition") as seek_source,
            patch.object(window.video_player.player, "position", return_value=source_position) as get_position,
        ):
            window.preview_clip(clip)
        pause_source.assert_called_once_with()
        play_preview.assert_called_once_with(clip)
        seek_source.assert_not_called()
        self.assertEqual(get_position(), source_position)

    def test_edit_clip_can_be_saved_without_creating_a_new_clip(self):
        window = self.make_window()
        timeline = window.video_player.timeline
        timeline.set_duration(20_000)
        original = Clip(2_000, 8_000, 1)
        window.clips.append(original)
        window.clip_list.add_clip(original)

        with patch.object(window.video_player.player, "setPosition") as seek:
            window.clip_list.edit_button.click()
        self.assertEqual(window.editing_clip, original)
        self.assertEqual((timeline.start_marker, timeline.end_marker), (2_000, 8_000))
        seek.assert_called_once_with(2_000)
        self.assertEqual(window.clips, [original])

        timeline.set_position(4_000)
        timeline.mark_start()
        timeline.set_position(9_000)
        timeline.mark_end()
        self.assertTrue(window.clip_list.save_button.isEnabled())
        window.clip_list.save_button.click()

        updated = Clip(4_000, 9_000, 1)
        self.assertEqual(window.clips, [updated])
        self.assertEqual(window.clip_list.clips(), [updated])
        self.assertIsNone(window.editing_clip)
        self.assertIsNone(timeline.start_marker)
        self.assertIsNone(timeline.end_marker)

    def test_canceling_clip_edit_preserves_original(self):
        window = self.make_window()
        timeline = window.video_player.timeline
        timeline.set_duration(20_000)
        original = Clip(2_000, 8_000, 1)
        window.clips.append(original)
        window.clip_list.add_clip(original)

        window.edit_clip(original)
        timeline.set_position(4_000)
        timeline.mark_start()
        window.clip_list.cancel_button.click()

        self.assertEqual(window.clips, [original])
        self.assertEqual(window.clip_list.clips(), [original])
        self.assertIsNone(window.editing_clip)
        self.assertIsNone(timeline.start_marker)
        self.assertIsNone(timeline.end_marker)

    def test_subtitle_actions_follow_clip_selection_and_store_style(self):
        from app.models.subtitle import Subtitle

        window = self.make_window()
        first = Clip(0, 4000, 1, (Subtitle(0, 1000, "One"),), 36, "top")
        second = Clip(5000, 9000, 2)
        window.clips.extend((first, second))
        window.clip_list.add_clip(first)
        window.clip_list.add_clip(second)
        with patch("app.ui.main_window.SubtitleDialog") as dialog_class:
            dialog = dialog_class.return_value
            dialog.accepted.connect.side_effect = lambda callback: callback()
            dialog.orientation_combo.findData.return_value = -1
            dialog.orientation_combo.currentData.return_value = "portrait"
            dialog.subtitles = (Subtitle(100, 900, "Edited", 48, "center"),)
            window.clip_list.items.setCurrentRow(0)
            self.assertFalse(hasattr(window.clip_list, "generate_subtitles_button"))
            self.assertTrue(window.clip_list.edit_subtitles_button.isEnabled())
            self.assertEqual(window.clip_list.edit_subtitles_button.text(), "Edit subtitles")
            window.clip_list.edit_subtitles_button.click()
            dialog_class.assert_called_once_with(
                first.subtitles, window, window.video_path, first, initial_tab=0
            )
        self.assertEqual(window.clips[0].subtitles, (Subtitle(100, 900, "Edited", 48, "center"),))
        self.assertEqual(window.clips[0].subtitle_font_size, 36)
        self.assertEqual(window.clips[0].subtitle_position, "top")
        self.assertEqual(window.clips[1].subtitles, ())


    def test_general_action_opens_editor_on_general_tab(self):
        window = self.make_window()
        clip = Clip(0, 4_000, 1)
        window.clips.append(clip)
        window.clip_list.add_clip(clip)
        window.show()
        with patch("app.ui.main_window.SubtitleDialog") as dialog_class:
            dialog_class.return_value.orientation_combo.findData.return_value = -1
            window.clip_list.edit_general_button.click()

        dialog_class.assert_called_once_with(
            clip.subtitles, window, window.video_path, clip, initial_tab=1
        )
        dialog_class.return_value.open.assert_called_once_with()
        window.close()


    def test_remove_clip_and_renumber_remaining_items(self):
        window = self.make_window()
        first, second = Clip(1_000, 3_000, 1), Clip(4_000, 6_000, 2)
        window.clips.extend((first, second))
        window.clip_list.add_clip(first)
        window.clip_list.add_clip(second)
        window.remove_clip(first)
        self.assertEqual(window.clips, [Clip(4_000, 6_000, 1)])
        self.assertEqual(window.clip_list.count, 1)
        self.assertIn("Clip 1:", window.clip_list.items.item(0).text())

    def test_loading_another_video_clears_clips_and_preview_source(self):
        window = self.make_window()
        clip = Clip(1_000, 3_000, 1)
        window.clips.append(clip)
        window.clip_list.add_clip(clip)
        with (
            patch.object(window.clip_preview, "set_source") as set_source,
            patch.object(window.video_player, "set_video"),
            patch.object(window, "start_video_probe"),
            patch("app.ui.main_window.QFileDialog.getOpenFileName", return_value=("/tmp/next.mp4", "")),
        ):
            window.select_video()
        self.assertEqual(window.clips, [])
        self.assertEqual(window.clip_list.count, 0)
        set_source.assert_called_once_with("/tmp/next.mp4")

    def test_export_editor_callback_returns_updated_clip_and_orientation(self):
        from unittest.mock import Mock

        window = self.make_window()
        clip = Clip(1_000, 3_000, 1)
        updated = Clip(1_000, 3_000, 1, subtitle_font_size=42)
        previous_orientation = window.settings.value("subtitles/export_orientation")
        self.addCleanup(
            lambda: window.settings.remove("subtitles/export_orientation")
            if previous_orientation is None else
            window.settings.setValue("subtitles/export_orientation", previous_orientation)
        )
        window.settings.setValue("subtitles/export_orientation", "landscape")
        dialog = Mock()
        dialog.orientation_combo.findData.return_value = 1
        dialog.orientation_combo.currentData.return_value = "landscape"
        dialog.exec.return_value = 1
        dialog.clip = updated
        with patch("app.ui.main_window.SubtitleDialog", return_value=dialog) as dialog_class:
            result = window._edit_clip_for_export(clip)
        dialog_class.assert_called_once_with(clip.subtitles, window, window.video_path, clip)
        dialog.orientation_combo.setCurrentIndex.assert_called_once_with(1)
        self.assertEqual(result, (updated, "landscape"))
        self.assertEqual(window.settings.value("subtitles/export_orientation", type=str), "landscape")

    def test_main_window_brand_and_compact_action_groups(self):
        window = self.make_window()
        window.update_texts()
        self.assertEqual(window.windowTitle(), "Declips — Video clip editor")
        self.assertEqual(window.brand_label.text(), "Declips")
        self.assertTrue(window.welcome_label.isHidden())
        self.assertEqual(window.language_button.text(), window.language.upper())
        self.assertEqual(window.clip_list.clip_actions_group.title(), "Clip actions")
        self.assertEqual(window.clip_list.subtitle_actions_group.title(), "Subtitle actions")

        window.video_path = ""
        window.update_texts()
        self.assertFalse(window.welcome_label.isHidden())

    def test_theme_choices_apply_and_persist_custom_colors(self):
        window = self.make_window()
        settings = window.settings
        old_theme = settings.value("ui/theme")
        custom_keys = ("window", "surface", "text", "muted", "accent", "highlight_text", "border")
        old_custom = {key: settings.value(f"ui/theme_custom/{key}") for key in custom_keys}
        custom_colors = {
            "window": "#101820", "surface": "#24313b", "text": "#f2f5f7",
            "muted": "#b2bec6", "accent": "#ff8800", "highlight_text": "#111111",
            "border": "#52616b",
        }
        old_custom_themes = settings.value("ui/custom_themes")
        original_custom_theme = dict(window.custom_theme)
        original_custom_themes = dict(window.custom_themes)
        original_custom_theme_name = window.custom_theme_name
        original_theme = window.theme
        try:
            window.set_theme("light")
            speed_combo = window.video_player.playback_speed_combo
            speed_delegate = window.video_player.playback_speed_delegate

            def painted_center_color(hovered):
                option = QStyleOptionViewItem()
                option.rect = QRect(0, 0, 120, 32)
                option.state = QStyle.StateFlag.State_Enabled
                if hovered:
                    option.state |= QStyle.StateFlag.State_MouseOver
                image = QImage(120, 32, QImage.Format.Format_ARGB32)
                image.fill(Qt.GlobalColor.transparent)
                painter = QPainter(image)
                speed_delegate.paint(
                    painter, option, speed_combo.model().index(0, 0)
                )
                painter.end()
                return image.pixelColor(60, 16).name()

            window.set_theme("light")
            self.assertEqual(painted_center_color(False), "#ffffff")
            self.assertEqual(painted_center_color(True), "#3267d5")

            window.set_theme("dark")
            self.assertEqual(settings.value("ui/theme"), "dark")
            from app.ui.controls import ThemePopupItemDelegate
            from app.ui.subtitle_dialog import SubtitleDialog
            subtitle_dialog = SubtitleDialog(parent=window)
            self.windows.append(subtitle_dialog)
            themed_combos = (
                subtitle_dialog.orientation_combo,
                subtitle_dialog.views_combo,
                subtitle_dialog.position_preset_combo,
                window.video_player.timeline.jump_seconds_combo,
            )
            for combo in themed_combos:
                self.assertIsInstance(combo.itemDelegate(), ThemePopupItemDelegate)
                self.assertEqual(
                    combo.view().palette().color(QPalette.ColorRole.Base).name(),
                    "#2b313b",
                )
                self.assertEqual(
                    combo.palette().color(QPalette.ColorRole.Text).name(),
                    "#edf0f5",
                )
            self.assertNotIsInstance(
                window.video_player.playback_speed_combo.itemDelegate(),
                ThemePopupItemDelegate,
            )
            app_style = self.app.styleSheet()
            self.assertIn("QComboBox QAbstractItemView", app_style)
            self.assertIn("QAbstractItemView::item:hover", app_style)
            self.assertIn("QMenu::item:hover", app_style)
            self.assertNotIn("QSpinBox", app_style)
            self.assertNotIn("QDoubleSpinBox", app_style)
            self.assertIn("background-color: #2b313b", app_style)
            self.assertIn("color: #edf0f5", app_style)
            self.assertIn("background-color: #789cff", app_style)
            self.assertEqual(window.styleSheet(), "")
            self.assertEqual(painted_center_color(False), "#2b313b")
            self.assertEqual(painted_center_color(True), "#789cff")

            window.set_theme("custom", custom_colors)
            self.assertEqual(settings.value("ui/theme"), "custom")
            self.assertEqual(settings.value("ui/theme_custom/accent"), "#ff8800")
            self.assertEqual(window.palette().color(window.palette().ColorRole.Highlight).name(), "#ff8800")
            custom_app_style = self.app.styleSheet()
            self.assertIn("background-color: #24313b", custom_app_style)
            self.assertIn("background-color: #ff8800", custom_app_style)
            self.assertNotIn("background-color: #2b313b", custom_app_style)
            self.assertNotIn("#789cff", custom_app_style)

            window.set_theme("forest")
            forest_app_style = self.app.styleSheet()
            self.assertIn("background-color: #ffffff", forest_app_style)
            self.assertIn("background-color: #39734b", forest_app_style)
            self.assertNotIn("#24313b", forest_app_style)
            self.assertNotIn("#ff8800", forest_app_style)
            window.set_theme("custom", custom_colors)

            restored = MainWindow(QTranslator(self.app))
            self.windows.append(restored)
            self.assertEqual(restored.theme, "custom")
            self.assertEqual(restored.custom_theme["accent"], "#ff8800")
            self.assertIn("#101820", self.app.styleSheet())
        finally:
            if old_theme is None:
                settings.remove("ui/theme")
            else:
                settings.setValue("ui/theme", old_theme)
            window.theme = original_theme
            window.custom_theme = original_custom_theme
            window.custom_themes = original_custom_themes
            window.custom_theme_name = original_custom_theme_name
            if old_custom_themes is None:
                settings.remove("ui/custom_themes")
            else:
                settings.setValue("ui/custom_themes", old_custom_themes)
            for key, value in old_custom.items():
                setting_key = f"ui/theme_custom/{key}"
                settings.remove(setting_key) if value is None else settings.setValue(setting_key, value)
            window._apply_theme()
            settings.sync()

    def test_named_custom_themes_are_saved_and_restored(self):
        window = self.make_window()
        settings = window.settings
        old_theme = settings.value("ui/theme")
        old_custom_themes = settings.value("ui/custom_themes")
        colors = {
            "window": "#101820", "surface": "#24313b", "text": "#f2f5f7",
            "muted": "#b2bec6", "accent": "#ff8800", "highlight_text": "#111111",
            "border": "#52616b",
        }
        original_theme = window.theme
        original_custom_theme = dict(window.custom_theme)
        original_custom_themes = dict(window.custom_themes)
        original_name = window.custom_theme_name
        try:
            window.save_custom_theme("My Ocean", colors)
            self.assertEqual(window.theme, "custom:My Ocean")
            self.assertEqual(settings.value("ui/theme"), "custom:My Ocean")
            self.assertIn("My Ocean", window.custom_themes)

            restored = MainWindow(QTranslator(self.app))
            self.windows.append(restored)
            self.assertEqual(restored.theme, "custom:My Ocean")
            self.assertEqual(restored.custom_theme_name, "My Ocean")
            self.assertEqual(restored.custom_theme, colors)
            self.assertIn("#101820", self.app.styleSheet())
        finally:
            if old_theme is None:
                settings.remove("ui/theme")
            else:
                settings.setValue("ui/theme", old_theme)
            if old_custom_themes is None:
                settings.remove("ui/custom_themes")
            else:
                settings.setValue("ui/custom_themes", old_custom_themes)
            window.custom_themes = original_custom_themes
            window.custom_theme = original_custom_theme
            window.custom_theme_name = original_name
            window.theme = original_theme
            window._apply_theme()
            settings.sync()

    def test_deleting_saved_custom_themes_persists_and_resets_active_theme(self):
        window = self.make_window()
        settings = window.settings
        old_theme = settings.value("ui/theme")
        old_custom_themes = settings.value("ui/custom_themes")
        colors = {
            "window": "#101820", "surface": "#24313b", "text": "#f2f5f7",
            "muted": "#b2bec6", "accent": "#ff8800", "highlight_text": "#111111",
            "border": "#52616b",
        }
        original_theme = window.theme
        original_custom_theme = dict(window.custom_theme)
        original_custom_themes = dict(window.custom_themes)
        original_name = window.custom_theme_name
        try:
            window.save_custom_theme("To remove", colors)
            self.assertTrue(window.delete_custom_theme("To remove"))
            self.assertNotIn("To remove", window.custom_themes)
            self.assertNotIn("To remove", settings.value("ui/custom_themes"))
            self.assertEqual(window.theme, "light")
            self.assertEqual(settings.value("ui/theme"), "light")
            self.assertFalse(window.delete_custom_theme("To remove"))
        finally:
            if old_theme is None:
                settings.remove("ui/theme")
            else:
                settings.setValue("ui/theme", old_theme)
            if old_custom_themes is None:
                settings.remove("ui/custom_themes")
            else:
                settings.setValue("ui/custom_themes", old_custom_themes)
            window.custom_themes = original_custom_themes
            window.custom_theme = original_custom_theme
            window.custom_theme_name = original_name
            window.theme = original_theme
            window._apply_theme()
            settings.sync()

    def test_french_clip_controls_are_translated(self):
        translator = QTranslator(self.app)
        translation_file = Path(__file__).resolve().parents[1] / "app" / "translations" / "app_fr.qm"
        self.assertTrue(translator.load(str(translation_file)))
        window = MainWindow(translator)
        self.windows.append(window)
        try:
            window.switch_language()
            self.assertEqual(
                window.clip_list.edit_button.text(), "Modifier les limites du clip"
            )
            self.assertEqual(
                window.clip_list.edit_general_button.text(), "Modifier les réglages généraux"
            )
            self.assertEqual(window.windowTitle(), "Declips — montage vidéo")
            self.assertEqual(window.clip_list.clip_actions_group.title(), "Actions sur le clip")
            self.assertEqual(
                window.clip_list.subtitle_actions_group.title(), "Actions sur les sous-titres"
            )
            self.assertEqual(
                window.clip_list.save_button.text(), "Enregistrer les modifications"
            )
            self.assertEqual(window.clip_list.cancel_button.text(), "Annuler la modification")
            self.assertEqual(window.clip_list.preview_button.text(), "Lire l’aperçu")
            self.assertEqual(window.clip_preview.title_label.text(), "Aperçu du clip")
        finally:
            if window.language == "fr":
                window.switch_language()


class ClipPreviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.preview = ClipPreview()

    def tearDown(self):
        self.preview.close()
        self.preview.deleteLater()
        self.app.processEvents()

    def test_video_surface_uses_the_opaque_shared_renderer(self):
        from PySide6.QtCore import Qt

        from app.ui.video_player import VideoDisplayWidget

        self.assertIsInstance(self.preview.video_widget, VideoDisplayWidget)
        self.assertTrue(
            self.preview.video_widget.testAttribute(
                Qt.WidgetAttribute.WA_OpaquePaintEvent
            )
        )
        self.assertTrue(self.preview.video_widget.autoFillBackground())
        self.assertIs(self.preview.player.videoSink(), self.preview.video_sink)

    def test_play_clip_waits_for_source_to_be_loaded(self):
        clip = Clip(4_000, 9_000, 1)
        with (
            patch.object(self.preview.player, "setSource") as set_source,
            patch.object(self.preview.player, "source", return_value=None),
        ):
            self.preview.video_path = "/tmp/source.mp4"
            self.preview.play_clip(clip)
        set_source.assert_called_once()
        self.assertEqual(self.preview.pending_clip, clip)
        self.assertEqual(self.preview.active_clip, clip)

    def test_preview_subtitle_overlay_uses_clip_relative_time_only(self):
        from app.models.subtitle import Subtitle

        clip = Clip(4000, 9000, 1, (Subtitle(500, 1500, "Clip caption"),), 34, "top")
        self.preview.active_clip = clip
        self.preview._position_changed(4500)
        self.assertEqual(self.preview.video_widget.subtitle_overlays,
                         [("Clip caption", 34, "top")])
        self.preview._position_changed(6000)
        self.assertEqual(self.preview.video_widget.subtitle_overlays, [])

    def test_clicking_video_surface_toggles_clip_playback(self):
        from PySide6.QtMultimedia import QMediaPlayer

        self.preview.active_clip = Clip(4_000, 9_000, 1)
        with (
            patch.object(self.preview.player, "playbackState",
                         return_value=QMediaPlayer.PlaybackState.PausedState),
            patch.object(self.preview.player, "play") as play,
        ):
            self.preview.video_widget.clicked.emit()
            play.assert_called_once_with()
        with (
            patch.object(self.preview.player, "playbackState",
                         return_value=QMediaPlayer.PlaybackState.PlayingState),
            patch.object(self.preview.player, "pause") as pause,
        ):
            self.preview.video_widget.clicked.emit()
            pause.assert_called_once_with()

    def test_preview_end_pauses_at_clip_boundary(self):
        clip = Clip(4_000, 9_000, 1)
        self.preview.active_clip = clip
        with (
            patch.object(self.preview.player, "pause") as pause,
            patch.object(self.preview.player, "setPosition") as set_position,
        ):
            self.preview._position_changed(9_000)
        pause.assert_called_once_with()
        set_position.assert_called_once_with(9_000)


if __name__ == "__main__":
    unittest.main()
