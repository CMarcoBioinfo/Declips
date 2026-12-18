"""Tests du service d'export FFmpeg et de son dialogue Qt."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, QSettings, QTranslator, Qt
from PySide6.QtGui import QColor, QImage, QMouseEvent, QPainter, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QHeaderView, QMessageBox, QPlainTextEdit, QWidget

from app.models.clip import Clip
from app.models.project import Project
from app.models.subtitle import Subtitle
from app.models.video_composition import VideoComposition
from app.models.video_view import VideoView
from app.models.video_overlay import VideoOverlay
from app.services.video_export import (_build_export_command, _write_clip_ass, _write_clip_subtitles,
                                       export_clip, unique_output_name, validate_output_names)
from app.ui.clip_preview import ClipPreview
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
                self.assertIn("flags=bicubic", filter_graph)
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

    def test_multi_view_export_graph_uses_each_source_crop_and_output_rectangle(self):
        views = (VideoView(0.1, 0.2, 0.5, 0.4, 0.0, 0.0, 0.5, 1.0),
                 VideoView(0.0, 0.0, 1.0, 1.0, 0.5, 0.0, 0.5, 1.0))
        command = _build_export_command("ffmpeg", "source.mp4", Clip(0, 1000, 1, video_views=views), "out")
        graph = command[command.index("-filter_complex") + 1]
        self.assertIn("split=2[source_0][source_1]", graph)
        self.assertIn("[source_0]crop=iw*0.500000:ih*0.400000:iw*0.100000:ih*0.200000", graph)
        self.assertIn("scale=540:1920:force_original_aspect_ratio=decrease:flags=bicubic", graph)
        self.assertIn("pad=540:1920:(ow-iw)/2:(oh-ih)/2:color=black", graph)
        self.assertIn("force_original_aspect_ratio=decrease", graph)
        self.assertIn("pad=540:1920:(ow-iw)/2:(oh-ih)/2:color=black", graph)
        self.assertIn("overlay=x=W*0.500000:y=H*0.000000", graph)
        self.assertIn("color=c=black:s=1080x1920", graph)

    def test_general_preview_filters_active_items_and_preserves_mixed_layer_order(self):
        preview = ClipPreview.__new__(ClipPreview)
        preview.active_clip = Clip(
            1000, 3000, 1,
            subtitles=(Subtitle(0, 500, "Expired"), Subtitle(500, 1500, "Front")),
            overlays=(VideoOverlay("expired.png", start_ms=0, end_ms=500),
                      VideoOverlay("active.png", start_ms=500, end_ms=1500)),
            layer_order=(("overlay", 0), ("subtitle", 0), ("subtitle", 1), ("overlay", 1)),
        )
        preview.waiting_for_seek = False
        preview._preview_active_overlays = None
        preview.video_widget = Mock()

        preview._position_changed(1750)

        preview.video_widget.set_layer_order.assert_called_once_with(
            (("subtitle", 0), ("overlay", 0))
        )
        preview.video_widget.set_subtitle_overlays.assert_called_once_with(
            (preview.active_clip.subtitles[1],)
        )
        preview.video_widget.set_overlay_images.assert_called_once_with(
            (preview.active_clip.overlays[1],)
        )
        preview.video_widget.set_overlay_preview_time.assert_called_once_with(750)

    def test_mixed_layer_export_graph_follows_both_row_orders(self):
        front_to_back = (("subtitle", 0), ("overlay", 0),
                         ("subtitle", 1), ("overlay", 1))
        for order, expected in (
            (front_to_back, ("[layer_base][overlay_3]", "[layer_0]null[layer_1]",
                             "[layer_1][overlay_1]", "[layer_2]null[layer_3]")),
            (tuple(reversed(front_to_back)), ("[layer_base]null[layer_0]",
                                              "[layer_0][overlay_2]", "[layer_1]null[layer_2]",
                                              "[layer_2][overlay_0]")),
        ):
            with self.subTest(order=order):
                clip = Clip(
                    0, 1000, 1,
                    subtitles=(Subtitle(0, 1000, "First text"), Subtitle(0, 1000, "Second text")),
                    overlays=(VideoOverlay("first.png"), VideoOverlay("second.png")),
                    layer_order=order,
                )
                command = _build_export_command(
                    "ffmpeg", "source.mp4", clip, "out", layered=True
                )
                graph = command[command.index("-filter_complex") + 1]

                # Subtitle placeholders are replaced with a subtitles filter at
                # this same depth by export_clip.
                for fragment in expected:
                    self.assertIn(fragment, graph)
                self.assertTrue(graph.endswith("[layer_3]null[vout]"))

    def test_dual_region_and_overlay_add_export_filter_inputs(self):
        from app.models.video_overlay import VideoOverlay

        clip = Clip(0, 1000, 1, overlays=(VideoOverlay("badge.gif", 0.75, 0.2, 0.2, 200, 800),),
                    dual_region=True, camera_region=(0, 0, 1, 0.4),
                    gameplay_region=(0, 0.4, 1, 0.6))
        command = _build_export_command("ffmpeg", "source.mp4", clip, "out")
        graph = command[command.index("-filter_complex") + 1]
        self.assertIn("split=2[camera_src][game_src]", graph)
        self.assertIn("scale=1080:960:force_original_aspect_ratio=increase:flags=bicubic,crop=1080:960[camera]", graph)
        self.assertIn("scale=1080:960:force_original_aspect_ratio=increase:flags=bicubic,crop=1080:960[game]", graph)
        self.assertIn("vstack=inputs=2,setsar=1[video_base]", graph)
        self.assertIn("force_original_aspect_ratio=increase:flags=bicubic,crop=1080:960", graph)
        self.assertNotIn("pad=1080:960", graph)
        self.assertIn("[1:v]setpts=PTS-STARTPTS", graph)
        self.assertIn("overlay=x=W*0.750000-w/2", graph)
        self.assertIn("scale=w=1080*0.200000:h=-1:flags=lanczos", graph)
        self.assertIn("enable='between(t,0.200,0.800)'", graph)
        self.assertEqual(command.count("-stream_loop"), 1)

    def test_ass_export_uses_subtitle_color(self):
        with tempfile.TemporaryDirectory() as directory:
            filename = Path(directory) / "colored.ass"
            subtitle = Subtitle(0, 1000, "Colored", color="#12ABEF")
            _write_clip_ass(Clip(0, 1000, 1), (subtitle,), filename)
            text = filename.read_text()
            self.assertIn("Style: Subtitle0,DejaVu Sans,30,&H00EFAB12", text)

    def test_ass_export_wraps_long_subtitles_and_shrinks_to_preview_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "long.ass"
            subtitle = Subtitle(0, 1000, "A very long subtitle " * 30, 48, "bottom")
            _write_clip_ass(Clip(0, 1000, 1), (subtitle,), output)
            content = output.read_text(encoding="utf-8")
            style = next(line for line in content.splitlines() if line.startswith("Style: Subtitle0"))
            dialogue = next(line for line in content.splitlines() if line.startswith("Dialogue:"))
            self.assertLess(int(style.split(",")[2]), 48)
            self.assertIn("\\N", dialogue)
            self.assertIn("A very long subtitle", dialogue)

    def test_ass_export_uses_selected_font_and_multiline_text(self):
        with tempfile.TemporaryDirectory() as directory:
            filename = Path(directory) / "captions.ass"
            clip = Clip(0, 3000, 1, subtitle_font_family="Arial")
            _write_clip_ass(clip, (Subtitle(0, 1000, "First\nSecond", 20),), filename)
            text = filename.read_text()
            self.assertIn("Style: Subtitle0,Arial,20", text)
            self.assertIn("First\\NSecond", text)

    def test_multi_view_model_rejects_out_of_bounds_and_more_than_five_views(self):
        with self.assertRaises(ValueError):
            VideoView(0.8, 0, 0.4, 1)
        with self.assertRaises(ValueError):
            Clip(0, 1000, 1, video_views=(VideoView(),) * 6)

    def test_video_composition_rejects_invalid_values(self):
        for values in (("unknown", 1, 0.5, 0.5), ("blur", 0.9, 0.5, 0.5),
                       ("crop", 1, -0.1, 0.5), ("solid", 1, 0.5, 1.1)):
            with self.subTest(values=values), self.assertRaises(ValueError):
                VideoComposition(*values)

    def test_preview_renders_the_selected_subtitle_color(self):
        from app.ui.video_player import VideoDisplayWidget

        app = QApplication.instance() or QApplication([])
        widget = VideoDisplayWidget(minimum_size=(0, 0))
        widget.resize(640, 360)
        subtitle = Subtitle(0, 1000, "Colored", 48, color="#FF0000")
        widget.set_subtitle_overlays((subtitle,))
        output = QImage(widget.size(), QImage.Format.Format_RGB32)
        output.fill(0x00FFFFFF)
        painter = QPainter(output)
        widget._paint_layers(painter)
        painter.end()

        red_pixels = sum(
            1 for y in range(output.height()) for x in range(output.width())
            if output.pixelColor(x, y).red() > 180
            and output.pixelColor(x, y).green() < 100
            and output.pixelColor(x, y).blue() < 100
        )
        self.assertGreater(red_pixels, 0)
        widget.close()

    def test_preview_zoom_slider_responds_to_mouse_wheel(self):
        from app.ui.controls import WheelSlider

        app = QApplication.instance() or QApplication([])
        slider = WheelSlider(Qt.Orientation.Horizontal)
        slider.setRange(100, 300)
        slider.setSingleStep(10)
        slider.setValue(150)
        event = QWheelEvent(
            QPointF(5, 5), QPointF(5, 5), QPoint(0, 0), QPoint(0, 120),
            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase, False,
        )

        slider.wheelEvent(event)

        self.assertEqual(slider.value(), 160)
        self.assertTrue(event.isAccepted())
        slider.close()

    def test_preview_wheel_zoom_and_click_to_toggle_playback(self):
        from app.ui.video_player import VideoDisplayWidget

        app = QApplication.instance() or QApplication([])
        widget = VideoDisplayWidget(minimum_size=(0, 0))
        widget.resize(400, 300)
        zoom_changes = []
        clicked = []
        widget.previewZoomChanged.connect(zoom_changes.append)
        widget.clicked.connect(lambda: clicked.append(True))
        wheel = QWheelEvent(
            QPointF(200, 150), QPointF(200, 150), QPoint(0, 0), QPoint(0, 120),
            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase, False,
        )

        widget.wheelEvent(wheel)
        press_position = QPointF(200, 150)
        press = QMouseEvent(
            QEvent.Type.MouseButtonPress, press_position, press_position, press_position,
            Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        release = QMouseEvent(
            QEvent.Type.MouseButtonRelease, press_position, press_position, press_position,
            Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
        )
        widget.mousePressEvent(press)
        widget.mouseReleaseEvent(release)

        self.assertEqual(widget.preview_zoom, 1.1)
        self.assertEqual(zoom_changes, [110])
        self.assertEqual(clicked, [True])
        self.assertEqual(widget.preview_pan, QPointF())
        widget.close()

    def test_preview_zoom_maps_pointer_back_to_video_coordinates(self):
        from app.ui.video_player import VideoDisplayWidget

        app = QApplication.instance() or QApplication([])
        widget = VideoDisplayWidget(minimum_size=(0, 0))
        widget.resize(400, 300)
        widget.set_preview_zoom(2)

        self.assertEqual(widget._preview_position(QPointF(250, 200)), QPointF(225, 175))
        self.assertEqual(widget._preview_position(QPointF(200, 150)), QPointF(200, 150))
        widget.close()

    def test_preview_zoom_pan_moves_view_and_preserves_video_coordinates(self):
        from app.ui.video_player import VideoDisplayWidget

        app = QApplication.instance() or QApplication([])
        widget = VideoDisplayWidget(minimum_size=(0, 0))
        widget.resize(400, 300)
        widget.set_preview_zoom(2)
        start = QPointF(200, 150)
        widget._start_preview_pan(start)
        move_position = QPointF(230, 170)
        move = QMouseEvent(
            QEvent.Type.MouseMove, move_position, move_position, move_position,
            Qt.MouseButton.NoButton, Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
        )
        widget.mouseMoveEvent(move)

        self.assertEqual(widget.preview_pan, QPointF(30, 20))
        self.assertEqual(widget._preview_position(QPointF(230, 170)), start)
        self.assertEqual(widget._clamp_preview_pan(QPointF(1000, 1000)), QPointF(200, 150))
        widget.close()

    def test_composed_preview_zoom_draws_from_original_frame_without_intermediate_scale(self):
        from app.ui.video_player import VideoDisplayWidget

        app = QApplication.instance() or QApplication([])
        widget = VideoDisplayWidget(minimum_size=(0, 0))
        widget.resize(320, 240)
        widget.frame_image = QImage(640, 360, QImage.Format.Format_RGB32)
        widget.set_composition(VideoComposition("crop", 2.0, 0.5, 0.5), "portrait")
        painter = Mock()

        widget._paint_composed_frame(painter, widget._composition_canvas_rect())

        draw_args = painter.drawImage.call_args.args
        self.assertIs(draw_args[1], widget.frame_image)
        canvas = widget._composition_canvas_rect()
        self.assertEqual(draw_args[0].width(), canvas.width())
        self.assertEqual(draw_args[0].height(), canvas.height())
        self.assertAlmostEqual(draw_args[2].width(), 360 * (9 / 16) / 2)
        widget.close()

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

    def test_ass_export_uses_a_different_font_per_subtitle(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "fonts.ass"
            subtitles = (Subtitle(0, 1000, "One", 30, font_family="Arial"),
                         Subtitle(1000, 2000, "Two", 30, font_family="DejaVu Serif"))
            _write_clip_ass(Clip(0, 2500, 1, subtitles), subtitles, output)
            content = output.read_text()
            self.assertIn("Style: Subtitle0,Arial,30", content)
            self.assertIn("Style: Subtitle1,DejaVu Serif,30", content)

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
            self.assertIn("Dialogue: 1,0:00:00.00,0:00:01.50,Subtitle0", content)
            self.assertIn("Dialogue: 0,0:00:00.50,0:00:02.00,Subtitle1", content)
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
    def test_export_copies_to_destination_without_hard_links(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory, "source.mp4")
            output = Path(directory, "output.mp4")
            subprocess.run([
                "ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                "testsrc=size=160x120:rate=12", "-t", "0.5", "-c:v", "libx264",
                "-pix_fmt", "yuv420p", str(source),
            ], check=True, capture_output=True)

            with patch("app.services.video_export.os.link", side_effect=AssertionError("os.link must not be used")):
                clip = Clip(0, 400, 1, (Subtitle(0, 300, "Cross-partition subtitle"),))
                result = export_clip(source, clip, output, quality="480p")

            self.assertEqual(result, output)
            self.assertGreater(output.stat().st_size, 0)
            subprocess.run(["ffprobe", "-v", "error", "-show_streams", str(output)],
                           check=True, capture_output=True)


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

            output.write_bytes(b"previous export")
            result = export_clip(source, Clip(300, 1200, 1), output, overwrite=True)
            self.assertEqual(result, output)
            self.assertGreater(output.stat().st_size, len(b"previous export"))
            subprocess.run(["ffprobe", "-v", "error", "-show_streams", str(output)],
                           check=True, capture_output=True)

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


class VideoViewInteractionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    @staticmethod
    def _mouse_event(widget, event_type, position, button, buttons):
        point = QPointF(position)
        event = QMouseEvent(event_type, point, point, point, button, buttons,
                            Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(widget, event)

    def _drag(self, widget, start, end):
        self._mouse_event(widget, QEvent.Type.MouseButtonPress, start,
                          Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton)
        self._mouse_event(widget, QEvent.Type.MouseMove, end,
                          Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton)
        self._mouse_event(widget, QEvent.Type.MouseButtonRelease, end,
                          Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton)

    def test_overlay_preview_rect_is_centered_on_export_anchor(self):
        from app.ui.video_player import VideoDisplayWidget

        widget = VideoDisplayWidget(minimum_size=(0, 0))
        widget.resize(900, 900)
        overlay = VideoOverlay("badge.png", 0.75, 0.25, 0.2)
        rect = widget._overlay_rect(overlay, QImage(200, 100, QImage.Format.Format_ARGB32))
        canvas = widget._composition_canvas_rect()

        self.assertAlmostEqual(rect.center().x(), canvas.left() + canvas.width() * overlay.x, delta=1)
        self.assertAlmostEqual(rect.center().y(), canvas.top() + canvas.height() * overlay.y, delta=1)
        widget.close()

    def test_selecting_and_dragging_view_updates_destination_geometry(self):
        from app.ui.video_player import VideoDisplayWidget

        widget = VideoDisplayWidget(minimum_size=(0, 0))
        widget.resize(900, 800)
        widget.set_video_views((VideoView(x=0.1, y=0.1, width=0.4, height=0.4),))
        widget.set_composition_interaction(True)
        widget.show()
        self.app.processEvents()
        changed = []
        widget.videoViewChanged.connect(lambda *values: changed.append(values))

        rect = widget._video_view_rect(widget.video_views[0])
        start = rect.center()
        self._drag(widget, start, start + QPointF(90, 160).toPoint())

        self.assertEqual(widget.selected_video_view, 0)
        self.assertEqual(changed[-1][0], 0)
        self.assertAlmostEqual(changed[-1][1], 0.3)
        self.assertAlmostEqual(changed[-1][2], 0.3)
        self.assertAlmostEqual(changed[-1][3], 0.4)
        self.assertAlmostEqual(changed[-1][4], 0.4)

    def test_right_mouse_drag_pans_zoomed_preview(self):
        from app.ui.video_player import VideoDisplayWidget

        widget = VideoDisplayWidget(minimum_size=(0, 0))
        widget.resize(400, 300)
        widget.set_preview_zoom(2)
        start = QPointF(200, 150)
        self._mouse_event(widget, QEvent.Type.MouseButtonPress, start,
                          Qt.MouseButton.RightButton, Qt.MouseButton.RightButton)
        self._mouse_event(widget, QEvent.Type.MouseMove, QPointF(230, 170),
                          Qt.MouseButton.NoButton, Qt.MouseButton.RightButton)
        self._mouse_event(widget, QEvent.Type.MouseButtonRelease, QPointF(230, 170),
                          Qt.MouseButton.RightButton, Qt.MouseButton.NoButton)

        self.assertEqual(widget.preview_pan, QPointF(30, 20))
        self.assertEqual(widget._preview_position(QPointF(230, 170)), start)
        widget.close()

    def test_left_drag_moves_selected_overlay_instead_of_panning_zoom(self):
        from app.ui.video_player import VideoDisplayWidget

        widget = VideoDisplayWidget(minimum_size=(0, 0))
        widget.resize(320, 320)
        widget.set_preview_zoom(2)
        overlay = VideoOverlay("badge.png", 0.5, 0.5, 0.2)
        image = QImage(200, 100, QImage.Format.Format_ARGB32)
        rect = widget._overlay_rect(overlay, image)
        widget._overlay_draw_items = [(overlay, image, False)]
        widget.overlay_drag_enabled = True
        widget._overlay_drag_target_index = 0
        widget._overlay_hit_rects = {0: rect}
        widget.show()
        self.app.processEvents()
        changed = []
        widget.overlayPositionChanged.connect(lambda *values: changed.append(values))

        center = QPointF(widget.width() / 2, widget.height() / 2)
        screen_start = center + (QPointF(rect.center()) - center) * widget.preview_zoom
        self._drag(widget, screen_start, screen_start + QPointF(20, 0))

        self.assertAlmostEqual(changed[-1][1], 0.55)
        self.assertEqual(widget.preview_pan, QPointF())
        widget.close()

    def test_overlay_resize_handle_changes_width_at_any_preview_zoom(self):
        from app.ui.video_player import VideoDisplayWidget

        widget = VideoDisplayWidget(minimum_size=(0, 0))
        widget.resize(320, 320)
        widget.set_preview_zoom(2)
        overlay = VideoOverlay("badge.png", 0.5, 0.5, 0.2)
        image = QImage(200, 100, QImage.Format.Format_ARGB32)
        rect = widget._overlay_rect(overlay, image)
        widget._overlay_draw_items = [(overlay, image, False)]
        widget.overlay_drag_enabled = True
        widget._overlay_drag_target_index = 0
        widget._overlay_hit_rects = {0: rect}
        widget._overlay_resize_handle_rect = QRectF(
            rect.right() - 10, rect.bottom() - 10, 20, 20
        )
        widget.show()
        self.app.processEvents()
        changed = []
        widget.overlayWidthChanged.connect(lambda *values: changed.append(values))

        center = QPointF(widget.width() / 2, widget.height() / 2)
        handle_center = widget._overlay_resize_handle_rect.center()
        screen_start = center + (handle_center - center) * widget.preview_zoom
        self._drag(widget, screen_start, screen_start + QPointF(40, 0))

        self.assertAlmostEqual(changed[-1][1], 0.2 + 20 / 180)
        self.assertEqual(widget.preview_pan, QPointF())
        widget.close()

    def test_view_preview_fits_crop_inside_destination_without_distortion(self):
        from app.ui.video_player import VideoDisplayWidget

        fitted = VideoDisplayWidget._fit_image_rect(QRect(10, 20, 200, 100), 100, 100)
        self.assertEqual(fitted, QRect(60, 20, 100, 100))
        self.assertEqual(fitted.width() / fitted.height(), 1)
        source = VideoDisplayWidget._cover_source_rect(QRect(0, 0, 200, 100), QRect(0, 0, 100, 100))
        self.assertEqual(source, QRect(50, 0, 100, 100))

    def test_stacked_video_views_preserve_source_ratio_in_their_output_rectangles(self):
        from app.ui.video_player import VideoDisplayWidget

        widget = VideoDisplayWidget(minimum_size=(0, 0))
        widget.resize(90, 160)
        image = QImage(200, 100, QImage.Format.Format_RGB32)
        image.fill(Qt.GlobalColor.red)
        for y in range(50, 100):
            for x in range(200):
                image.setPixelColor(x, y, Qt.GlobalColor.blue)
        widget.frame_image = image
        widget.set_video_views((
            VideoView(0, 0, 1, 0.5, 0, 0, 1, 0.5),
            VideoView(0, 0.5, 1, 0.5, 0, 0.5, 1, 0.5),
        ))
        widget.show()
        self.app.processEvents()
        rendered = QImage(widget.size(), QImage.Format.Format_RGB32)
        rendered.fill(Qt.GlobalColor.black)
        painter = QPainter(rendered)
        widget.render(painter, QPointF(0, 0).toPoint())
        painter.end()

        self.assertEqual(rendered.pixelColor(45, 10), Qt.GlobalColor.black)
        self.assertEqual(rendered.pixelColor(45, 40), Qt.GlobalColor.red)
        self.assertEqual(rendered.pixelColor(45, 90), Qt.GlobalColor.black)
        self.assertEqual(rendered.pixelColor(45, 120), Qt.GlobalColor.blue)
        widget.close()

    def test_dragging_source_selection_emits_normalized_source_rectangle(self):
        from PySide6.QtGui import QImage
        from app.ui.video_player import VideoDisplayWidget

        widget = VideoDisplayWidget(minimum_size=(0, 0))
        widget.resize(800, 600)
        image = QImage(1600, 900, QImage.Format.Format_RGB32)
        image.fill(Qt.GlobalColor.white)
        widget.frame_image = image
        widget.set_video_views((VideoView(),))
        widget.set_source_region_selection(True, 0, (VideoView(),))
        widget.show()
        self.app.processEvents()
        changed = []
        widget.videoSourceRegionChanged.connect(lambda *values: changed.append(values))

        source = widget._source_image_rect()
        start = QPointF(source.left() + source.width() * 0.2,
                        source.top() + source.height() * 0.25).toPoint()
        end = QPointF(source.left() + source.width() * 0.7,
                      source.top() + source.height() * 0.75).toPoint()
        self._drag(widget, start, end)

        self.assertEqual(changed[-1][0], 0)
        self.assertAlmostEqual(changed[-1][1], 0.2, delta=0.01)
        self.assertAlmostEqual(changed[-1][2], 0.25, delta=0.01)
        self.assertAlmostEqual(changed[-1][3], 0.5, delta=0.01)
        self.assertAlmostEqual(changed[-1][4], 0.5, delta=0.01)
        widget.close()

    def test_resize_handle_clamps_geometry_to_canvas_and_minimum_size(self):
        from app.ui.video_player import VideoDisplayWidget

        widget = VideoDisplayWidget(minimum_size=(0, 0))
        widget.resize(900, 800)
        widget.set_video_views((VideoView(x=0.2, y=0.3, width=0.4, height=0.3),))
        widget.set_composition_interaction(True)
        widget.show()
        self.app.processEvents()
        changed = []

        def update_view(*values):
            changed.append(values)
            current = widget.video_views[values[0]]
            widget.set_video_views((VideoView(
                current.source_x, current.source_y, current.source_width, current.source_height,
                *values[1:],
            ),))

        widget.videoViewChanged.connect(update_view)
        handle = widget._video_view_handle_rect(widget.video_views[0])
        self._drag(widget, handle.center(), handle.center() + QPointF(10_000, 10_000).toPoint())
        self.assertAlmostEqual(changed[-1][1], 0.2)
        self.assertAlmostEqual(changed[-1][2], 0.3)
        self.assertAlmostEqual(changed[-1][3], 0.8)
        self.assertAlmostEqual(changed[-1][4], 0.7)

        self.app.processEvents()
        handle = widget._video_view_handle_rect(widget.video_views[0])
        self._drag(widget, handle.center(), handle.center() - QPointF(10_000, 10_000).toPoint())
        self.assertAlmostEqual(changed[-1][3], 0.05)
        self.assertAlmostEqual(changed[-1][4], 0.05)
        self.assertLessEqual(changed[-1][1] + changed[-1][3], 1)
        self.assertLessEqual(changed[-1][2] + changed[-1][4], 1)
        widget.close()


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
        self.previous_editor_geometry = self.settings.value("subtitle_editor/geometry")
        self.settings.remove("subtitle_editor/geometry")
        self.settings.remove("subtitles")
        self.settings.sync()

    def tearDown(self):
        self.settings.remove("subtitle_editor/geometry")
        if self.previous_editor_geometry is not None:
            self.settings.setValue("subtitle_editor/geometry", self.previous_editor_geometry)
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
            self.assertEqual(dialog.tabs.count(), 2)
            self.assertEqual(dialog.tabs.tabText(1), "Général")
            self.assertIn("Vues vidéo", dialog.composition_enabled_check.title())
            self.assertEqual(dialog.view_layout_combo.itemText(0), "Empiler verticalement")
            self.assertEqual(dialog.view_layout_combo.itemText(1), "Placer côte à côte")
            self.assertEqual(dialog.view_layout_combo.itemText(2), "Zone principale avec incrustation")
            self.assertEqual(dialog.view_layout_combo.count(), 3)
            self.assertEqual(dialog.add_view_button.text(), "+ Ajouter une zone")
            self.assertEqual(dialog.composition_preset_combo.itemText(0), "Choisir une configuration…")
            self.assertEqual(dialog.save_composition_preset_button.text(), "Enregistrer la configuration")
            self.assertEqual(dialog.save_position_preset_button.text(), "Enregistrer la position du texte")
            self.assertEqual(dialog.table.horizontalHeaderItem(3).text(), "Taille")
            self.assertEqual(dialog.subtitle_options_tabs.tabText(0), "Texte et style")
            self.assertEqual(dialog.subtitle_timeline.jump_label.text(), "Saut :")
            self.assertEqual(dialog.title_close_button.toolTip(), "Fermer")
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

    def test_subtitle_size_spinbox_arrows_remain_visible_in_the_table(self):
        from app.ui.subtitle_dialog import SubtitleDialog

        subtitle = Subtitle(0, 1000, "Readable size")
        dialog = SubtitleDialog((subtitle,), clip=Clip(0, 2000, 1, (subtitle,)))
        spin = dialog.table.cellWidget(0, 3)
        self.assertEqual(dialog.table.columnWidth(3), 72)
        self.assertIsNotNone(spin)
        dialog.close()

    def test_multiline_subtitle_editor_newline_escape_and_size_enter(self):
        from app.ui.subtitle_dialog import SubtitleDialog

        subtitle = Subtitle(0, 1000, "Original")
        dialog = SubtitleDialog((subtitle,), clip=Clip(0, 2000, 1, (subtitle,)))
        dialog.show()
        self.app.processEvents()
        dialog.table.setCurrentCell(0, 2)
        dialog.table.editItem(dialog.table.item(0, 2))
        self.app.processEvents()
        editor = dialog.table.findChild(QPlainTextEdit)
        self.assertIsNotNone(editor)
        QTest.keyClick(editor, Qt.Key.Key_End)
        QTest.keyClicks(editor, " edited")
        QTest.keyClick(editor, Qt.Key.Key_Return)
        QTest.keyClicks(editor, "second line")
        self.assertEqual(editor.toPlainText(), "Original edited\nsecond line")
        QTest.keyClick(editor, Qt.Key.Key_Escape)
        self.app.processEvents()

        self.assertTrue(dialog.isVisible())
        self.assertEqual(dialog.result(), 0)
        self.assertEqual(dialog.table.item(0, 2).text(), "Original")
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

    def test_apply_font_to_all_updates_each_subtitle_row(self):
        from app.ui.subtitle_dialog import SubtitleDialog

        first, second = Subtitle(0, 1000, "One"), Subtitle(1000, 2000, "Two")
        dialog = SubtitleDialog((first, second), clip=Clip(0, 2500, 1, (first, second)))
        family = dialog.font_combo.currentText()
        dialog.table.cellWidget(0, 4).setCurrentIndex(0)
        dialog.apply_font_to_all()
        self.assertEqual([dialog.table.cellWidget(row, 4).currentText() for row in range(2)],
                         [family, family])
        dialog._accept_if_valid()
        self.assertEqual([item.font_family for item in dialog.subtitles], [family, family])
        dialog.close()

    def test_image_overlay_shares_subtitle_table_and_persists_its_time_range(self):
        from app.models.video_overlay import VideoOverlay
        from app.ui.subtitle_dialog import SubtitleDialog

        overlay = VideoOverlay("badge.png", 0.7, 0.2, 0.15, 500, 1500)
        clip = Clip(0, 3000, 1, (Subtitle(0, 1000, "Caption"),), overlays=(overlay,))
        dialog = SubtitleDialog(clip.subtitles, clip=clip)

        self.assertEqual(dialog.table.rowCount(), 2)
        self.assertEqual(dialog.table.item(1, 0).text(), "00:00:00.500")
        self.assertEqual(dialog.table.item(1, 1).text(), "00:00:01.500")
        self.assertEqual(dialog.table.item(1, 2).text(), "🖼 badge.png")
        self.assertEqual(dialog._overlay_rows[1], overlay)
        dialog.table.item(1, 0).setText("00:00:00.750")
        dialog.table.item(1, 1).setText("00:00:02.000")
        dialog._accept_if_valid()
        self.assertEqual(dialog.clip.overlays[0].start_ms, 750)
        self.assertEqual(dialog.clip.overlays[0].end_ms, 2000)
        self.assertEqual(len(dialog.subtitles), 1)
        self.assertEqual(dialog.subtitles[0].text, "Caption")
        dialog.close()

    def test_preview_drag_selects_and_moves_timed_overlay(self):
        from app.models.video_overlay import VideoOverlay
        from app.ui.video_player import VideoDisplayWidget

        widget = VideoDisplayWidget(minimum_size=(1, 1))
        widget.resize(320, 240)
        widget.composition_orientation = "landscape"
        active = VideoOverlay("active.png", 0.2, 0.25, 0.2, 100, 500)
        inactive = VideoOverlay("inactive.png", 0.6, 0.5, 0.2, 500, 900)
        widget._preview_relative_ms = 250
        widget._selected_overlay = inactive
        widget._overlay_draw_items = [
            (active, object(), False), (inactive, object(), False),
        ]
        self.assertEqual(
            [item[0] for item in widget._overlay_draw_items_for_current_time()],
            [active, inactive],
        )
        widget._selected_overlay = None
        self.assertEqual(
            [item[0] for item in widget._overlay_draw_items_for_current_time()],
            [active],
        )

        widget.overlay_drag_enabled = True
        widget._overlay_hit_rects = {0: QRect(64, 48, 64, 36)}
        selected = []
        moved = []
        widget.overlaySelected.connect(selected.append)
        widget.overlayPositionChanged.connect(lambda index, x, y: moved.append((index, x, y)))
        press = QMouseEvent(
            QEvent.Type.MouseButtonPress, QPointF(80, 60), QPointF(80, 60),
            Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
        )
        widget.mousePressEvent(press)
        move = QMouseEvent(
            QEvent.Type.MouseMove, QPointF(180, 140), QPointF(180, 140),
            Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
        )
        widget.mouseMoveEvent(move)
        self.assertEqual(selected, [0])
        self.assertEqual(len(moved), 1)
        self.assertEqual(moved[0][0], 0)
        self.assertAlmostEqual(moved[0][1], (180 - (80 - QRect(64, 48, 64, 36).center().x())) / 320)
        self.assertAlmostEqual(moved[0][2], (140 - (60 - QRect(64, 48, 64, 36).center().y()) - 30) / 180)
        widget._overlay_drag_index = None
        widget._overlay_drag_pointer_offset = None
        widget.close()

    def test_subtitle_editor_adjustment_sliders_ignore_wheel_events(self):
        from app.ui.subtitle_dialog import SubtitleDialog

        dialog = SubtitleDialog(clip=Clip(0, 2000, 1))
        slider = dialog.zoom_slider
        slider.setValue(175)
        event = QWheelEvent(
            QPointF(5, 5), QPointF(5, 5), QPoint(0, 0), QPoint(0, 120),
            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase, False,
        )

        slider.wheelEvent(event)

        self.assertEqual(slider.value(), 175)
        self.assertFalse(event.isAccepted())
        self.assertIsInstance(dialog.subtitle_x_slider, type(slider))
        self.assertIsInstance(dialog.overlay_width_slider, type(slider))
        self.assertIsInstance(dialog.view_controls[0], type(slider))
        dialog.close()

    def test_imported_fonts_are_persisted_and_passed_to_ffmpeg_libass(self):
        from app.utils.custom_fonts import import_font_file

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "font.ttf"
            source.write_bytes(b"font bytes")
            families = ("Example Imported Font",)
            with patch("app.utils.custom_fonts.custom_font_directory", return_value=Path(directory)), \
                    patch("app.utils.custom_fonts.QFontDatabase.addApplicationFont", return_value=1), \
                    patch("app.utils.custom_fonts.QFontDatabase.applicationFontFamilies", return_value=families):
                path, loaded_families = import_font_file(source)
            self.assertEqual(path, Path(directory) / source.name)
            self.assertEqual(loaded_families, families)

        from app.services.video_export import export_clip
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source.mp4"
            output = Path(directory) / "output.mp4"
            source.touch()
            fake_command = []

            def build_command(_ffmpeg, _source, _clip, temporary, *_args, **_kwargs):
                command = ["ffmpeg", "-filter_complex", "[0:v]null[vout]", str(temporary)]
                fake_command[:] = command
                return command

            with (
                patch("app.services.video_export.ffmpeg_path", return_value="ffmpeg"),
                patch("app.services.video_export._build_export_command", side_effect=build_command),
                patch("app.utils.custom_fonts.custom_font_directory", return_value=Path(directory)),
                patch("app.services.video_export._write_clip_ass"),
                patch("pathlib.Path.read_text", return_value="ASS contents") as read_text,
                patch("app.services.video_export.subprocess.Popen") as popen,
            ):
                process = Mock()
                process.stdout = Mock()
                process.stdout.__iter__ = lambda _self: iter(())
                process.wait.return_value = 0
                process.returncode = 0
                process.poll.return_value = 0

                def run_ffmpeg(command, **_kwargs):
                    Path(command[-1]).write_bytes(b"video")
                    return process

                popen.side_effect = run_ffmpeg
                read_text.return_value = "ASS contents"
                export_clip(
                    source, Clip(0, 1000, 1, (Subtitle(0, 1000, "Caption"),)), output,
                    quality="480p",
                )
            command = popen.call_args.args[0]
            graph = command[command.index("-filter_complex") + 1]
            self.assertIn(":fontsdir='", graph)

    def test_transcription_model_and_language_controls_are_remembered_and_used(self):
        from app.ui.subtitle_dialog import SubtitleDialog
        from app.services.subtitle_transcription import SubtitleTranscriptionWorker

        dialog = SubtitleDialog(clip=Clip(0, 2000, 1), source="video.mp4")
        self.assertEqual(dialog.generate_button.text(), "Generate subtitles")
        self.assertTrue(dialog.generate_button.isEnabled())
        dialog.transcription_model_combo.setCurrentIndex(
            dialog.transcription_model_combo.findData("base")
        )
        dialog.transcription_language_combo.setCurrentIndex(
            dialog.transcription_language_combo.findData("fr")
        )
        with patch.object(SubtitleTranscriptionWorker, "start"):
            dialog.generate_subtitles()

        self.assertEqual(dialog.transcription_worker.model_size, "base")
        self.assertEqual(dialog.transcription_worker.language, "fr")
        self.assertEqual(self.settings.value("subtitles/transcription_model"), "base")
        self.assertEqual(self.settings.value("subtitles/transcription_language"), "fr")
        dialog._transcription_finished()
        dialog.close()

    def test_editor_can_be_minimized_while_open_is_running(self):
        from PySide6.QtCore import QEventLoop, QTimer
        from app.ui.subtitle_dialog import SubtitleDialog

        parent = QWidget()
        parent.show()
        dialog = SubtitleDialog(parent=parent)
        observed = []
        event_loop = QEventLoop()

        def minimize_then_accept():
            dialog.showMinimized()
            QApplication.processEvents()
            observed.append(dialog.isMinimized())
            dialog.accept()

        def record_acceptance():
            observed.append("accepted")
            event_loop.quit()

        dialog.accepted.connect(record_acceptance)
        dialog.rejected.connect(lambda: observed.append("rejected"))
        dialog.open()
        self.assertTrue(dialog.isModal())
        self.assertIs(dialog.parentWidget(), parent)
        self.assertTrue(dialog.windowFlags() & Qt.WindowType.FramelessWindowHint)
        self.assertIsNone(dialog.findChild(QWidget, "subtitleEditorMinimizeButton"))
        QTimer.singleShot(0, minimize_then_accept)
        QTimer.singleShot(1000, event_loop.quit)
        event_loop.exec()
        self.assertEqual(observed, [True, "accepted"])
        self.assertFalse(dialog.isVisible())
        parent.close()

    def test_editor_window_buttons_and_geometry_are_restored(self):
        from app.ui.subtitle_dialog import SubtitleDialog

        first = SubtitleDialog()
        first.resize(700, 600)
        first.show()
        QApplication.processEvents()
        first.close()
        QApplication.processEvents()
        saved_geometry = self.settings.value("subtitle_editor/geometry")
        self.assertTrue(saved_geometry)

        restored = SubtitleDialog()
        flags = restored.windowFlags()
        self.assertTrue(flags & Qt.WindowType.FramelessWindowHint)
        self.assertIsNotNone(restored.findChild(QWidget, "subtitleEditorMaximizeButton"))
        self.assertIsNotNone(restored.findChild(QWidget, "subtitleEditorCloseButton"))
        self.assertIsNone(restored.findChild(QWidget, "subtitleEditorMinimizeButton"))
        restored.title_maximize_button.click()
        QApplication.processEvents()
        self.assertTrue(restored.isMaximized())
        restored.title_maximize_button.click()
        QApplication.processEvents()
        self.assertFalse(restored.isMaximized())
        self.assertTrue(restored.restoreGeometry(saved_geometry))
        self.assertEqual(restored.size(), first.size())
        restored.close()

        maximized = SubtitleDialog()
        maximized.showMaximized()
        QApplication.processEvents()
        maximized.close()
        QApplication.processEvents()
        restored_maximized = SubtitleDialog()
        self.assertTrue(restored_maximized.isMaximized())
        restored_maximized.close()

    def test_editor_subtitle_style_and_general_drag_policy(self):
        from app.ui.subtitle_dialog import SubtitleDialog

        dialog = SubtitleDialog((Subtitle(0, 1000, "Caption", 8),),
                                clip=Clip(0, 2000, 1, (Subtitle(0, 1000, "Caption", 8),)))
        self.assertEqual(dialog.table.cellWidget(0, 3).minimum(), 1)
        self.assertTrue(dialog.general_video_widget.subtitle_drag_enabled)
        self.assertTrue(dialog.video_widget.subtitle_drag_enabled)
        self.assertGreater(dialog.font_combo.count(), 0)
        dialog._accept_if_valid()
        self.assertEqual(dialog.clip.subtitle_font_family, dialog.font_combo.currentText())
        dialog.close()

    def test_subtitle_editor_allocates_enough_space_to_the_subtitle_table(self):
        from app.ui.subtitle_dialog import SubtitleDialog

        subtitle = Subtitle(0, 1000, "Caption")
        dialog = SubtitleDialog((subtitle,), clip=Clip(0, 2000, 1, (subtitle,)))
        dialog.show()
        QApplication.processEvents()

        self.assertEqual(dialog.table.minimumHeight(), 0)
        self.assertEqual(dialog.table.horizontalHeader().stretchLastSection(), True)
        self.assertEqual(
            dialog.table.verticalHeader().sectionResizeMode(0),
            QHeaderView.ResizeMode.Interactive,
        )
        preview_height, table_height = dialog.editor_splitter.sizes()
        self.assertGreater(preview_height, table_height)
        dialog.close()

    def test_multiline_subtitle_edit_is_preserved_when_saving(self):
        from app.ui.subtitle_dialog import SubtitleDialog

        subtitle = Subtitle(0, 1000, "Caption")
        dialog = SubtitleDialog((subtitle,), clip=Clip(0, 2000, 1, (subtitle,)))
        dialog.table.setCurrentCell(0, 2)
        dialog.table.editItem(dialog.table.item(0, 2))
        editor = dialog.table.findChild(QPlainTextEdit)
        self.assertIsNotNone(editor)
        editor.setPlainText("First line\nSecond line\nThird line")
        dialog.table.setCurrentCell(0, 0)
        QApplication.processEvents()

        expected = "First line\nSecond line\nThird line"
        self.assertEqual(dialog.table.item(0, 2).text(), expected)
        self.assertLessEqual(dialog.table.rowHeight(0), 52)
        dialog._accept_if_valid()
        self.assertEqual(dialog.subtitles[0].text, expected)
        self.assertEqual(dialog.clip.subtitles[0].text, expected)
        dialog.close()

    def test_subtitle_editor_has_subtitle_and_general_tabs_without_losing_edits(self):
        from app.ui.subtitle_dialog import SubtitleDialog

        subtitle = Subtitle(0, 2500, "First")
        dialog = SubtitleDialog((subtitle,), clip=Clip(0, 4000, 1, (subtitle,)))
        self.assertEqual(dialog.tabs.count(), 2)
        self.assertEqual(
            [dialog.tabs.tabText(index) for index in range(2)],
            ["Subtitles", "General"],
        )
        self.assertEqual(dialog.table.parentWidget(), dialog.editor_splitter)
        self.assertEqual(dialog.subtitle_x_slider.parentWidget(), dialog.subtitle_style_content)
        self.assertEqual(dialog.video_widget.parentWidget(), dialog.editor_splitter)
        self.assertIs(dialog.general_video_widget.parentWidget(), dialog.composition_preview_panel)
        self.assertIs(dialog.general_timeline.parentWidget(), dialog.general_content)
        self.assertEqual(dialog.windowTitle(), "Subtitle editor")
        self.assertEqual(dialog.position_preset_combo.count(), 9)
        self.assertEqual(dialog.table.horizontalHeader().stretchLastSection(), True)
        self.assertEqual(dialog.table.horizontalHeader().sectionResizeMode(2).name, "Interactive")
        self.assertEqual(dialog.table.horizontalHeader().sectionResizeMode(4).name, "Interactive")
        self.assertGreater(dialog.table.columnWidth(4), dialog.table.columnWidth(3))
        self.assertEqual(dialog.overlay_add_button.parentWidget(), dialog.overlay_content)
        self.assertIs(dialog.overlay_controls.parent(), dialog.overlay_content)
        self.assertIs(dialog.overlay_x_slider.parentWidget(), dialog.overlay_content)
        self.assertFalse(hasattr(dialog, "overlay_group"))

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
        self.assertNotIn("Split view", [dialog.tabs.tabText(i) for i in range(dialog.tabs.count())])
        dialog._update_preview_timelines(2000)
        self.assertEqual(dialog.subtitle_timeline.position, 2000)
        self.assertEqual(dialog.general_timeline.position, 2000)
        dialog.general_timeline.jump_seconds_combo.setCurrentIndex(1)
        self.assertEqual(dialog.subtitle_timeline.jump_seconds_combo.currentIndex(), 1)
        dialog.close()

    def test_general_view_drag_updates_the_subtitle_tab_preview(self):
        from app.ui.subtitle_dialog import SubtitleDialog

        dialog = SubtitleDialog(clip=Clip(0, 4000, 1))
        dialog.tabs.setCurrentWidget(dialog.general_page)
        dialog.add_view()

        dialog._video_view_dragged(0, 0.2, 0.1, 0.6, 0.8)

        expected_views = dialog.clip.video_views
        self.assertEqual(dialog.general_video_widget.video_views, expected_views)

        dialog.tabs.setCurrentWidget(dialog.subtitles_page)

        self.assertEqual(dialog.video_widget.video_views, expected_views)
        dialog.close()

    def test_general_view_controls_update_the_interactive_composition_preview(self):
        from app.ui.subtitle_dialog import SubtitleDialog

        dialog = SubtitleDialog(clip=Clip(0, 4000, 1))
        self.assertEqual(dialog.tabs.count(), 2)
        self.assertEqual(dialog.preview_splitter.count(), 2)
        self.assertIs(dialog.subtitle_timeline.parentWidget(), dialog.subtitles_page)
        self.assertIs(dialog.overlay_controls.parent(), dialog.overlay_content)
        self.assertEqual(dialog.view_layout_combo.itemData(0), "vertical")
        self.assertEqual(dialog.view_layout_combo.itemData(1), "horizontal")
        self.assertIs(dialog.video_views_group.parentWidget(), dialog.general_content)
        self.assertEqual(dialog.overlay_add_button.parentWidget(), dialog.overlay_content)
        self.assertIs(dialog.overlay_controls.parent(), dialog.overlay_content)
        self.assertFalse(dialog.video_views_group.isHidden())

        dialog.add_view()
        dialog.add_view()
        dialog.view_layout_combo.setCurrentIndex(dialog.view_layout_combo.findData("horizontal"))
        dialog.arrange_views()
        self.assertEqual(len(dialog.clip.video_views), 2)
        self.assertEqual(
            [(view.x, view.y, view.width, view.height) for view in dialog.clip.video_views],
            [(0.0, 0.0, 0.5, 1.0), (0.5, 0.0, 0.5, 1.0)],
        )

        dialog.view_controls[0].setValue(20)
        self.assertEqual(dialog.clip.video_views[1].source_x, 0.2)
        dialog.views_combo.setCurrentIndex(0)
        dialog.copy_view()
        dialog.views_combo.setCurrentIndex(1)
        dialog.view_controls[0].setValue(45)
        dialog.view_controls[4].setValue(50)
        dialog.paste_view()
        self.assertEqual(dialog.clip.video_views[1].source_x, 0.0)
        self.assertEqual(dialog.clip.video_views[1].x, 0.5)
        self.assertEqual(dialog.clip.video_views[1].source_width, 1.0)
        self.assertEqual(dialog.general_video_widget.video_views, dialog.clip.video_views)
        dialog.close()

    def test_output_view_drag_does_not_change_source_preview_crop(self):
        from app.ui.subtitle_dialog import SubtitleDialog

        original = VideoView(0.1, 0.2, 0.5, 0.4, 0.0, 0.0, 1.0, 1.0, "Original")
        dialog = SubtitleDialog(clip=Clip(0, 4000, 1, video_views=(original,)))
        dialog._apply_clip_visual_settings()
        source_widget = dialog.source_video_widget
        output_widget = dialog.general_video_widget

        self.assertTrue(source_widget.source_preview_mode)
        self.assertIsNone(source_widget.composition)
        self.assertFalse(source_widget.dual_region)
        self.assertEqual(source_widget.source_region_selection_index, 0)
        dialog._video_view_dragged(0, 0.25, 0.15, 0.4, 0.7)

        view = dialog.clip.video_views[0]
        self.assertEqual(
            (view.source_x, view.source_y, view.source_width, view.source_height),
            (0.1, 0.2, 0.5, 0.4),
        )
        self.assertEqual(
            (view.x, view.y, view.width, view.height),
            (0.25, 0.15, 0.4, 0.7),
        )
        self.assertEqual(source_widget.video_views, dialog.clip.video_views)
        self.assertEqual(source_widget.source_region_selection_index, 0)
        self.assertEqual(output_widget.video_views, dialog.clip.video_views)
        dialog.close()


    def test_source_rectangle_edit_and_rename_preserve_zone_placement(self):
        from app.ui.subtitle_dialog import SubtitleDialog

        dialog = SubtitleDialog(clip=Clip(0, 4000, 1))
        dialog.add_view()
        dialog._video_view_dragged(0, 0.2, 0.3, 0.4, 0.5)

        dialog._source_region_selected(0, 0.1, 0.15, 0.6, 0.7)
        view = dialog.clip.video_views[0]
        self.assertEqual((view.source_x, view.source_y, view.source_width, view.source_height),
                         (0.1, 0.15, 0.6, 0.7))
        self.assertEqual((view.x, view.y, view.width, view.height), (0.2, 0.3, 0.4, 0.5))
        self.assertEqual(view.name, "Zone 1")

        with patch("app.ui.subtitle_dialog.QInputDialog.getText",
                   return_value=("Detail", True)):
            dialog.rename_view()
        self.assertEqual(dialog.clip.video_views[0].name, "Detail")
        self.assertEqual(dialog.views_combo.currentText(), "Detail")
        dialog.close()

    def test_adding_a_zone_preserves_existing_zone_output_geometry(self):
        from app.ui.subtitle_dialog import SubtitleDialog

        dialog = SubtitleDialog(clip=Clip(0, 4000, 1))
        dialog.add_view()
        dialog._video_view_dragged(0, 0.12, 0.2, 0.55, 0.4)
        configured_geometry = (
            dialog.clip.video_views[0].x,
            dialog.clip.video_views[0].y,
            dialog.clip.video_views[0].width,
            dialog.clip.video_views[0].height,
        )

        dialog.add_view()

        self.assertEqual(
            (dialog.clip.video_views[0].x, dialog.clip.video_views[0].y,
             dialog.clip.video_views[0].width, dialog.clip.video_views[0].height),
            configured_geometry,
        )
        self.assertEqual(
            (dialog.clip.video_views[1].x, dialog.clip.video_views[1].y,
             dialog.clip.video_views[1].width, dialog.clip.video_views[1].height),
            (0.68, 0.05, 0.27, 0.27),
        )
        dialog.close()


    def test_generic_zones_can_be_added_and_arranged_with_an_inset(self):
        from app.ui.subtitle_dialog import SubtitleDialog

        dialog = SubtitleDialog(clip=Clip(0, 4000, 1))
        self.assertFalse(dialog.video_views_group.isHidden())
        self.assertFalse(dialog.general_video_widget.composition_interaction_enabled)

        dialog.add_view()
        self.assertEqual(dialog.clip.video_views[0].name, "Zone 1")
        dialog.add_view()
        dialog.view_layout_combo.setCurrentIndex(dialog.view_layout_combo.findData("inset"))
        dialog.arrange_views()

        self.assertEqual(len(dialog.clip.video_views), 2)
        self.assertEqual((dialog.clip.video_views[0].x, dialog.clip.video_views[0].width), (0.0, 1.0))
        self.assertEqual((dialog.clip.video_views[1].x, dialog.clip.video_views[1].width), (0.68, 0.27))
        self.assertEqual(dialog.video_widget.video_views, dialog.clip.video_views)
        self.assertTrue(dialog.general_video_widget.composition_interaction_enabled)

        dialog.composition_mode.setCurrentIndex(dialog.composition_mode.findData("solid"))
        self.assertEqual(dialog.video_widget.composition, dialog.clip.portrait_composition)
        self.assertEqual(dialog.video_widget.video_views, dialog.clip.video_views)
        dialog.close()

    def test_new_zones_start_in_source_draw_mode_and_use_a_readable_inset(self):
        from app.ui.subtitle_dialog import SubtitleDialog

        dialog = SubtitleDialog(clip=Clip(0, 4000, 1))
        dialog.add_view()
        self.assertTrue(dialog.select_source_region_button.isChecked())
        self.assertEqual(dialog.source_video_widget.source_region_selection_index, 0)

        dialog.add_view()
        first, second = dialog.clip.video_views
        self.assertEqual((first.x, first.y, first.width, first.height), (0.0, 0.0, 1.0, 1.0))
        self.assertEqual((second.x, second.y, second.width, second.height), (0.68, 0.05, 0.27, 0.27))
        self.assertEqual(dialog.view_layout_combo.currentData(), "inset")
        self.assertEqual(dialog.preview_splitter.count(), 2)
        dialog.close()

    def test_zone_quality_hint_reports_when_a_crop_needs_upscaling(self):
        from app.ui.subtitle_dialog import SubtitleDialog

        dialog = SubtitleDialog(clip=Clip(0, 4000, 1))
        dialog.add_view()
        source = QImage(1920, 1080, QImage.Format.Format_RGB32)
        source.fill(Qt.GlobalColor.white)
        dialog.source_video_widget.frame_image = source
        dialog._source_region_selected(0, 0.25, 0.25, 0.25, 0.25)

        self.assertIn("480 × 270 px", dialog.zone_quality_status.text())
        self.assertIn("1080 × 1920 px", dialog.zone_quality_status.text())
        self.assertIn("must be enlarged", dialog.zone_quality_status.text())
        dialog.close()

    def test_subtitle_timeline_seeks_relative_to_clip_and_stays_bounded(self):
        from app.ui.subtitle_dialog import SubtitleDialog

        clip = Clip(4_000, 10_000, 1)
        dialog = SubtitleDialog(source="/tmp/source.mp4", clip=clip)
        dialog._preview_media_loaded = True
        dialog._update_preview_timelines(6_500)
        self.assertEqual(dialog.subtitle_timeline.position, 2_500)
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
        self.assertEqual(dialog.table.columnCount(), 6)
        self.assertEqual([dialog.table.horizontalHeaderItem(column).text()
                          for column in range(dialog.table.columnCount())],
                         ["Start (HH:MM:SS.mmm)", "End (HH:MM:SS.mmm)",
                          "Subtitle text", "Size", "Font", "Color"])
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
        self.assertEqual(dialog.table.columnCount(), 6)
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

    def test_reordering_subtitles_preserves_style_and_defines_export_layers(self):
        from app.ui.subtitle_dialog import SubtitleDialog

        lower = Subtitle(0, 2000, "Lower", 24, "top", 0.5, 0.12)
        upper = Subtitle(0, 2000, "Upper", 48, "bottom", 0.5, 0.88)
        clip = Clip(0, 3000, 1, (lower, upper))
        dialog = SubtitleDialog(clip.subtitles, clip=clip)
        dialog._move_table_row(1, 0)
        self.assertEqual(dialog.table.item(0, 2).text(), "Upper")
        self.assertEqual(dialog.table.cellWidget(0, 3).value(), 48)
        self.assertEqual(dialog._subtitle_custom_positions[0], (0.5, 0.88))
        dialog._accept_if_valid()
        self.assertEqual([item.text for item in dialog.subtitles], ["Upper", "Lower"])
        self.assertEqual([item.font_size for item in dialog.subtitles], [48, 24])
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "ordered.ass"
            _write_clip_ass(dialog.clip, dialog.subtitles, output)
            dialogues = [line for line in output.read_text().splitlines()
                         if line.startswith("Dialogue:")]
            self.assertEqual([line.split(":", 1)[1].split(",", 1)[0].strip()
                              for line in dialogues], ["1", "0"])
            self.assertIn("Upper", dialogues[0])
            self.assertIn("Lower", dialogues[1])
        dialog.close()

    def test_export_filter_follows_mixed_layer_order_in_both_directions(self):
        from app.models.video_overlay import VideoOverlay

        subtitle = Subtitle(0, 1000, "Text")
        overlay = VideoOverlay("image.png", start_ms=0, end_ms=1000)
        for order, overlay_should_be_last in (
            ((("overlay", 0), ("subtitle", 0)), True),
            ((("subtitle", 0), ("overlay", 0)), False),
        ):
            with self.subTest(order=order):
                clip = Clip(0, 2000, 1, (subtitle,), overlays=(overlay,), layer_order=order)
                command = _build_export_command("ffmpeg", "source.mp4", clip, "output", layered=True)
                graph = command[command.index("-filter_complex") + 1]
                overlay_position = graph.index("overlay=x=W*0.800000")
                subtitle_position = graph.index(
                    ";[layer_base]null[layer_0]" if overlay_should_be_last
                    else ";[layer_0]null[layer_1]"
                )
                if overlay_should_be_last:
                    self.assertLess(subtitle_position, overlay_position)
                else:
                    self.assertLess(overlay_position, subtitle_position)

    def test_mixed_layer_order_is_persisted_and_legacy_projects_keep_default(self):
        from app.models.video_overlay import VideoOverlay

        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source.mp4"
            source.touch()
            path = Path(directory) / "project.json"
            subtitle = Subtitle(0, 1000, "Text")
            overlay = VideoOverlay("image.png", start_ms=0, end_ms=1000)
            order = (("overlay", 0), ("subtitle", 0))
            Project(str(source), (Clip(0, 2000, 1, (subtitle,), overlays=(overlay,),
                                       layer_order=order),)).save(path)
            self.assertEqual(Project.load(path).clips[0].layer_order, order)
            payload = json.loads(path.read_text(encoding="utf-8"))
            payload["version"] = 7
            payload["clips"][0].pop("layer_order")
            path.write_text(json.dumps(payload), encoding="utf-8")
            legacy_clip = Project.load(path).clips[0]
            self.assertEqual(legacy_clip.layer_order, (("subtitle", 0), ("overlay", 0)))

    def test_source_preview_keeps_full_frame_and_highlights_only_selected_crop(self):
        from app.ui.video_player import VideoDisplayWidget

        app = QApplication.instance() or QApplication([])
        widget = VideoDisplayWidget(minimum_size=(0, 0))
        widget.resize(200, 100)
        widget.frame_image = QImage(100, 100, QImage.Format.Format_RGB32)
        widget.frame_image.fill(Qt.GlobalColor.white)
        widget.set_source_region_selection(True, 0, (
            VideoView(0.1, 0.1, 0.3, 0.3, name="Selected"),
            VideoView(0.6, 0.6, 0.3, 0.3, name="Other"),
        ))
        output = QImage(widget.size(), QImage.Format.Format_RGB32)
        output.fill(Qt.GlobalColor.black)
        painter = QPainter(output)
        widget._paint_source_regions(painter)
        painter.end()

        # The 1:1 source is centered, un-cropped, and the other region has no tint.
        self.assertEqual(output.pixelColor(125, 75), QColor(Qt.GlobalColor.white))
        self.assertEqual(output.pixelColor(55, 50), QColor(Qt.GlobalColor.white))
        self.assertEqual(output.pixelColor(60, 10), QColor(255, 205, 40))
        widget.close()
        widget.deleteLater()
        app.processEvents()


    def test_preview_paints_image_and_text_in_the_configured_row_order(self):
        from app.models.video_overlay import VideoOverlay
        from app.ui.video_player import VideoDisplayWidget

        with tempfile.TemporaryDirectory() as directory:
            image_path = Path(directory) / "red.png"
            image = QImage(100, 100, QImage.Format.Format_RGB32)
            image.fill(Qt.GlobalColor.red)
            self.assertTrue(image.save(str(image_path)))
            widget = VideoDisplayWidget(minimum_size=(1, 1))
            widget.resize(100, 100)
            widget.set_subtitle_overlays((Subtitle(0, 1000, "TEST", 36, "center", 0.5, 0.5),), (0,))
            widget.set_overlay_images((VideoOverlay(str(image_path), 0.5, 0.5, 1),))
            widget.set_layer_order((("overlay", 0), ("subtitle", 0)))
            widget.show()
            QApplication.processEvents()
            rendered = QImage(widget.size(), QImage.Format.Format_RGB32)
            rendered.fill(Qt.GlobalColor.black)
            painter = QPainter(rendered)
            widget.render(painter, QPoint(0, 0))
            painter.end()
            self.assertEqual(rendered.pixelColor(50, 30), Qt.GlobalColor.red)
            self.assertEqual(sum(rendered.pixelColor(x, y) != Qt.GlobalColor.red
                                 for y in range(40, 55) for x in range(25, 75)), 0)

            widget.set_layer_order((("subtitle", 0), ("overlay", 0)))
            QApplication.processEvents()
            painter = QPainter(rendered)
            widget.render(painter, QPoint(0, 0))
            painter.end()
            self.assertGreater(sum(rendered.pixelColor(x, y) != Qt.GlobalColor.red
                                   for y in range(40, 55) for x in range(25, 75)), 0)
            widget.close()

    def test_subtitle_editor_geometry_is_saved_when_accepted_and_restored(self):
        from app.ui.subtitle_dialog import SubtitleDialog

        dialog = SubtitleDialog(clip=Clip(0, 4000, 1))
        dialog.resize(760, 680)
        dialog.show()
        QApplication.processEvents()
        expected_size = dialog.size()

        dialog.accept()

        self.assertTrue(self.settings.value("subtitle_editor/geometry"))
        restored = SubtitleDialog(clip=Clip(0, 4000, 1))
        restored.show()
        QApplication.processEvents()
        self.assertEqual(restored.size(), expected_size)
        restored.close()

    def test_subtitle_table_rows_reorder_by_mouse_drag(self):
        from app.ui.subtitle_dialog import SubtitleDialog

        subtitles = (
            Subtitle(0, 2000, "First", 24, "top", 0.5, 0.12),
            Subtitle(0, 2000, "Second", 48, "bottom", 0.5, 0.88),
        )
        dialog = SubtitleDialog(subtitles)
        dialog.resize(1000, 800)
        dialog.show()
        QApplication.processEvents()

        table = dialog.table
        self.assertEqual(table.columnWidth(0), 150)
        self.assertEqual(table.columnWidth(1), 150)
        self.assertEqual(table.columnWidth(3), 72)
        self.assertEqual(table.columnWidth(4), 132)
        self.assertEqual(table.columnWidth(5), 128)
        header = table.verticalHeader()
        self.assertEqual(header.width(), 34)
        self.assertFalse(header.sectionsMovable())
        self.assertEqual(header.defaultAlignment(), Qt.AlignmentFlag.AlignCenter)
        self.assertIn("QHeaderView::section:hover", header.styleSheet())
        start = header.sectionViewportPosition(0) + header.sectionSize(0) // 2
        end = header.sectionViewportPosition(1) + header.sectionSize(1) // 2
        QTest.mousePress(header.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(8, start))
        QTest.mouseMove(header.viewport(), QPoint(8, end), delay=100)
        QTest.mouseRelease(header.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(8, end))
        QApplication.processEvents()

        self.assertEqual(table.item(0, 2).text(), "Second")
        self.assertEqual(table.cellWidget(0, 3).value(), 48)
        self.assertEqual(dialog._subtitle_custom_positions[0], (0.5, 0.88))

        start = header.sectionViewportPosition(0) + header.sectionSize(0) // 2
        end = header.sectionViewportPosition(1) + header.sectionSize(1) // 2
        QTest.mousePress(header.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(8, start))
        QTest.mouseMove(header.viewport(), QPoint(8, end), delay=100)
        QTest.mouseRelease(header.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(8, end))
        QApplication.processEvents()

        self.assertEqual([table.item(row, 2).text() for row in range(2)], ["First", "Second"])
        self.assertEqual([table.cellWidget(row, 3).value() for row in range(2)], [24, 48])
        dialog.close()

    def test_overlay_row_reorders_without_missing_cell_widget_crash(self):
        from app.models.video_overlay import VideoOverlay
        from app.ui.subtitle_dialog import SubtitleDialog

        subtitle = Subtitle(500, 1500, "Subtitle row", 32, "bottom")
        overlay = VideoOverlay("/tmp/example-overlay.png", start_ms=0, end_ms=1000)
        clip = Clip(0, 3000, 1, (subtitle,), overlays=(overlay,))
        dialog = SubtitleDialog(clip.subtitles, clip=clip)
        dialog.table.removeCellWidget(1, 3)
        dialog.table.removeCellWidget(1, 4)

        dialog._move_table_row(1, 0)

        self.assertEqual(dialog.table.item(0, 2).text(), "🖼 example-overlay.png")
        self.assertEqual(dialog._overlay_rows, {0: overlay})
        self.assertIsNone(dialog.table.cellWidget(0, 3))
        self.assertEqual(dialog.table.cellWidget(1, 3).value(), 32)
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
        self.assertEqual(dialog.video_widget.minimumWidth(), 480)
        dialog.player.stop()
        dialog.table.item(0, 2).setText("Corrected")
        dialog.add_subtitle()
        dialog.table.item(1, 2).setText("Added")
        dialog._accept_if_valid()
        self.assertEqual(dialog.subtitles, (
            Subtitle(1000, 2500, "Corrected", 36, "top", 0.5, 0.12, "DejaVu Sans", "#FFFFFF"),
            Subtitle(2500, 4500, "Added", 36, "top", 0.5, 0.12, "DejaVu Sans", "#FFFFFF"),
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

    def test_export_dialog_can_select_only_requested_clips(self):
        first, second = Clip(0, 1000, 1), Clip(1000, 2000, 2)
        dialog = ExportDialog("/tmp/source.mp4", [first, second])
        dialog.clip_checks[0].setChecked(False)
        dialog.clip_checks[1].setChecked(True)
        with patch("app.ui.export_dialog.VideoExportWorker") as worker_class, \
             patch("app.ui.export_dialog.QMessageBox.warning"):
            dialog.start_export()
        args = worker_class.call_args.args
        self.assertEqual(args[1], [second])
        self.assertEqual(args[3], ("clip_002.mp4",))
        dialog.close()

    def test_existing_export_names_require_confirmation_before_export(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory, "clip_001.mp4")
            output.write_text("keep this file", encoding="utf-8")
            dialog = ExportDialog("/tmp/source.mp4", [Clip(0, 1000, 1)])
            dialog.folder_edit.setText(directory)
            self.assertEqual(dialog.name_edits[0].text(), "clip_001.mp4")

            with (patch("app.ui.export_dialog.QMessageBox.question",
                        return_value=QMessageBox.StandardButton.No) as question,
                  patch("app.ui.export_dialog.VideoExportWorker") as worker_class):
                dialog.start_export()

            question.assert_called_once()
            worker_class.assert_not_called()
            self.assertIsNone(dialog.worker)
            self.assertEqual(output.read_text(encoding="utf-8"), "keep this file")
            dialog.close()

    def test_confirmed_existing_exports_are_passed_for_safe_replacement(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory, "clip_001.mp4")
            output.write_text("old export", encoding="utf-8")
            dialog = ExportDialog("/tmp/source.mp4", [Clip(0, 1000, 1)])
            dialog.folder_edit.setText(directory)

            with (patch("app.ui.export_dialog.QMessageBox.question",
                        return_value=QMessageBox.StandardButton.Yes) as question,
                  patch("app.ui.export_dialog.VideoExportWorker") as worker_class):
                dialog.start_export()

            question.assert_called_once()
            self.assertEqual(worker_class.call_args.kwargs["overwrite"], ("clip_001.mp4",))
            worker_class.return_value.start.assert_called_once_with()
            self.assertEqual(output.read_text(encoding="utf-8"), "old export")
            dialog.close()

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
            self.assertEqual(dialog.preview_play_button.text(), "Lire / mettre en pause l’aperçu")
            self.assertEqual(dialog.preview_timeline.jump_label.text(), "Saut :")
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

    def test_existing_destination_name_is_preserved_for_replacement_prompt(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory, "clips")
            folder.mkdir()
            (folder / "clip_001.mp4").touch()
            (folder / "clip_002.mp4").touch()
            dialog = ExportDialog(str(Path(directory, "source.mp4")), [Clip(0, 1000, 1)])
            dialog.folder_edit.setText(str(folder))
            self.assertEqual(dialog.name_edits[0].text(), "clip_001.mp4")
            dialog.close()


if __name__ == "__main__":
    unittest.main()
