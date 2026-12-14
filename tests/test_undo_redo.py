"""Tests d'annulation et de rétablissement des modifications de clips."""

import os
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings, QTranslator, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app.models.clip import Clip
from app.models.project import Project
from app.ui.main_window import MainWindow
from app.ui.subtitle_dialog import SubtitleDialog


class UndoRedoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.settings = QSettings()
        self.old_language = self.settings.value("ui/language")
        self.settings.setValue("ui/language", "en")
        self.window = MainWindow(QTranslator(self.app))
        self.window.video_path = "test-video.mp4"
        self.window.clip_list.set_video_available(True)
        self.window.video_player.timeline.set_duration(20_000)

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        self.settings.remove("ui/language") if self.old_language is None else self.settings.setValue("ui/language", self.old_language)
        self.settings.sync()
        self.app.processEvents()

    def test_add_clip_can_be_undone_and_redone(self):
        timeline = self.window.video_player.timeline
        timeline.set_markers(1_000, 5_000)

        self.window.add_clip()

        self.assertEqual(len(self.window.clips), 1)
        self.assertEqual(self.window.clips[0].start_ms, 1_000)
        self.assertEqual(self.window.undo_stack.undoText(), "Add clip")
        timeline.set_markers(6_000, 9_000)
        self.window.add_clip()
        self.window.undo_stack.undo()
        self.assertTrue(self.window.undo_stack.canUndo())
        self.assertTrue(self.window.undo_stack.canRedo())

        self.window.edit_clip(self.window.clips[0])
        self.assertFalse(self.window.undo_action.isEnabled())
        self.assertFalse(self.window.redo_action.isEnabled())
        self.window.cancel_clip_edit()
        self.assertTrue(self.window.undo_action.isEnabled())
        self.assertTrue(self.window.redo_action.isEnabled())
        self.window.undo_stack.undo()
        self.assertEqual(self.window.clips, [])
        self.window.undo_stack.redo()
        self.assertEqual(len(self.window.clips), 1)
        self.assertEqual(self.window.clips[0].end_ms, 5_000)

    def test_boundary_edit_can_be_undone_and_restores_selection(self):
        original = Clip(1_000, 5_000, 1)
        self.window.clips = [original]
        self.window._set_clips(self.window.clips, 0)
        self.window.edit_clip(original)
        self.window.video_player.timeline.set_markers(2_000, 6_000)
        self.window.save_clip_edit()
        edited = self.window.clips[0]

        self.assertEqual((edited.start_ms, edited.end_ms), (2_000, 6_000))
        self.assertTrue(self.window.undo_button.isEnabled())
        self.window.undo_stack.undo()
        self.assertEqual(self.window.clips, [original])
        self.assertEqual(self.window._selected_clip(), original)

    def test_undo_redo_are_compact_header_tools_not_project_buttons(self):
        self.assertEqual(self.window.undo_button.parentWidget(), self.window)
        self.assertEqual(self.window.redo_button.parentWidget(), self.window)
        self.assertEqual(self.window.undo_button.text(), "")
        self.assertEqual(self.window.redo_button.text(), "")
        self.assertTrue(self.window.undo_button.autoRaise())
        self.assertTrue(self.window.redo_button.autoRaise())
        self.assertFalse(self.window.undo_button.icon().isNull())
        self.assertFalse(self.window.redo_button.icon().isNull())
        self.window.video_player.timeline.set_markers(1_000, 5_000)
        self.window.add_clip()
        self.window.undo_button.click()
        self.assertEqual(self.window.clips, [])
        self.window.redo_button.click()
        self.assertEqual(len(self.window.clips), 1)

    def test_ctrl_z_and_ctrl_y_restore_clip_list(self):
        self.window.video_player.timeline.set_markers(1_000, 5_000)
        self.window.add_clip()
        self.assertEqual(len(self.window.clips), 1)

        self.window.show()
        QTest.keyClick(self.window, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.window.clips, [])
        QTest.keyClick(self.window, Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(len(self.window.clips), 1)


        self.assertTrue(self.window.undo_button.isEnabled())
        self.assertFalse(self.window.redo_button.isEnabled())

    def test_subtitle_color_is_previewed_saved_and_undoable(self):
        clip = Clip(1_000, 5_000, 1)
        dialog = SubtitleDialog(clip.subtitles, self.window, clip=clip)
        try:
            dialog._append(0, 2_000, "Colored text", color="#FF0000")
            dialog._refresh_preview()
            self.assertEqual(dialog.subtitles[0].color, "#FF0000")
            self.assertEqual(dialog.video_widget._subtitle_colors, ["#FF0000"])
            dialog._last_edit_state = dialog._snapshot_edit_state()
            button = dialog.table.cellWidget(0, 5)
            # La couleur sélectionnée est portée par la propriété, pas le libellé visuel.
            button.setProperty("subtitleColor", "#00FF00")
            dialog._refresh_preview()
            self.assertEqual(dialog.video_widget._subtitle_colors, ["#00FF00"])
            dialog._capture_edit_state()
            self.assertEqual(dialog.subtitles[0].color, "#00FF00")
            dialog.undo_stack.undo()
            self.assertEqual(dialog.table.cellWidget(0, 5).property("subtitleColor"), "#FF0000")
            dialog.undo_stack.redo()
            self.assertEqual(dialog.table.cellWidget(0, 5).property("subtitleColor"), "#00FF00")
            dialog._save_overlay_rows()
            self.assertEqual(dialog.clip.subtitles[0].color, "#00FF00")
        finally:
            dialog.close()
            dialog.deleteLater()
            self.app.processEvents()

    def test_preview_zoom_controls_are_independent_and_not_export_settings(self):
        clip = Clip(1_000, 5_000, 1)
        dialog = SubtitleDialog(clip.subtitles, self.window, clip=clip)
        try:
            dialog.subtitle_preview_zoom[0].setValue(175)
            dialog.source_preview_zoom[0].setValue(200)
            dialog.output_preview_zoom[0].setValue(250)
            self.assertEqual(dialog.video_widget.preview_zoom, 1.75)
            self.assertEqual(dialog.source_video_widget.preview_zoom, 2.0)
            self.assertEqual(dialog.general_video_widget.preview_zoom, 2.5)
            self.assertEqual(dialog.zoom_slider.value(), 100)
            self.assertEqual(dialog.clip.portrait_composition.zoom, 1.0)
        finally:
            dialog.close()
            dialog.deleteLater()
            self.app.processEvents()

    def test_ctrl_z_and_ctrl_y_restore_dialog_draft_settings(self):
        clip = Clip(1_000, 5_000, 1)
        dialog = SubtitleDialog(clip.subtitles, self.window, clip=clip)
        try:
            dialog.zoom_slider.setValue(150)
            dialog._capture_edit_state()
            self.assertTrue(dialog.undo_stack.canUndo())
            dialog.show()
            dialog.zoom_slider.setFocus()
            QTest.keyClick(dialog.zoom_slider, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
            self.assertEqual(dialog.zoom_slider.value(), 100)
            QTest.keyClick(dialog.zoom_slider, Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
            self.assertEqual(dialog.zoom_slider.value(), 150)

            dialog.subtitle_x_slider.setValue(30)
            dialog._capture_edit_state()
            self.assertTrue(dialog._default_position_changed)
            QTest.keyClick(dialog.subtitle_x_slider, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
            self.assertEqual(dialog.subtitle_x_slider.value(), 50)
            self.assertFalse(dialog._default_position_changed)
            QTest.keyClick(dialog.subtitle_x_slider, Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
            self.assertEqual(dialog.subtitle_x_slider.value(), 30)
            self.assertTrue(dialog._default_position_changed)
        finally:
            dialog.close()
            dialog.deleteLater()
            self.app.processEvents()



    def test_clip_settings_edit_can_be_undone_and_redone(self):
        original = Clip(1_000, 5_000, 1)
        updated = Clip(1_000, 5_000, 1, subtitle_font_size=42)
        self.window.clips = [original]
        self.window._set_clips(self.window.clips, 0)

        self.window._replace_clip(original, updated, "Edit subtitles and settings")

        self.window.undo_stack.undo()
        self.assertEqual(self.window.clips, [original])
        self.window.undo_stack.redo()
        self.assertEqual(self.window.clips, [updated])
        self.assertEqual(self.window.clips[0].subtitle_font_size, 42)

    def test_remove_clip_undo_restores_clips_and_selection(self):
        first = Clip(1_000, 3_000, 1)
        second = Clip(4_000, 8_000, 2)
        self.window.clips = [first, second]
        self.window._set_clips(self.window.clips, 1)

        self.window.remove_clip(second)

        self.assertEqual([(clip.number, clip.start_ms) for clip in self.window.clips], [(1, 1_000)])
        self.window.undo_stack.undo()
        self.assertEqual(self.window.clips, [first, second])
        self.assertEqual(self.window._selected_clip(), second)
        self.window.undo_stack.redo()
        self.assertEqual(len(self.window.clips), 1)
        self.assertEqual(self.window.clips[0].number, 1)

    def test_loading_video_clears_undo_history(self):
        self.window.clips = [Clip(1_000, 5_000, 1)]
        self.window._record_clip_state([], "Add clip")
        self.assertTrue(self.window.undo_stack.canUndo())
        with (
            patch.object(self.window.video_player.player, "setSource"),
            patch.object(self.window.video_player.player, "play"),
            patch.object(self.window.clip_preview.player, "setSource"),
            patch.object(self.window, "start_video_probe"),
        ):
            self.window._load_video("another-video.mp4")

        self.assertEqual(self.window.undo_stack.count(), 0)
        self.assertFalse(self.window.undo_stack.canUndo())
        self.assertEqual(self.window.clips, [])

    def test_loading_project_clears_undo_history(self):
        self.window.clips = [Clip(1_000, 5_000, 1)]
        self.window._record_clip_state([], "Add clip")
        with tempfile.NamedTemporaryFile() as source:
            project = Project(source.name, (Clip(2_000, 6_000, 1),))
            with (
                patch("app.ui.main_window.QFileDialog.getOpenFileName", return_value=("test.json", "")),
                patch("app.ui.main_window.Project.load", return_value=project),
                patch.object(self.window.video_player.player, "setSource"),
                patch.object(self.window.video_player.player, "play"),
                patch.object(self.window.clip_preview.player, "setSource"),
                patch.object(self.window, "start_video_probe"),
            ):
                self.window.open_project()

        self.assertEqual(self.window.undo_stack.count(), 0)
        self.assertFalse(self.window.undo_stack.canUndo())
        self.assertEqual([(clip.start_ms, clip.end_ms) for clip in self.window.clips], [(2_000, 6_000)])
        self.assertIsNone(self.window._selected_clip())


if __name__ == "__main__":
    unittest.main()
