"""Tests du service d'export FFmpeg et de son dialogue Qt."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings, QTranslator, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit

from app.models.clip import Clip
from app.models.project import Project
from app.models.subtitle import Subtitle
from app.models.video_composition import VideoComposition
from app.services.video_export import (_build_export_command, _write_clip_ass, _write_clip_subtitles,
                                       export_clip, unique_output_name, validate_output_names)
from app.ui.export_dialog import ExportDialog


class VideoExportServiceTests(unittest.TestCase):
    def test_names_require_simple_unique_names_for_selected_container(self):
        self.assertEqual(validate_output_names(["clip_001.mp4"]), ("clip_001.mp4",))
        self.assertEqual(validate_output_names(["clip.webm"], "webm_vp9"), ("clip.webm",))
        for names, video_format in (([], "mp4_h264"), (["../bad.mp4"], "mp4_h264"),
                                    (["clip.mov"], "mp4_h264"), (["a.mp4", "A.mp4"], "mp4_h264"),
                                    (["clip.mp4"], "webm_vp9")):
            with self.subTest(names=names, video_format=video_format), self.assertRaises(ValueError):
                validate_output_names(names, video_format)

    def test_export_command_contains_format_and_quality_options(self):
        format_codecs = (("mp4_h264", "libx264", "aac"),
                         ("mp4_h265", "libx265", "aac"),
                         ("webm_vp9", "libvpx-vp9", "libopus"))
        quality_options = (("480p", "480:854", {"mp4_h264": "28", "mp4_h265": "30", "webm_vp9": "34"}),
                           ("720p", "720:1280", {"mp4_h264": "25", "mp4_h265": "27", "webm_vp9": "32"}),
                           ("1080p", "1080:1920", {"mp4_h264": "22", "mp4_h265": "24", "webm_vp9": "30"}))
        cases = ((video_format, quality, video_codec, audio_codec, resolution, crfs[video_format])
                 for video_format, video_codec, audio_codec in format_codecs
                 for quality, resolution, crfs in quality_options)
        for video_format, quality, video_codec, audio_codec, resolution, crf in cases:
            with self.subTest(video_format=video_format, quality=quality):
                command = _build_export_command("ffmpeg", "source.mp4", Clip(0, 1000, 1),
                                                "output", video_format, quality)
                self.assertEqual(command[command.index("-c:v") + 1], video_codec)
                self.assertEqual(command[command.index("-c:a") + 1], audio_codec)
                self.assertEqual(command[command.index("-crf") + 1], crf)
                filter_graph = command[command.index("-filter_complex") + 1]
                self.assertIn(f"scale={resolution}:force_original_aspect_ratio=decrease", filter_graph)
                self.assertEqual(command[-1], "output")

    def test_export_command_supports_portrait_and_landscape(self):
        portrait = _build_export_command("ffmpeg", "source.mp4", Clip(0, 1000, 1), "output",
                                         quality="720p", orientation="portrait")
        landscape = _build_export_command("ffmpeg", "source.mp4", Clip(0, 1000, 1), "output",
                                          quality="720p", orientation="landscape")
        portrait_filter = portrait[portrait.index("-filter_complex") + 1]
        landscape_filter = landscape[landscape.index("-filter_complex") + 1]
        self.assertIn("scale=720:1280:force_original_aspect_ratio=decrease", portrait_filter)
        self.assertIn("scale=1280:720:force_original_aspect_ratio=decrease", landscape_filter)
        self.assertTrue(landscape_filter.startswith("[0:v]split=2"))
        self.assertNotIn("transpose", landscape_filter)
        self.assertIn("scale=180:320", portrait_filter)
        self.assertIn("scale=320:180", landscape_filter)
        with self.assertRaises(ValueError):
            _build_export_command("ffmpeg", "source.mp4", Clip(0, 1000, 1), "output",
                                  orientation="sideways")

    def test_composition_modes_build_expected_filter_graphs(self):
        expected = {
            "blur": ("split=2", "boxblur=12:6", "overlay=(W-w)*0.250000:(H-h)*0.750000"),
            "solid": ("color=c=black:s=720x1280", "overlay=(W-w)*0.250000:(H-h)*0.750000"),
            "crop": ("crop=720:1280:(iw-720)*0.250000:(ih-1280)*0.750000",
                     "scale=iw*1.500000:ih*1.500000"),
        }
        for mode, fragments in expected.items():
            with self.subTest(mode=mode):
                clip = Clip(0, 1000, 1, portrait_composition=VideoComposition(mode, 1.5, 0.25, 0.75))
                command = _build_export_command("ffmpeg", "source.mp4", clip, "output", quality="720p")
                graph = command[command.index("-filter_complex") + 1]
                for fragment in fragments:
                    self.assertIn(fragment, graph)

    def test_export_bands_keep_profile_dimensions_and_reduce_video_area(self):
        clip = Clip(0, 1000, 1,
                    portrait_composition=VideoComposition("solid", 1.0, 0.5, 0.5, 0.1),
                    landscape_composition=VideoComposition("blur", 1.0, 0.5, 0.5, 0.1))
        portrait = _build_export_command("ffmpeg", "source.mp4", clip, "output", quality="720p")
        landscape = _build_export_command("ffmpeg", "source.mp4", clip, "output",
                                          quality="720p", orientation="landscape")
        portrait_graph = portrait[portrait.index("-filter_complex") + 1]
        landscape_graph = landscape[landscape.index("-filter_complex") + 1]
        self.assertIn("color=c=black:s=720x1280", portrait_graph)
        self.assertIn("scale=720:1024", portrait_graph)
        self.assertIn("color=c=black:s=1280x720", landscape_graph)
        self.assertIn("scale=1280:576", landscape_graph)

    def test_export_command_uses_orientation_specific_clip_composition(self):
        clip = Clip(0, 1000, 1, portrait_composition=VideoComposition("solid"),
                    landscape_composition=VideoComposition("crop", 1.5, 0.2, 0.8))

        portrait = _build_export_command("ffmpeg", "source.mp4", clip, "portrait")
        landscape = _build_export_command("ffmpeg", "source.mp4", clip, "landscape",
                                          orientation="landscape")

        self.assertIn("color=c=black", portrait[portrait.index("-filter_complex") + 1])
        self.assertIn("crop=1920:1080", landscape[landscape.index("-filter_complex") + 1])

    def test_video_composition_rejects_invalid_values(self):
        for values in (("unknown", 1, 0.5, 0.5), ("blur", 0.9, 0.5, 0.5),
                       ("crop", 1, -0.1, 0.5), ("solid", 1, 0.5, 1.1)):
            with self.subTest(values=values), self.assertRaises(ValueError):
                VideoComposition(*values)

    def test_composed_preview_paints_all_modes_in_both_orientations(self):
        from app.ui.video_player import VideoDisplayWidget

        app = QApplication.instance() or QApplication([])
        widget = VideoDisplayWidget(minimum_size=(0, 0))
        widget.resize(320, 240)
        widget.frame_image = QImage(640, 360, QImage.Format.Format_RGB32)
        widget.frame_image.fill(0x00FFFFFF)
        for orientation in ("portrait", "landscape"):
            for mode in ("blur", "solid", "crop"):
                with self.subTest(orientation=orientation, mode=mode):
                    widget.set_composition(VideoComposition(mode, 1.5, 0.2, 0.8), orientation)
                    output = QImage(widget.size(), QImage.Format.Format_RGB32)
                    output.fill(0)
                    painter = QPainter(output)
                    widget._paint_composed_frame(painter, widget._composition_canvas_rect())
                    painter.end()
                    self.assertFalse(output.isNull())
        widget.close()

    def test_export_command_rejects_unknown_format_and_quality(self):
        for video_format, quality in (("avi", "1080p"), ("mp4_h264", "4k")):
            with self.subTest(video_format=video_format, quality=quality), self.assertRaises(ValueError):
                _build_export_command("ffmpeg", "source.mp4", Clip(0, 1000, 1),
                                      "output", video_format, quality)

    def test_unique_name_never_reuses_existing_file(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "clip.mp4").touch()
            Path(directory, "clip_2.mp4").touch()
            Path(directory, "clip_001.mp4").touch()
            self.assertEqual(unique_output_name(directory, "clip.mp4"), "clip_3.mp4")
            self.assertEqual(unique_output_name(directory, "clip_001.mp4"), "clip_002.mp4")
            self.assertEqual(unique_output_name(directory, "clip_001.mp4", ("clip_002.mp4",)), "clip_003.mp4")

    def test_clip_owned_subtitles_are_exported_in_relative_time(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "clip.srt"
            clip = Clip(1000, 2600, 1, (Subtitle(0, 500, "First"), Subtitle(900, 1500, "Second")))
            _write_clip_subtitles(clip, clip.subtitles, output, relative=True)
            content = output.read_text(encoding="utf-8-sig")
            self.assertIn("00:00:00,000 --> 00:00:00,500", content)
            self.assertIn("00:00:00,900 --> 00:00:01,500", content)
            self.assertNotIn("other clip", content)

    def test_overlapping_subtitles_and_long_text_are_preserved_in_srt(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "clip.srt"
            first = Subtitle(0, 2000, "Streamer sentence " + "x" * 70)
            second = Subtitle(500, 1500, "Twitch: channelname")
            clip = Clip(0, 3000, 1, (first, second))
            _write_clip_subtitles(clip, clip.subtitles, output, relative=True)
            content = output.read_text(encoding="utf-8-sig")
            self.assertIn("Streamer sentence", content)
            self.assertIn("Twitch: channelname", content)
            self.assertGreater(content.count(" --> "), 1)
            overlap_cue = content.split("00:00:00,500 --> 00:00:01,500", 1)[1]
            self.assertIn("Streamer sentence", overlap_cue)
            self.assertIn("Twitch: channelname", overlap_cue)
            self.assertIn("\n" + "x" * 42 + "\n", content)

    def test_ass_export_scales_subtitle_size_with_output_resolution(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "clip.ass"
            subtitle = Subtitle(0, 1000, "Scaled", 36, "bottom")
            _write_clip_ass(Clip(0, 1000, 1), (subtitle,), output,
                            resolution=(480, 854))
            content = output.read_text(encoding="utf-8")
            self.assertIn("PlayResX: 480", content)
            self.assertIn("PlayResY: 854", content)
            self.assertIn("Style: Subtitle0,DejaVu Sans,16", content)

    def test_ass_positions_use_output_canvas_coordinates_and_respect_bands(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "positioned.ass"
            subtitle = Subtitle(0, 1000, "Positioned", 30, "bottom", 0.25, 0.75)
            composition = VideoComposition("solid", 1.0, 0.5, 0.5, 0.1)
            _write_clip_ass(Clip(0, 1000, 1), (subtitle,), output,
                            resolution=(720, 1280), composition=composition)
            content = output.read_text(encoding="utf-8")
            self.assertIn("\\pos(180,960)", content)
            self.assertIn("Style: Subtitle0,DejaVu Sans,20", content)

            _write_clip_ass(Clip(0, 1000, 1), (subtitle,), output,
                            resolution=(1280, 720))
            content = output.read_text(encoding="utf-8")
            self.assertIn("\\pos(320,540)", content)
            self.assertIn("Style: Subtitle0,DejaVu Sans,36", content)

    def test_ass_export_preserves_each_subtitle_style(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "clip.ass"
            subtitles = (
                Subtitle(0, 1500, "Top text", 24, "top"),
                Subtitle(500, 2000, "Bottom text", 48, "bottom"),
            )
            _write_clip_ass(Clip(0, 3000, 1, subtitles), subtitles, output)
            content = output.read_text(encoding="utf-8")
            self.assertIn("Style: Subtitle0,DejaVu Sans,24", content)
            self.assertIn("Style: Subtitle1,DejaVu Sans,48", content)
            self.assertIn(",8,40,40,40,1", content)
            self.assertIn(",2,40,40,40,1", content)
            self.assertIn("Dialogue: 0,0:00:00.00,0:00:01.50,Subtitle0", content)
            self.assertIn("Top text", content)
            self.assertIn("Bottom text", content)

    def test_clip_subtitles_are_filtered_and_retimed_to_clip(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "clip.srt"
            subtitles = (Subtitle(500, 1500, "Crossing"), Subtitle(1500, 2500, "Inside"), Subtitle(2700, 3000, "After"))
            _write_clip_subtitles(Clip(1000, 2600, 1), subtitles, output, relative=False)
            content = output.read_text(encoding="utf-8-sig")
            self.assertIn("00:00:00,000 --> 00:00:00,500", content)
            self.assertIn("00:00:00,500 --> 00:00:01,500", content)
            self.assertIn("Crossing", content)
            self.assertIn("Inside", content)
            self.assertNotIn("After", content)

    @unittest.skipUnless(__import__("shutil").which("ffmpeg"), "FFmpeg unavailable")
    def test_ffmpeg_exports_each_format_and_quality(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory, "source.mp4")
            subprocess.run([
                "ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                "testsrc=size=160x120:rate=12", "-f", "lavfi", "-i",
                "sine=frequency=1000:sample_rate=44100", "-t", "1", "-c:v",
                "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(source),
            ], check=True, capture_output=True)
            format_cases = (("mp4_h264", ".mp4", "h264", "aac"),
                            ("mp4_h265", ".mp4", "hevc", "aac"),
                            ("webm_vp9", ".webm", "vp9", "opus"))
            quality_cases = (("480p", 480, 854), ("720p", 720, 1280), ("1080p", 1080, 1920))
            orientations = (("portrait", False), ("landscape", True))
            cases = ((video_format, quality, extension, expected_video, expected_audio,
                      width, height, orientation, swapped)
                     for video_format, extension, expected_video, expected_audio in format_cases
                     for quality, width, height in quality_cases
                     for orientation, swapped in orientations)
            for (video_format, quality, extension, expected_video, expected_audio,
                 width, height, orientation, swapped) in cases:
                with self.subTest(video_format=video_format, quality=quality, orientation=orientation):
                    output = Path(directory, f"clip-{video_format}-{quality}-{orientation}{extension}")
                    export_clip(source, Clip(0, 800, 1), output,
                                video_format=video_format, quality=quality, orientation=orientation)
                    streams = json.loads(subprocess.run([
                        "ffprobe", "-v", "error", "-show_entries",
                        "stream=codec_type,codec_name,width,height", "-of", "json", str(output),
                    ], check=True, capture_output=True, text=True).stdout)["streams"]
                    video = next(stream for stream in streams if stream["codec_type"] == "video")
                    audio = next(stream for stream in streams if stream["codec_type"] == "audio")
                    self.assertEqual(video["codec_name"], expected_video)
                    expected_size = (height, width) if swapped else (width, height)
                    self.assertEqual((video["width"], video["height"]), expected_size)
                    self.assertEqual(audio["codec_name"], expected_audio)
                    self.assertGreater(output.stat().st_size, 0)

    @unittest.skipUnless(__import__("shutil").which("ffmpeg"), "FFmpeg unavailable")
    def test_ffmpeg_landscape_orientation_handles_portrait_and_landscape_sources(self):
        with tempfile.TemporaryDirectory() as directory:
            for source_orientation, size in (("portrait", "120x160"), ("landscape", "160x120")):
                with self.subTest(source_orientation=source_orientation):
                    source = Path(directory, f"source-{source_orientation}.mp4")
                    output = Path(directory, f"output-{source_orientation}.mp4")
                    subprocess.run([
                        "ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                        f"testsrc=size={size}:rate=12", "-t", "0.5", "-c:v", "libx264",
                        "-pix_fmt", "yuv420p", str(source),
                    ], check=True, capture_output=True)
                    export_clip(source, Clip(0, 400, 1), output,
                                quality="480p", orientation="landscape")
                    video = json.loads(subprocess.run([
                        "ffprobe", "-v", "error", "-select_streams", "v:0",
                        "-show_entries", "stream=width,height", "-of", "json", str(output),
                    ], check=True, capture_output=True, text=True).stdout)["streams"][0]
                    self.assertEqual((video["width"], video["height"]), (854, 480))

    @unittest.skipUnless(__import__("shutil").which("ffmpeg"), "FFmpeg unavailable")
    def test_ffmpeg_exports_clip_with_audio_and_does_not_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory, "source.mp4")
            output = Path(directory, "clip.mp4")
            subprocess.run([
                "ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                "testsrc=size=160x120:rate=12", "-f", "lavfi", "-i",
                "sine=frequency=1000:sample_rate=44100", "-t", "2", "-c:v",
                "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(source),
            ], check=True, capture_output=True)
            percentages = []
            result = export_clip(source, Clip(300, 1200, 1), output, percentages.append)
            self.assertEqual(result, output)
            self.assertGreater(output.stat().st_size, 0)
            streams = json.loads(subprocess.run([
                "ffprobe", "-v", "error", "-show_entries",
                "stream=codec_type,codec_name,width,height", "-of", "json", str(output),
            ], check=True, capture_output=True, text=True).stdout)["streams"]
            video = next(stream for stream in streams if stream["codec_type"] == "video")
            audio = next(stream for stream in streams if stream["codec_type"] == "audio")
            self.assertEqual((video["width"], video["height"]), (1080, 1920))
            self.assertEqual(video["codec_name"], "h264")
            self.assertEqual(audio["codec_name"], "aac")
            self.assertEqual(percentages[-1], 100)
            with self.assertRaises(FileExistsError):
                export_clip(source, Clip(300, 1200, 1), output)
            self.assertFalse(list(Path(directory).glob("*.partial.mp4")))

            subtitled_output = Path(directory, "clip-with-subtitles.mp4")
            subtitled_clip = Clip(300, 1200, 1, (Subtitle(100, 800, "A visible subtitle"),), 36, "top")
            export_clip(source, subtitled_clip, subtitled_output)
            self.assertGreater(subtitled_output.stat().st_size, 0)
            self.assertFalse(list(Path(directory).glob("*.srt")))
            self.assertFalse(list(Path(directory).glob("*.ass")))
            def frame_hash(video_path):
                decoded = subprocess.run([
                    "ffmpeg", "-v", "error", "-ss", "0.5", "-i", str(video_path),
                    "-frames:v", "1", "-vf", "scale=160:120", "-f", "framemd5", "-",
                ], check=True, capture_output=True, text=True).stdout
                return next(line.rsplit(",", 1)[-1].strip() for line in decoded.splitlines()
                            if line.startswith("0,"))
            self.assertNotEqual(frame_hash(output), frame_hash(subtitled_output))


class SubtitleDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.settings = QSettings()
        self.settings.beginGroup("subtitles")
        self.previous_subtitle_settings = {
            key: self.settings.value(key) for key in self.settings.allKeys()
        }
        self.settings.endGroup()
        self.settings.remove("subtitles")
        self.settings.sync()

    def tearDown(self):
        self.settings.remove("subtitles")
        for key, value in self.previous_subtitle_settings.items():
            if value is not None:
                self.settings.setValue(f"subtitles/{key}", value)
        self.settings.sync()

    def test_composition_presets_apply_and_persist_custom_configurations(self):
        from app.ui.subtitle_dialog import SubtitleDialog

        dialog = SubtitleDialog(clip=Clip(0, 4000, 1))
        self.assertEqual(dialog.composition_preset_combo.count(), 6)
        builtin = dialog.composition_preset_combo.findText("Portrait — black background")
        dialog._apply_composition_preset(builtin)
        self.assertEqual(dialog.composition_mode.currentData(), "solid")
        self.assertEqual(dialog.orientation_combo.currentData(), "portrait")

        dialog.zoom_slider.setValue(175)
        dialog.center_x_slider.setValue(35)
        with patch("app.ui.subtitle_dialog.QInputDialog.getText", return_value=("My layout", True)):
            dialog._save_composition_preset()
        self.assertEqual(dialog.composition_preset_combo.currentText(), "My layout")
        self.assertTrue(dialog.delete_composition_preset_button.isEnabled())
        dialog.close()

        restored = SubtitleDialog(clip=Clip(0, 4000, 1))
        saved = restored.composition_preset_combo.findText("My layout")
        self.assertGreaterEqual(saved, 0)
        restored._apply_composition_preset(saved)
        self.assertEqual(restored.zoom_slider.value(), 175)
        self.assertEqual(restored.center_x_slider.value(), 35)
        restored.composition_preset_combo.setCurrentIndex(saved)
        restored._delete_composition_preset()
        self.assertEqual(restored.composition_preset_combo.findText("My layout"), -1)
        restored.close()

    def test_subtitle_dialog_configuration_labels_are_translated_into_french(self):
        from app.ui.subtitle_dialog import SubtitleDialog

        translator = QTranslator(self.app)
        translations = Path(__file__).parents[1] / "app" / "translations" / "app_fr.qm"
        self.assertTrue(translator.load(str(translations)))
        self.app.installTranslator(translator)
        try:
            dialog = SubtitleDialog(clip=Clip(0, 2000, 1))
            self.assertEqual(dialog.tabs.tabText(1), "Général")
            self.assertEqual(dialog.composition_preset_combo.itemText(0), "Choisir une configuration…")
            self.assertEqual(dialog.save_composition_preset_button.text(), "Enregistrer la configuration")
            self.assertEqual(dialog.save_position_preset_button.text(), "Enregistrer la position du texte")
            self.assertEqual(dialog.table.horizontalHeaderItem(3).text(), "Taille")
            dialog.close()
        finally:
            self.app.removeTranslator(translator)

    def test_custom_subtitle_position_presets_can_be_saved_reused_and_deleted(self):
        from app.ui.subtitle_dialog import SubtitleDialog

        subtitle = Subtitle(0, 1000, "Test")
        dialog = SubtitleDialog((subtitle,), clip=Clip(0, 2000, 1, (subtitle,)))
        dialog.table.setCurrentCell(0, 2)
        dialog.subtitle_x_slider.setValue(31)
        dialog.subtitle_y_slider.setValue(67)
        with patch("app.ui.subtitle_dialog.QInputDialog.getText", return_value=("My text spot", True)):
            dialog._save_position_preset()
        self.assertEqual(dialog.position_preset_combo.currentText(), "My text spot")
        self.assertEqual(dialog.position_preset_combo.currentData(), ("custom", 0.31, 0.67))
        self.assertTrue(dialog.delete_position_preset_button.isEnabled())
        dialog.position_preset_combo.setCurrentIndex(dialog.position_preset_combo.findText("Top right"))
        self.assertEqual((dialog.subtitle_x_slider.value(), dialog.subtitle_y_slider.value()), (88, 12))
        saved = dialog.position_preset_combo.findText("My text spot")
        dialog.position_preset_combo.setCurrentIndex(saved)
        self.assertEqual((dialog.subtitle_x_slider.value(), dialog.subtitle_y_slider.value()), (31, 67))
        dialog._delete_position_preset()
        self.assertEqual(dialog.position_preset_combo.findText("My text spot"), -1)
        dialog.close()

    def test_enter_commits_subtitle_text_and_size_without_accepting_dialog(self):
        from app.ui.subtitle_dialog import SubtitleDialog

        subtitle = Subtitle(0, 1000, "Original")
        dialog = SubtitleDialog((subtitle,), clip=Clip(0, 2000, 1, (subtitle,)))
        dialog.show()
        self.app.processEvents()
        dialog.table.setCurrentCell(0, 2)
        dialog.table.editItem(dialog.table.item(0, 2))
        self.app.processEvents()
        editor = dialog.table.findChild(QLineEdit)
        self.assertIsNotNone(editor)
        QTest.keyClick(editor, Qt.Key.Key_End)
        QTest.keyClicks(editor, " edited")
        QTest.keyClick(editor, Qt.Key.Key_Return)
        self.app.processEvents()

        self.assertTrue(dialog.isVisible())
        self.assertEqual(dialog.result(), 0)
        self.assertEqual(dialog.table.item(0, 2).text(), "Original edited")
        dialog.close()

        dialog = SubtitleDialog((subtitle,), clip=Clip(0, 2000, 1, (subtitle,)))
        dialog.show()
        self.app.processEvents()
        size = dialog.table.cellWidget(0, 3)
        size_editor = size.lineEdit()
        size_editor.setFocus()
        size_editor.selectAll()
        QTest.keyClicks(size_editor, "42")
        QTest.keyClick(size_editor, Qt.Key.Key_Return)
        self.app.processEvents()

        self.assertTrue(dialog.isVisible())
        self.assertEqual(dialog.result(), 0)
        self.assertEqual(size.value(), 42)
        dialog.close()

    def test_subtitle_editor_has_subtitle_and_general_tabs_without_losing_edits(self):
        from app.ui.subtitle_dialog import SubtitleDialog

        subtitle = Subtitle(1000, 2500, "First")
        dialog = SubtitleDialog((subtitle,), clip=Clip(0, 4000, 1, (subtitle,)))
        self.assertEqual(dialog.tabs.count(), 2)
        self.assertEqual([dialog.tabs.tabText(index) for index in range(2)], ["Subtitles", "General"])
        self.assertEqual(dialog.table.parentWidget(), dialog.editor_splitter)
        self.assertEqual(dialog.subtitle_x_slider.parentWidget(), dialog.subtitles_page)
        self.assertEqual(dialog.video_widget.parentWidget(), dialog.editor_splitter)
        self.assertIs(dialog.general_video_widget.parentWidget(), dialog.general_page)
        self.assertEqual(dialog.windowTitle(), "Subtitle editor")
        self.assertEqual(dialog.position_preset_combo.count(), 9)

        dialog.table.setCurrentCell(0, 2)
        dialog.table.item(0, 2).setText("Edited")
        dialog.subtitle_x_slider.setValue(27)
        dialog._update_preview_subtitle(1000)
        dialog.tabs.setCurrentWidget(dialog.general_page)
        self.assertEqual(dialog.table.currentRow(), 0)
        self.assertEqual(dialog.table.item(0, 2).text(), "Edited")
        self.assertEqual(dialog.subtitle_x_slider.value(), 27)
        self.assertEqual(dialog.video_widget.subtitle_overlays[0][0], "Edited")
        self.assertEqual(dialog.general_video_widget.subtitle_overlays[0][0], "Edited")
        dialog.close()

    def test_subtitle_timeline_seeks_relative_to_clip_and_stays_bounded(self):
        from app.ui.subtitle_dialog import SubtitleDialog

        clip = Clip(4_000, 10_000, 1)
        dialog = SubtitleDialog(source="/tmp/source.mp4", clip=clip)
        dialog._preview_media_loaded = True
        dialog._update_preview_timelines(6_500)
        self.assertEqual(dialog.subtitle_timeline.position, 2_500)
        self.assertEqual(dialog.general_timeline.position, 2_500)
        with (patch.object(dialog.player, "isSeekable", return_value=True),
              patch.object(dialog.player, "pause") as pause,
              patch.object(dialog.player, "setPosition") as set_position):
            dialog._seek_preview_position(500)
            set_position.assert_called_once_with(4_500)
            pause.assert_called_once_with()
            set_position.reset_mock()
            dialog._seek_preview_position(clip.duration_ms + 1_000)
            set_position.assert_called_once_with(clip.end_ms - 1)
        dialog.close()

    def test_subtitle_editor_seeks_to_clip_start_when_media_becomes_seekable(self):
        from PySide6.QtMultimedia import QMediaPlayer
        from app.ui.subtitle_dialog import SubtitleDialog

        clip = Clip(4000, 10000, 1, (Subtitle(1000, 2500, "Clip subtitle"),))
        dialog = SubtitleDialog(clip.subtitles, source="/tmp/source.mp4", clip=clip)
        with (
            patch.object(dialog.player, "isSeekable", return_value=False),
            patch.object(dialog.player, "setPosition") as set_position,
        ):
            dialog._preview_media_status_changed(QMediaPlayer.MediaStatus.LoadedMedia)
            self.assertTrue(dialog._preview_seek_pending)
            set_position.assert_not_called()

        with (
            patch.object(dialog.player, "isSeekable", return_value=True),
            patch.object(dialog.player, "pause") as pause,
            patch.object(dialog.player, "setPosition") as set_position,
        ):
            dialog._preview_media_status_changed(QMediaPlayer.MediaStatus.LoadedMedia)
            pause.assert_called_once_with()
            set_position.assert_called_once_with(clip.start_ms)
            self.assertFalse(dialog._preview_seek_pending)
        dialog.close()

    def test_subtitle_preview_shows_all_active_subtitles(self):
        from app.ui.subtitle_dialog import SubtitleDialog

        first = Subtitle(1000, 2500, "Spoken words")
        second = Subtitle(1000, 2500, "Twitch: streamer")
        clip = Clip(4000, 10000, 1, (first, second))
        dialog = SubtitleDialog(clip.subtitles, clip=clip)
        dialog._update_preview_subtitle(5500)
        self.assertEqual(dialog.video_widget.subtitle_overlays, [
            ("Spoken words", 30, "bottom"), ("Twitch: streamer", 30, "bottom")
        ])
        self.assertEqual(dialog.video_widget._subtitle_source_indices, [0, 1])
        dialog.close()

    def test_global_size_applies_to_all_subtitles_and_is_saved_in_the_clip(self):
        from app.ui.subtitle_dialog import SubtitleDialog

        subtitles = (Subtitle(0, 1000, "One", 24, "top"), Subtitle(1000, 2000, "Two", 48, "bottom"))
        clip = Clip(0, 3000, 1, subtitles)
        dialog = SubtitleDialog(subtitles, clip=clip)
        dialog.global_size_spin.setValue(42)
        dialog.apply_global_size_button.click()

        self.assertEqual([dialog.table.cellWidget(row, 3).value() for row in range(2)], [42, 42])
        self.assertEqual([item.font_size for item in dialog.subtitles], [42, 42])
        dialog._update_preview_subtitle(500)
        self.assertEqual([item[1] for item in dialog.video_widget.subtitle_overlays], [42])
        self.assertEqual([item[1] for item in dialog.general_video_widget.subtitle_overlays], [42])
        dialog._update_preview_subtitle(1500)
        self.assertEqual([item[1] for item in dialog.video_widget.subtitle_overlays], [42])
        self.assertEqual([item[1] for item in dialog.general_video_widget.subtitle_overlays], [42])
        dialog._accept_if_valid()
        self.assertEqual([item.font_size for item in dialog.subtitles], [42, 42])
        self.assertEqual(dialog.clip.subtitle_font_size, 42)
        self.assertEqual(QSettings().value("subtitles/font_size", type=int), 42)
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source.mp4"
            source.touch()
            project_path = Path(directory) / "project.json"
            project = Project(str(source), (Clip(0, 3000, 1, dialog.subtitles),))
            project.save(project_path)
            self.assertEqual(Project.load(project_path).clips[0].subtitles, dialog.subtitles)
        dialog.close()

    def test_new_subtitle_uses_persisted_global_size_default(self):
        from app.ui.subtitle_dialog import SubtitleDialog

        settings = QSettings()
        previous = settings.value("subtitles/font_size", 30)
        settings.setValue("subtitles/font_size", 44)
        dialog = SubtitleDialog()
        dialog.add_subtitle()
        self.assertEqual(dialog.table.cellWidget(0, 3).value(), 44)
        dialog.close()
        settings.setValue("subtitles/font_size", previous)

    def test_position_sliders_edit_selected_subtitle_and_save_both_coordinates(self):
        from app.ui.subtitle_dialog import SubtitleDialog

        first = Subtitle(1000, 2500, "First", 30, "bottom")
        second = Subtitle(1000, 2500, "Second", 30, "bottom")
        dialog = SubtitleDialog((first, second), clip=Clip(0, 4000, 1, (first, second)))
        self.assertEqual(dialog.table.columnCount(), 4)
        self.assertEqual([dialog.table.horizontalHeaderItem(column).text()
                          for column in range(dialog.table.columnCount())],
                         ["Start (HH:MM:SS.mmm)", "End (HH:MM:SS.mmm)",
                          "Subtitle text", "Size"])
        self.assertEqual(dialog.table.cellWidget(0, 3).value(), 30)
        self.assertEqual(dialog.table.cellWidget(1, 3).value(), 30)
        dialog.table.setCurrentCell(0, 2)
        dialog.subtitle_x_slider.setValue(27)
        dialog.subtitle_y_slider.setValue(63)
        self.assertEqual((dialog.subtitle_x_slider.value(), dialog.subtitle_y_slider.value()), (27, 63))
        self.assertEqual(
            dialog.position_preset_combo.currentIndex(),
            dialog._nearest_position_preset(0.27, 0.63),
        )
        dialog._accept_if_valid()
        self.assertEqual((dialog.subtitles[0].position_x, dialog.subtitles[0].position_y), (0.27, 0.63))
        self.assertEqual((dialog.subtitles[1].position_x, dialog.subtitles[1].position_y), (0.5, 0.88))
        dialog.close()

    def test_position_preset_updates_x_and_y_together_and_saves(self):
        from app.ui.subtitle_dialog import SubtitleDialog

        subtitle = Subtitle(1000, 2500, "Preset test")
        dialog = SubtitleDialog((subtitle,), clip=Clip(0, 4000, 1, (subtitle,)))
        dialog.table.setCurrentCell(0, 2)
        preset = dialog.position_preset_combo
        preset.setCurrentIndex(preset.findText("Top right"))
        self.assertEqual((dialog.subtitle_x_slider.value(), dialog.subtitle_y_slider.value()), (88, 12))
        self.assertEqual(dialog.table.columnCount(), 4)
        dialog._accept_if_valid()
        self.assertEqual((dialog.subtitles[0].position_x, dialog.subtitles[0].position_y), (0.88, 0.12))
        self.assertEqual(dialog.subtitles[0].position, "bottom")
        dialog.close()

    def test_positioning_default_is_saved_when_no_subtitle_row_is_selected(self):
        from app.ui.subtitle_dialog import SubtitleDialog

        subtitle = Subtitle(1000, 2500, "Default")
        dialog = SubtitleDialog((subtitle,), clip=Clip(0, 4000, 1, (subtitle,)))
        dialog.subtitle_x_slider.setValue(35)
        dialog.subtitle_y_slider.setValue(70)
        dialog._accept_if_valid()
        self.assertEqual((dialog.clip.subtitle_x, dialog.clip.subtitle_y), (0.35, 0.7))
        self.assertEqual((dialog.subtitles[0].position_x, dialog.subtitles[0].position_y), (0.35, 0.7))
        dialog.close()

    def test_subtitle_editor_keeps_independent_styles_for_overlapping_rows(self):
        from app.ui.subtitle_dialog import SubtitleDialog

        first = Subtitle(1000, 2500, "Spoken words", 24, "top")
        second = Subtitle(1000, 2500, "Twitch: streamer", 48, "bottom")
        clip = Clip(4000, 10000, 1, (first, second))
        dialog = SubtitleDialog(clip.subtitles, clip=clip)
        dialog._accept_if_valid()
        self.assertEqual([item.position for item in dialog.subtitles], ["top", "bottom"])
        self.assertEqual((dialog.subtitles[0].position_x, dialog.subtitles[0].position_y), (0.5, 0.12))
        self.assertEqual((dialog.subtitles[1].position_x, dialog.subtitles[1].position_y), (0.5, 0.88))
        dialog.table.setCurrentCell(0, 2)
        dialog.video_widget.set_subtitle_drag_mode(False, 0)
        dialog._subtitle_dragged(0, 0.25, 0.75)
        self.assertEqual((dialog.subtitle_x_slider.value(), dialog.subtitle_y_slider.value()), (25, 75))
        self.assertEqual(
            dialog.position_preset_combo.currentIndex(),
            dialog._nearest_position_preset(0.25, 0.75),
        )
        dialog._accept_if_valid()
        self.assertEqual((dialog.subtitles[0].position_x, dialog.subtitles[0].position_y), (0.25, 0.75))
        dialog._update_preview_subtitle(5500)
        self.assertEqual(dialog.video_widget.subtitle_overlays, [
            ("Spoken words", 24, "top"), ("Twitch: streamer", 48, "bottom")
        ])
        dialog.close()

    def test_timecode_requires_hh_mm_ss_mmm_and_valid_minute_second_ranges(self):
        from app.ui.subtitle_dialog import _parse_time

        self.assertEqual(_parse_time("00:59:59.999"), 3_599_999)
        self.assertEqual(_parse_time("123:00:00.000"), 442_800_000)
        for invalid in (
            "0:00:00.000", "00:60:00.000", "00:00:60.000", "00:00:00.00",
            "00:00:00,000", "00:00:00.0000", "00:0a:00.000", "00:00:00",
        ):
            with self.subTest(value=invalid), self.assertRaises(ValueError):
                _parse_time(invalid)

    def test_clicking_subtitle_preview_toggles_playback(self):
        from app.ui.subtitle_dialog import SubtitleDialog

        dialog = SubtitleDialog(source="/tmp/source.mp4")
        with (
            patch.object(dialog.player, "isPlaying", return_value=False),
            patch.object(dialog.player, "play") as play,
        ):
            dialog.video_widget.clicked.emit()
            play.assert_called_once_with()
        with (
            patch.object(dialog.player, "isPlaying", return_value=True),
            patch.object(dialog.player, "pause") as pause,
        ):
            dialog.video_widget.clicked.emit()
            pause.assert_called_once_with()
        dialog.close()

    def test_subtitle_editor_adds_edits_and_removes_rows(self):
        from app.ui.subtitle_dialog import SubtitleDialog

        original = Subtitle(1000, 2500, "Original")
        clip = Clip(4000, 10000, 1, (original,), 36, "top")
        dialog = SubtitleDialog((original,), source="/tmp/source.mp4", clip=clip)
        self.assertEqual(dialog.table.item(0, 2).text(), "Original")
        self.assertEqual(dialog.table.cellWidget(0, 3).value(), 36)
        self.assertEqual(dialog._subtitle_positions[0], "top")
        self.assertEqual(dialog._subtitle_custom_positions[0], (0.5, 0.12))
        self.assertGreaterEqual(dialog.general_video_widget.minimumWidth(), 0)
        self.assertGreaterEqual(dialog.video_widget.minimumWidth(), 640)
        dialog.player.stop()
        dialog.table.item(0, 2).setText("Corrected")
        dialog.add_subtitle()
        dialog.table.item(1, 2).setText("Added")
        dialog._accept_if_valid()
        self.assertEqual(dialog.subtitles, (
            Subtitle(1000, 2500, "Corrected", 36, "top", 0.5, 0.12),
            Subtitle(2500, 4500, "Added", 36, "top", 0.5, 0.12),
        ))
        dialog.close()

        dialog = SubtitleDialog(dialog.subtitles)
        dialog.table.selectRow(0)
        dialog.remove_selected()
        self.assertEqual(dialog.table.rowCount(), 1)
        dialog.close()


class ExportDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.settings = QSettings()
        self.previous_orientation = self.settings.value("subtitles/export_orientation")
        self.settings.remove("export")
        self.settings.remove("subtitles/export_orientation")
        self.settings.sync()

    def tearDown(self):
        self.settings.remove("export")
        self.settings.remove("subtitles/export_orientation")
        if self.previous_orientation is not None:
            self.settings.setValue("subtitles/export_orientation", self.previous_orientation)
        self.settings.sync()

    def test_default_folder_format_quality_and_names(self):
        with tempfile.TemporaryDirectory() as directory:
            dialog = ExportDialog(str(Path(directory, "source.mp4")),
                                  [Clip(0, 1000, 1), Clip(1000, 2000, 2)])
            self.assertEqual(dialog.folder_edit.text(), str(Path(directory, "clips")))
            self.assertEqual(dialog.format_combo.currentData(), "mp4_h264")
            self.assertEqual(dialog.quality_combo.currentData(), "1080p")
            self.assertFalse(hasattr(dialog, "orientation_combo"))
            self.assertTrue(hasattr(dialog, "edit_clip_button"))
            self.assertEqual([edit.text() for edit in dialog.name_edits],
                             ["clip_001.mp4", "clip_002.mp4"])
            dialog.format_combo.setCurrentIndex(2)
            self.assertEqual([edit.text() for edit in dialog.name_edits],
                             ["clip_001.webm", "clip_002.webm"])
            dialog.quality_combo.setCurrentIndex(1)
            self.assertEqual(dialog.quality_combo.currentData(), "720p")
            self.assertEqual(dialog.orientation, "portrait")
            dialog.close()

    def test_export_dialog_labels_are_translated_into_french(self):
        translator = QTranslator(self.app)
        translations = Path(__file__).parents[1] / "app" / "translations" / "app_fr.qm"
        self.assertTrue(translator.load(str(translations)))
        self.app.installTranslator(translator)
        try:
            dialog = ExportDialog("/tmp/source.mp4", [Clip(0, 1000, 1)])
            self.assertEqual(dialog.windowTitle(), "Exporter les clips")
            self.assertEqual(dialog.folder_label.text(), "Dossier de destination")
            self.assertEqual(dialog.edit_clip_button.text(), "Modifier les sous-titres")
            self.assertFalse(hasattr(dialog, "orientation_combo"))
            self.assertFalse(hasattr(dialog, "band_height_slider"))
            self.assertEqual(dialog.export_button.text(), "Exporter")
            dialog.close()
        finally:
            self.app.removeTranslator(translator)

    def test_preview_waits_for_loaded_seekable_media_before_seeking_to_clip(self):
        from PySide6.QtMultimedia import QMediaPlayer

        clip = Clip(4_000, 7_000, 1)
        dialog = ExportDialog("/tmp/source.mp4", [clip])
        dialog._preview_media_loaded = False
        with (patch.object(dialog.preview_player, "isSeekable", return_value=True),
              patch.object(dialog.preview_player, "setPosition") as set_position,
              patch.object(dialog.preview_player, "pause") as pause,
              patch.object(dialog.preview_player, "play") as play):
            dialog._seek_preview_to_clip(True)
            set_position.assert_not_called()
            dialog._preview_media_status_changed(QMediaPlayer.MediaStatus.LoadedMedia)
            set_position.assert_called_once_with(clip.start_ms)
            pause.assert_called_once_with()
            play.assert_called_once_with()
        self.assertFalse(dialog._preview_seek_pending)
        dialog.close()

    def test_preview_ignores_stale_frames_and_pauses_on_selected_clip_frame(self):
        from unittest.mock import Mock

        clip = Clip(4_000, 7_000, 1)
        dialog = ExportDialog("/tmp/source.mp4", [clip])
        dialog._preview_pause_on_frame = True
        frame = Mock()
        frame.isValid.return_value = True
        with (patch.object(dialog.preview_player, "position", return_value=0),
              patch.object(dialog.preview_player, "pause") as pause,
              patch.object(dialog.preview_widget, "set_frame") as set_frame):
            dialog._preview_frame_changed(frame)
            set_frame.assert_not_called()
            pause.assert_not_called()
            self.assertTrue(dialog._preview_pause_on_frame)

        with (patch.object(dialog.preview_player, "position", return_value=clip.start_ms),
              patch.object(dialog.preview_player, "pause") as pause,
              patch.object(dialog.preview_widget, "set_frame") as set_frame):
            dialog._preview_frame_changed(frame)
            set_frame.assert_called_once_with(frame)
            pause.assert_called_once_with()
        self.assertFalse(dialog._preview_pause_on_frame)
        dialog.close()

    def test_preview_timeline_seeks_within_selected_clip(self):
        clip = Clip(1_000, 3_000, 1)
        dialog = ExportDialog("/tmp/source.mp4", [clip])
        dialog._preview_media_loaded = True
        dialog.preview_timeline.set_duration(clip.duration_ms)
        with (patch.object(dialog.preview_player, "isSeekable", return_value=True),
              patch.object(dialog.preview_player, "pause") as pause,
              patch.object(dialog.preview_player, "setPosition") as set_position):
            dialog._seek_preview(500)
            set_position.assert_called_once_with(1_500)
            pause.assert_called_once_with()
            set_position.reset_mock()
            dialog._seek_preview(clip.duration_ms + 500)
            set_position.assert_called_once_with(clip.end_ms - 1)
            set_position.reset_mock()
            pause.reset_mock()
            dialog._preview_position_changed(clip.end_ms)
            set_position.assert_called_once_with(clip.end_ms - 1)
            pause.assert_called_once_with()
        self.assertEqual(dialog.preview_timeline.duration, clip.duration_ms)
        dialog.close()

    def test_export_dialog_edit_button_uses_editor_result_and_refreshes_preview(self):
        from unittest.mock import Mock

        original = Clip(0, 1000, 1)
        updated = Clip(0, 1000, 1, subtitle_font_size=42,
                       portrait_composition=VideoComposition("solid", 1.5, 0.2, 0.8, 0.1))
        callback = Mock(return_value=(updated, "landscape"))
        dialog = ExportDialog("/tmp/source.mp4", [original], edit_clip_callback=callback)
        changes = []
        dialog.clipChanged.connect(lambda old, new: changes.append((old, new)))

        dialog.edit_clip_button.click()

        callback.assert_called_once_with(original)
        self.assertEqual(dialog.clips, (updated,))
        self.assertEqual(dialog.orientation, "landscape")
        self.assertEqual(dialog.preview_widget.composition, updated.landscape_composition)
        self.assertEqual(dialog.preview_widget.composition_orientation, "landscape")
        self.assertEqual(changes, [(original, updated)])
        dialog.close()

    def test_export_preferences_are_restored_by_a_new_dialog(self):
        first = ExportDialog("/tmp/source.mp4", [Clip(0, 1000, 1)])
        first.folder_edit.setText("/tmp/declic-preferred-exports")
        first.format_combo.setCurrentIndex(first.format_combo.findData("webm_vp9"))
        first.quality_combo.setCurrentIndex(first.quality_combo.findData("720p"))
        first.close()

        restored = ExportDialog("/tmp/other-source.mp4", [Clip(0, 1000, 1)])
        self.assertEqual(restored.folder_edit.text(), "/tmp/declic-preferred-exports")
        self.assertEqual(restored.format_combo.currentData(), "webm_vp9")
        self.assertEqual(restored.quality_combo.currentData(), "720p")
        self.assertFalse(hasattr(restored, "orientation_combo"))
        restored.close()

    def test_existing_destination_gets_next_automatic_clip_number(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory, "clips")
            folder.mkdir()
            (folder / "clip_001.mp4").touch()
            (folder / "clip_002.mp4").touch()
            dialog = ExportDialog(str(Path(directory, "source.mp4")), [Clip(0, 1000, 1)])
            dialog.folder_edit.setText(str(folder))
            self.assertEqual(dialog.name_edits[0].text(), "clip_003.mp4")
            dialog.close()


if __name__ == "__main__":
    unittest.main()
