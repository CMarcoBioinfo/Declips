"""Tests de sauvegarde et de réouverture des projets Declips."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QTranslator
from PySide6.QtWidgets import QApplication

from app.models.clip import Clip
from app.models.project import Project
from app.models.subtitle import Subtitle
from app.models.video_composition import VideoComposition
from app.models.video_view import VideoView
from app.ui.main_window import MainWindow


class ProjectModelTests(unittest.TestCase):
    def test_project_round_trip_preserves_source_clips_and_clip_subtitles(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "vod.mp4"
            source.touch()
            project_path = Path(directory) / "edit.declic.json"
            clip = Clip(1250, 8000, 1, (Subtitle(0, 1200, "Hello"),), 36, "top")
            project = Project(str(source), (clip, Clip(9000, 14000, 2)))

            project.save(project_path)
            restored = Project.load(project_path)

            self.assertEqual(restored, project)
            self.assertEqual(json.loads(project_path.read_text())["version"], 8)
            self.assertEqual(restored.clips[0].subtitles, (Subtitle(0, 1200, "Hello", 36, "top"),))
            self.assertEqual(restored.clips[0].subtitle_position, "top")
            self.assertEqual(json.loads(project_path.read_text())["version"], 8)

    def test_mixed_overlay_text_layer_order_survives_project_save_and_reload(self):
        from app.models.video_overlay import VideoOverlay

        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "vod.mp4"
            source.touch()
            project_path = Path(directory) / "layers.json"
            subtitle = Subtitle(0, 1000, "Text")
            overlay = VideoOverlay("image.png", start_ms=0, end_ms=1000)
            order = (("overlay", 0), ("subtitle", 0))
            project = Project(str(source), (Clip(0, 2000, 1, (subtitle,), overlays=(overlay,),
                                                   layer_order=order),))
            project.save(project_path)
            self.assertEqual(Project.load(project_path), project)
            self.assertEqual(json.loads(project_path.read_text())["clips"][0]["layer_order"],
                             [["overlay", 0], ["subtitle", 0]])

    def test_subtitle_colors_survive_project_save_and_reload(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "vod.mp4"
            project_path = Path(directory) / "colored.declic.json"
            subtitle = Subtitle(0, 1500, "Color", color="#00AABB")
            project = Project(str(source), (Clip(0, 3000, 1, (subtitle,)),))
            project.save(project_path)
            self.assertEqual(Project.load(project_path), project)
            self.assertEqual(Project.load(project_path).clips[0].subtitles[0].color, "#00AABB")

    def test_per_subtitle_styles_survive_project_save_and_reload(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "vod.mp4"
            source.touch()
            project_path = Path(directory) / "styled.declic.json"
            subtitles = (
                Subtitle(0, 1500, "Top", 24, "top"),
                Subtitle(500, 2000, "Bottom", 48, "bottom"),
            )
            project = Project(str(source), (Clip(0, 3000, 1, subtitles),))

            project.save(project_path)
            restored = Project.load(project_path)

            self.assertEqual(restored, project)
            self.assertEqual(restored.clips[0].subtitles, subtitles)

    def test_legacy_global_subtitles_are_migrated_clipped_and_retimed(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "vod.mp4"
            source.touch()
            project_path = Path(directory) / "edit.json"
            project_path.write_text(json.dumps({
                "version": 1, "source": str(source),
                "clips": [{"start_ms": 1000, "end_ms": 3000, "number": 1},
                          {"start_ms": 4000, "end_ms": 6000, "number": 2}],
                "subtitles": [{"start_ms": 500, "end_ms": 1500, "text": "Crossing"},
                              {"start_ms": 4500, "end_ms": 5000, "text": "Only second"}],
            }))
            restored = Project.load(project_path)
            self.assertEqual(restored.clips[0].subtitles, (Subtitle(0, 500, "Crossing", 30, "bottom"),))
            self.assertEqual(restored.clips[1].subtitles, (Subtitle(500, 1000, "Only second", 30, "bottom"),))
            restored.save(project_path)
            self.assertEqual(json.loads(project_path.read_text())["version"], 8)

    def test_v2_project_migrates_with_default_compositions(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "vod.mp4"
            project_path = Path(directory) / "v2.json"
            project_path.write_text(json.dumps({
                "version": 2, "source": str(source),
                "clips": [{"start_ms": 0, "end_ms": 1000, "number": 1}],
            }))

            restored = Project.load(project_path)

            self.assertEqual(restored.clips[0].portrait_composition, VideoComposition())
            self.assertEqual(restored.clips[0].landscape_composition, VideoComposition())
            restored.save(project_path)
            self.assertEqual(json.loads(project_path.read_text())["version"], 8)

    def test_visual_settings_survive_project_save_and_reload(self):
        from app.models.video_overlay import VideoOverlay

        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source.mp4"
            source.touch()
            project_path = Path(directory) / "visuals.json"
            clip = Clip(0, 3000, 1, subtitle_font_family="Arial",
                        overlays=(VideoOverlay("badge.gif", 0.7, 0.2, 0.15, 500, 1800),),
                        dual_region=True, camera_region=(0.1, 0.05, 0.8, 0.3),
                        gameplay_region=(0.0, 0.4, 1.0, 0.6))
            Project(str(source), (clip,)).save(project_path)
            restored = Project.load(project_path)
            self.assertEqual(restored.clips[0], clip)
            self.assertEqual(json.loads(project_path.read_text())["version"], 8)
            self.assertEqual(restored.clips[0].overlays[0].start_ms, 500)
            self.assertEqual(restored.clips[0].overlays[0].end_ms, 1800)

    def test_video_views_and_subtitle_fonts_survive_project_save_and_reload(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "vod.mp4"
            project_path = Path(directory) / "views.json"
            subtitle = Subtitle(0, 1200, "Styled", 36, "bottom", font_family="Arial")
            views = (VideoView(0.1, 0.2, 0.5, 0.6, 0.0, 0.0, 0.5, 1.0, "Face camera"),
                     VideoView(0.0, 0.0, 1.0, 1.0, 0.5, 0.0, 0.5, 1.0, "Game capture"))
            clip = Clip(0, 2000, 1, (subtitle,), video_views=views)
            Project(str(source), (clip,)).save(project_path)
            restored = Project.load(project_path)
            self.assertEqual(restored.clips[0], clip)
            self.assertEqual(json.loads(project_path.read_text())["version"], 8)

    def test_unnamed_legacy_video_views_load_with_default_zone_name(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "vod.mp4"
            project_path = Path(directory) / "legacy-view.json"
            Project(str(source), (Clip(0, 1000, 1, video_views=(VideoView(),)),)).save(project_path)
            payload = json.loads(project_path.read_text())
            payload["clips"][0]["video_views"][0].pop("name")
            project_path.write_text(json.dumps(payload))

            restored = Project.load(project_path)

            self.assertEqual(restored.clips[0].video_views[0].name, "Zone")

    def test_compositions_survive_project_save_and_reload(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "vod.mp4"
            project_path = Path(directory) / "composed.json"
            clip = Clip(0, 1000, 1, portrait_composition=VideoComposition("solid", 1.4, 0.2, 0.8),
                        landscape_composition=VideoComposition("crop", 2.0, 0.7, 0.3))

            Project(str(source), (clip,)).save(project_path)

            self.assertEqual(Project.load(project_path).clips[0], clip)

    def test_project_allows_overlapping_subtitles_and_rejects_invalid_intervals(self):
        with self.assertRaises(ValueError):
            Subtitle(1000, 1000, "invalid")
        clip = Clip(0, 4000, 1, (Subtitle(0, 2000, "one"), Subtitle(1000, 3000, "two")))
        self.assertEqual(len(clip.subtitles), 2)

    def test_project_resolves_relative_source_from_project_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project_path = root / "edit.json"
            project_path.write_text(json.dumps({
                "version": 1,
                "source": "vod.mp4",
                "clips": [],
            }))

            self.assertEqual(Project.load(project_path).source, str(root / "vod.mp4"))

    def test_invalid_project_data_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            project_path = Path(directory) / "invalid.json"
            for payload in (
                "not json",
                json.dumps({"version": 99, "source": "vod.mp4", "clips": []}),
                json.dumps({"version": 1, "source": "vod.mp4", "clips": [{"start_ms": 9, "end_ms": 1, "number": 1}]}),
            ):
                with self.subTest(payload=payload):
                    project_path.write_text(payload)
                    with self.assertRaises(ValueError):
                        Project.load(project_path)


class ProjectWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = MainWindow(QTranslator(self.app))

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()

    def test_project_buttons_are_available_only_when_video_is_loaded(self):
        self.assertEqual(self.window.open_project_button.text(), "Open project")
        self.assertEqual(self.window.save_project_button.text(), "Save project")
        self.assertFalse(self.window.save_project_button.isEnabled())
        self.assertFalse(self.window.export_button.isEnabled())
        self.window.video_path = "/tmp/vod.mp4"
        self.window.clips = [Clip(0, 1000, 1)]
        self.window.update_texts()
        self.assertTrue(self.window.save_project_button.isEnabled())
        self.assertTrue(self.window.export_button.isEnabled())

    def test_project_controls_are_translated_into_french(self):
        self.window.switch_language()
        try:
            self.assertEqual(self.window.open_project_button.text(), "Ouvrir un projet")
            self.assertEqual(self.window.save_project_button.text(), "Enregistrer le projet")
        finally:
            self.window.switch_language()

    def test_save_project_writes_current_video_and_clips(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "vod.mp4"
            source.touch()
            output = Path(directory) / "edit"
            expected_output = output.with_name("edit.declips.json")
            self.window.video_path = str(source)
            self.window.clips = [Clip(1000, 5000, 1)]
            with (
                patch("app.ui.main_window.QFileDialog.getSaveFileName", return_value=(str(output), "")) as save_dialog,
                patch("app.ui.main_window.QMessageBox.information") as information,
            ):
                self.window.save_project()
            self.assertEqual(save_dialog.call_args.args[2], str(source.with_suffix(".declips.json")))
            self.assertEqual(Project.load(expected_output), Project(str(source), tuple(self.window.clips)))
            information.assert_called_once()

    def test_open_project_restores_video_and_clips(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "vod.mp4"
            source.touch()
            project_path = Path(directory) / "edit.json"
            Project(str(source), (Clip(1000, 5000, 1), Clip(7000, 9000, 2))).save(project_path)
            with (
                patch("app.ui.main_window.QFileDialog.getOpenFileName", return_value=(str(project_path), "")),
                patch.object(self.window, "start_video_probe"),
                patch.object(self.window.video_player, "set_video") as set_video,
                patch.object(self.window.clip_preview, "set_source") as set_preview_source,
            ):
                self.window.open_project()
            self.assertEqual(self.window.video_path, str(source))
            self.assertEqual(self.window.clips, [Clip(1000, 5000, 1), Clip(7000, 9000, 2)])
            self.assertEqual(self.window.clip_list.count, 2)
            self.assertEqual(self.window.clip_list.items.item(0).text(), "Clip 1: 00:00:01 – 00:00:05")
            set_video.assert_called_once_with(str(source))
            set_preview_source.assert_called_once_with(str(source))

    def test_open_project_rejects_missing_source_without_replacing_session(self):
        with tempfile.TemporaryDirectory() as directory:
            project_path = Path(directory) / "edit.json"
            Project(str(Path(directory) / "missing.mp4"), (Clip(1000, 5000, 1),)).save(project_path)
            self.window.video_path = "/tmp/current.mp4"
            current_clip = Clip(2000, 6000, 1)
            self.window.clips = [current_clip]
            with (
                patch("app.ui.main_window.QFileDialog.getOpenFileName", return_value=(str(project_path), "")),
                patch("app.ui.main_window.QMessageBox.critical") as critical,
            ):
                self.window.open_project()
            self.assertEqual(self.window.video_path, "/tmp/current.mp4")
            self.assertEqual(self.window.clips, [current_clip])
            critical.assert_called_once()


if __name__ == "__main__":
    unittest.main()
