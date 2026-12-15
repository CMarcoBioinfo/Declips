"""Export non destructif de clips vidéo avec FFmpeg."""

import os
import re
import shutil
import subprocess
import tempfile
import textwrap
import threading
from pathlib import Path

from PySide6.QtGui import QColor

from app.utils.runtime_paths import executable_path
from app.utils.subtitle_layout import layout_subtitle


def ffmpeg_path():
    """Retourne FFmpeg s'il est disponible."""
    return executable_path("ffmpeg")


EXPORT_FORMATS = {
    "mp4_h264": {"extension": ".mp4", "video_codec": "libx264", "audio_codec": "aac", "audio_bitrate": "128k"},
    "mp4_h265": {"extension": ".mp4", "video_codec": "libx265", "audio_codec": "aac", "audio_bitrate": "128k"},
    "webm_vp9": {"extension": ".webm", "video_codec": "libvpx-vp9", "audio_codec": "libopus", "audio_bitrate": "128k"},
}

EXPORT_QUALITIES = {
    "480p": {"width": 480, "height": 854, "crf": {"mp4_h264": "28", "mp4_h265": "30", "webm_vp9": "34"}},
    "720p": {"width": 720, "height": 1280, "crf": {"mp4_h264": "25", "mp4_h265": "27", "webm_vp9": "32"}},
    "1080p": {"width": 1080, "height": 1920, "crf": {"mp4_h264": "22", "mp4_h265": "24", "webm_vp9": "30"}},
}

EXPORT_ORIENTATIONS = ("portrait", "landscape")


def validate_output_names(names, video_format="mp4_h264"):
    """Valide des noms de fichiers simples, uniques et adaptés au format."""
    if video_format not in EXPORT_FORMATS:
        raise ValueError("Format d’export non pris en charge.")
    if not names:
        raise ValueError("Aucun clip à exporter.")
    extension = EXPORT_FORMATS[video_format]["extension"]
    result = []
    for name in names:
        name = name.strip()
        if not name or Path(name).name != name or name in {".", ".."}:
            raise ValueError("Chaque nom doit être un nom de fichier, sans dossier.")
        if Path(name).suffix.lower() != extension or any(ord(c) < 32 for c in name):
            raise ValueError(f"Chaque nom doit être un fichier {extension[1:].upper()} valide.")
        result.append(name)
    if len({name.casefold() for name in result}) != len(result):
        raise ValueError("Chaque clip doit avoir un nom de fichier différent.")
    return tuple(result)


def unique_output_name(directory, name, reserved=(), check_files=True):
    """Propose un nom unique, éventuellement en ignorant les fichiers présents."""
    directory = Path(directory)
    reserved_names = {item.casefold() for item in reserved}
    path = Path(name)
    match = re.match(r"^(.*?)(\d+)$", path.stem)
    if match:
        prefix, digits = match.groups()
        index = int(digits)
        make_name = lambda number: f"{prefix}{number:0{len(digits)}d}{path.suffix}"
    else:
        index = 1
        make_name = lambda number: f"{path.stem}_{number}{path.suffix}"
    candidate = directory / name
    while (check_files and candidate.exists()) or candidate.name.casefold() in reserved_names:
        index += 1
        candidate = directory / make_name(index)
    return candidate.name


def _write_clip_subtitles(clip, subtitles, filename, relative=True):
    """Écrit les sous-titres relatifs au clip courant en SRT."""
    prepared = []
    for subtitle in subtitles:
        if relative:
            start = max(0, subtitle.start_ms)
            end = min(clip.duration_ms, subtitle.end_ms)
        else:
            start = max(clip.start_ms, subtitle.start_ms) - clip.start_ms
            end = min(clip.end_ms, subtitle.end_ms) - clip.start_ms
        if start < end:
            prepared.append((start, end, subtitle.text))

    def srt_time(milliseconds):
        hours, remainder = divmod(milliseconds, 3_600_000)
        minutes, remainder = divmod(remainder, 60_000)
        seconds, milliseconds = divmod(remainder, 1_000)
        return f"{hours:02}:{minutes:02}:{seconds:02},{milliseconds:03}"

    boundaries = sorted({point for start, end, _text in prepared for point in (start, end)})
    cues = []
    for start, end in zip(boundaries, boundaries[1:]):
        active = [text for item_start, item_end, text in prepared
                  if item_start < end and item_end > start]
        if not active:
            continue
        text = "\n".join(
            "\n".join(textwrap.wrap(line, width=42, break_long_words=True))
            for subtitle_text in active for line in subtitle_text.splitlines()
        )
        if cues and cues[-1][1] == start and cues[-1][2] == text:
            cues[-1] = (cues[-1][0], end, text)
        else:
            cues.append((start, end, text))

    lines = []
    for cue_number, (start, end, text) in enumerate(cues, start=1):
        lines.extend((str(cue_number), f"{srt_time(start)} --> {srt_time(end)}", text, ""))
    Path(filename).write_text("\n".join(lines), encoding="utf-8-sig")


def _write_clip_ass(clip, subtitles, filename, relative=True, resolution=(1080, 1920), composition=None,
                    font_family=None, layer_order=None):
    """Écrit les sous-titres en ASS avec une ancre identique à l'aperçu."""
    prepared = []
    for subtitle in subtitles:
        if relative:
            start = max(0, subtitle.start_ms)
            end = min(clip.duration_ms, subtitle.end_ms)
        else:
            start = max(clip.start_ms, subtitle.start_ms) - clip.start_ms
            end = min(clip.end_ms, subtitle.end_ms) - clip.start_ms
        if start < end:
            prepared.append((start, end, subtitle))

    def ass_time(milliseconds):
        centiseconds = milliseconds // 10
        hours, remainder = divmod(centiseconds, 360_000)
        minutes, remainder = divmod(remainder, 6_000)
        seconds, centiseconds = divmod(remainder, 100)
        return f"{hours}:{minutes:02}:{seconds:02}.{centiseconds:02}"

    alignment = {"bottom": 2, "center": 5, "top": 8}
    width, height = resolution
    font_scale = width / 1080
    lines = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {width}", f"PlayResY: {height}", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
        "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, "
        "Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
    ]
    from PySide6.QtGui import QFont

    font_family = (font_family or getattr(clip, "subtitle_font_family", "DejaVu Sans"))
    font_family = font_family.replace("\\", "").replace(",", "")
    laid_out_text = {}
    for index, (_start, _end, subtitle) in enumerate(prepared):
        size = max(1, round((subtitle.font_size or getattr(clip, "subtitle_font_size", 30)) * font_scale))
        position = subtitle.position or getattr(clip, "subtitle_position", "bottom")
        horizontal_margin = max(12, width // 14)
        text_width = max(1, round((width - 2 * horizontal_margin) *
                                  (0.86 if subtitle.position_x is not None else 1.0)))
        max_text_height = max(1, round((height - 2 * max(8, height // 30)) *
                                       (0.42 if position == "center" else 0.34)))
        layout_font = QFont(subtitle.font_family or font_family)
        layout_font.setBold(True)
        layout_font.setPixelSize(size)
        wrapped_text, fitted_size, _text_height = layout_subtitle(
            subtitle.text, layout_font, text_width, max_text_height
        )
        size = fitted_size
        laid_out_text[index] = wrapped_text
        if subtitle.position_x is not None and subtitle.position_y is not None:
            alignment_value = 7
            margin_l = round(width * subtitle.position_x)
            margin_v = round(height * subtitle.position_y)
        else:
            alignment_value = alignment.get(position, 2)
            margin_l, margin_v = 40, 40
        item_font = (subtitle.font_family or font_family).replace("\\", "").replace(",", "")
        color = QColor(subtitle.color or "#FFFFFF")
        if not color.isValid():
            color = QColor("#FFFFFF")
        red, green, blue = color.red(), color.green(), color.blue()
        ass_color = f"&H00{blue:02X}{green:02X}{red:02X}"
        lines.append(
            f"Style: Subtitle{index},{item_font},{size},{ass_color},&H000000FF,"
            f"&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,3,0,"
            f"{alignment_value},{margin_l},40,{margin_v},1"
        )
    lines.extend(("", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"))
    ordered_layers = tuple(layer_order or clip.layer_order)
    subtitle_positions = {source_index: position for position, (kind, source_index)
                          in enumerate(ordered_layers) if kind == "subtitle"}
    for index, (start, end, subtitle) in enumerate(prepared):
        source_index = next((source for source, original in enumerate(subtitles)
                             if original is subtitle), index)
        text = laid_out_text[index].replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}").replace("\r\n", "\n").replace("\n", "\\N")
        if subtitle.position_x is not None and subtitle.position_y is not None:
            x = round(width * subtitle.position_x)
            y = round(height * subtitle.position_y)
            text = f"{{\\an5\\pos({x},{y})}}" + text
        # ASS draws higher layers in front; for rows ordered front-to-back, keep earlier rows higher.
        ass_layer = max(0, len(ordered_layers) - subtitle_positions.get(source_index, index) - 1)
        lines.append(f"Dialogue: {ass_layer},{ass_time(start)},{ass_time(end)},Subtitle{index},,0,0,0,,{text}")
    Path(filename).write_text("\n".join(lines) + "\n", encoding="utf-8")


def _build_export_command(ffmpeg, source, clip, temporary, video_format="mp4_h264", quality="1080p",
                          orientation="portrait", composition=None, layered=False):
    """Construit la commande FFmpeg selon format, qualité et orientation."""
    if video_format not in EXPORT_FORMATS:
        raise ValueError("Format d’export non pris en charge.")
    if quality not in EXPORT_QUALITIES:
        raise ValueError("Profil de qualité non pris en charge.")
    if orientation not in EXPORT_ORIENTATIONS:
        raise ValueError("Orientation d’export non prise en charge.")
    format_options = EXPORT_FORMATS[video_format]
    profile = EXPORT_QUALITIES[quality]
    width, height = profile["width"], profile["height"]
    if orientation == "landscape":
        width, height = height, width
    composition = composition or getattr(clip, f"{orientation}_composition", None)
    output_height = height
    if composition and composition.band_height:
        band = round(output_height * composition.band_height)
        height = output_height - 2 * band
        height -= height % 2
    if composition is None:
        from app.models.video_composition import VideoComposition
        composition = VideoComposition()
    zoom, center_x, center_y = composition.zoom, composition.center_x, composition.center_y
    if composition.mode == "crop":
        filter_graph = (
            f"[0:v]scale={width}:{height}:force_original_aspect_ratio=increase:flags=bicubic,"
            f"crop={width}:{height}:(iw-{width})*{center_x:.6f}:(ih-{height})*{center_y:.6f},"
            f"scale=iw*{zoom:.6f}:ih*{zoom:.6f}:flags=bicubic,"
            f"crop={width}:{height}:(iw-{width})*{center_x:.6f}:(ih-{height})*{center_y:.6f},setsar=1[content];"
            f"color=c=black:s={width}x{output_height}[background];"
            "[background][content]overlay=(W-w)/2:(H-h)/2,setsar=1[base];"
            "[base]setpts=PTS-STARTPTS[vout]"
        )
    elif composition.mode == "blur":
        bg_width, bg_height = width // 4, (height // 4) // 2 * 2
        filter_graph = (
            "[0:v]split=2[bg][fg];"
            f"[bg]scale={bg_width}:{bg_height}:force_original_aspect_ratio=increase:flags=bicubic,"
            f"crop={bg_width}:{bg_height},boxblur=12:6,scale={width}:{height}:flags=bicubic[blurred];"
            f"[fg]scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"scale=iw*{zoom:.6f}:ih*{zoom:.6f}:flags=bicubic,setsar=1[foreground];"
            f"[blurred][foreground]overlay=(W-w)*{center_x:.6f}:(H-h)*{center_y:.6f},setsar=1[content];"
            f"color=c=black:s={width}x{output_height}[background];"
            "[background][content]overlay=(W-w)/2:(H-h)/2,setsar=1[base];"
            "[base]setpts=PTS-STARTPTS[vout]"
        )
    else:
        filter_graph = (
            f"[0:v]scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"scale=iw*{zoom:.6f}:ih*{zoom:.6f}:flags=bicubic,setsar=1[foreground];"
            f"color=c=black:s={width}x{height}[content_bg];"
            f"[content_bg][foreground]overlay=(W-w)*{center_x:.6f}:(H-h)*{center_y:.6f},setsar=1[content];"
            f"color=c=black:s={width}x{output_height}[background];"
            "[background][content]overlay=(W-w)/2:(H-h)/2,setsar=1[base];"
            "[base]setpts=PTS-STARTPTS[vout]"
        )
    if getattr(clip, "dual_region", False) and not getattr(clip, "video_views", ()):
        camera = clip.camera_region
        gameplay = clip.gameplay_region
        cx, cy, cw, ch = camera
        gx, gy, gw, gh = gameplay
        filter_graph = (
            f"[0:v]split=2[camera_src][game_src];"
            f"[camera_src]crop=iw*{cw:.6f}:ih*{ch:.6f}:iw*{cx:.6f}:ih*{cy:.6f},"
            f"scale={width}:{output_height // 2}:force_original_aspect_ratio=increase:flags=bicubic,"
            f"crop={width}:{output_height // 2}[camera];"
            f"[game_src]crop=iw*{gw:.6f}:ih*{gh:.6f}:iw*{gx:.6f}:ih*{gy:.6f},"
            f"scale={width}:{output_height // 2}:force_original_aspect_ratio=increase:flags=bicubic,"
            f"crop={width}:{output_height // 2}[game];"
            f"[camera][game]vstack=inputs=2,setsar=1[vout]"
        )
    if getattr(clip, "dual_region", False) and not getattr(clip, "video_views", ()):
        width, height = width, output_height
    views = tuple(getattr(clip, "video_views", ()))
    if views:
        branches = []
        labels = []
        branches.append("[0:v]split=" + str(len(views)) + "" + "".join(f"[source_{i}]" for i in range(len(views))))
        for index, view in enumerate(views):
            label = f"view_{index}"
            labels.append(label)
            target_width = max(2, round(width * view.width) // 2 * 2)
            target_height = max(2, round(output_height * view.height) // 2 * 2)
            branches.append(
                f"[source_{index}]crop=iw*{view.source_width:.6f}:ih*{view.source_height:.6f}:"
                f"iw*{view.source_x:.6f}:ih*{view.source_y:.6f},"
                f"scale={target_width}:{target_height}:force_original_aspect_ratio=decrease:flags=bicubic,"
                f"setsar=1,pad={target_width}:{target_height}:(ow-iw)/2:(oh-ih)/2:color=black[{label}]"
            )
        layers = [f"color=c=black:s={width}x{output_height}[views_bg]"]
        current = "views_bg"
        for index, (view, label) in enumerate(zip(views, labels)):
            output = "vout" if index == len(views) - 1 else f"views_layer_{index}"
            layers.append(
                f"[{current}][{label}]overlay=x=W*{view.x:.6f}:y=H*{view.y:.6f}:shortest=1[{output}]"
            )
            current = output
        filter_graph = ";".join((*branches, *layers))
        width, height = width, output_height
    overlays = tuple(getattr(clip, "overlays", ()))
    overlay_inputs = []
    layer_order = tuple(getattr(clip, "layer_order", ()))
    if overlays:
        if layered:
            filter_graph = filter_graph.replace("[vout]", "[layer_base]")
            overlay_inputs = [value for overlay in overlays
                              for value in ("-stream_loop", "-1", "-i", overlay.path)]
            for layer_index, (kind, item_index) in enumerate(reversed(layer_order)):
                previous = "layer_base" if layer_index == 0 else f"layer_{layer_index - 1}"
                original_index = len(layer_order) - layer_index - 1
                output_label = f"layer_{layer_index}"
                if kind == "subtitle":
                    # Export replaces this placeholder with a subtitles filter at this
                    # exact depth, so row order works whether text is front or back.
                    filter_graph += f";[{previous}]null[{output_label}]"
                elif kind == "overlay":
                    overlay = overlays[item_index]
                    if overlay.start_ms is None:
                        enable = ""
                    else:
                        enable = f":enable='between(t,{overlay.start_ms / 1000:.3f},{overlay.end_ms / 1000:.3f})'"
                    filter_graph += (
                        f";[{item_index + 1}:v]setpts=PTS-STARTPTS,scale=w={width}*{overlay.width:.6f}:h=-1:flags=lanczos[overlay_{original_index}];"
                        f"[{previous}][overlay_{original_index}]overlay=x=W*{overlay.x:.6f}-w/2:"
                        f"y=H*{overlay.y:.6f}-h/2:shortest=1{enable}[{output_label}]"
                    )
            current = f"layer_{len(layer_order) - 1}"
            filter_graph += f";[{current}]null[vout]"
        else:
            filter_graph = filter_graph.replace("[vout]", "[video_base]")
            for index, overlay in enumerate(overlays):
                overlay_inputs.extend(("-stream_loop", "-1", "-i", overlay.path))
                source_label = "video_base" if index == 0 else f"video_{index - 1}"
                output_label = "vout" if index == len(overlays) - 1 else f"video_{index}"
                if overlay.start_ms is None:
                    enable = ""
                else:
                    enable = f":enable='between(t,{overlay.start_ms / 1000:.3f},{overlay.end_ms / 1000:.3f})'"
                filter_graph += (
                    f";[{index + 1}:v]setpts=PTS-STARTPTS,scale=w={width}*{overlay.width:.6f}:h=-1:flags=lanczos[overlay_{index}];"
                    f"[{source_label}][overlay_{index}]overlay="
                    f"x=W*{overlay.x:.6f}-w/2:y=H*{overlay.y:.6f}-h/2:shortest=1{enable}[{output_label}]"
                )
    command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
        "-ss", f"{clip.start_ms / 1000:.3f}", "-i", str(source),
        *overlay_inputs,
        "-t", f"{(clip.end_ms - clip.start_ms) / 1000:.3f}", "-map", "0:a?",
        "-filter_complex", filter_graph, "-map", "[vout]",
        "-c:v", format_options["video_codec"], "-crf", profile["crf"][video_format],
        "-pix_fmt", "yuv420p", "-c:a", format_options["audio_codec"],
        "-b:a", format_options["audio_bitrate"]]
    if video_format == "mp4_h264":
        command.extend(("-preset", "ultrafast"))
    elif video_format == "mp4_h265":
        command.extend(("-preset", "ultrafast", "-tag:v", "hvc1"))
    else:
        command.extend(("-deadline", "good", "-cpu-used", "4", "-b:v", "0"))
    if video_format.startswith("mp4_"):
        command.extend(("-movflags", "+faststart"))
    command.extend(("-progress", "pipe:1", "-nostats", str(temporary)))
    return command


def export_clip(source, clip, destination, progress_callback=None, cancel_event=None, subtitles=(),
                video_format="mp4_h264", quality="1080p", orientation="portrait", composition=None,
                overwrite=False):
    """Encode un clip selon le format, le profil et l’orientation choisis."""
    ffmpeg = ffmpeg_path()
    if not ffmpeg:
        raise RuntimeError("FFmpeg est introuvable. Installez FFmpeg pour exporter des clips.")
    source, destination = Path(source), Path(destination)
    if not source.is_file():
        raise FileNotFoundError(f"Vidéo source introuvable : {source}")
    if video_format not in EXPORT_FORMATS:
        raise ValueError("Format d’export non pris en charge.")
    if quality not in EXPORT_QUALITIES:
        raise ValueError("Profil de qualité non pris en charge.")
    if orientation not in EXPORT_ORIENTATIONS:
        raise ValueError("Orientation d’export non prise en charge.")
    extension = EXPORT_FORMATS[video_format]["extension"]
    if destination.suffix.lower() != extension:
        raise ValueError(f"Le fichier de sortie doit avoir l’extension {extension}.")
    existing_destination = None
    if destination.exists():
        if not overwrite:
            raise FileExistsError(destination)
        stat = destination.stat()
        existing_destination = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns)
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=f".{destination.stem}.", suffix=f".partial{extension}", dir=destination.parent)
    os.close(fd)
    temporary = Path(name)
    duration_ms = clip.end_ms - clip.start_ms
    composition = composition or getattr(clip, f"{orientation}_composition", None)
    explicit_layers = tuple(getattr(clip, "layer_order", ()))
    legacy_subtitles = bool(subtitles)
    subtitle_is_relative = not legacy_subtitles
    subtitles = tuple(subtitles) or tuple(getattr(clip, "subtitles", ()))
    layered = bool(explicit_layers and not legacy_subtitles and subtitles and getattr(clip, "overlays", ()))
    command = _build_export_command(ffmpeg, source, clip, temporary, video_format, quality,
                                    orientation, composition, layered=layered)
    subtitle_file = None
    subtitle_files = []
    if subtitles:
        subtitle_fd, subtitle_name = tempfile.mkstemp(
            prefix=f".{destination.stem}.", suffix=".ass", dir=destination.parent
        )
        os.close(subtitle_fd)
        subtitle_file = Path(subtitle_name)
        profile = EXPORT_QUALITIES[quality]
        subtitle_resolution = (profile["width"], profile["height"])
        if orientation == "landscape":
            subtitle_resolution = subtitle_resolution[::-1]
        if getattr(clip, "dual_region", False) and not getattr(clip, "video_views", ()):
            subtitle_resolution = (subtitle_resolution[0], subtitle_resolution[1])
        _write_clip_ass(clip, subtitles, subtitle_file, relative=subtitle_is_relative,
                        resolution=subtitle_resolution, composition=composition,
                        font_family=getattr(clip, "subtitle_font_family", "DejaVu Sans"))
        if subtitle_file.read_text(encoding="utf-8").strip():
            escaped = str(subtitle_file).replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'").replace(",", "\\,")
            from app.utils.custom_fonts import custom_font_directory
            fonts_dir = custom_font_directory()
            escaped_fonts_dir = str(fonts_dir).replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'").replace(",", "\\,")
            font_option = f":fontsdir='{escaped_fonts_dir}'"
            filter_index = command.index("-filter_complex") + 1
            filter_graph = command[filter_index]
            if layered:
                for row_index, (kind, item_index) in enumerate(clip.layer_order):
                    if kind != "subtitle":
                        continue
                    layer_index = len(clip.layer_order) - row_index - 1
                    subtitle = subtitles[item_index]
                    subtitle_fd, subtitle_name = tempfile.mkstemp(
                        prefix=f".{destination.stem}.layer{layer_index}.", suffix=".ass",
                        dir=destination.parent,
                    )
                    os.close(subtitle_fd)
                    layered_subtitle = Path(subtitle_name)
                    subtitle_files.append(layered_subtitle)
                    _write_clip_ass(clip, (subtitle,), layered_subtitle,
                                    relative=subtitle_is_relative, resolution=subtitle_resolution,
                                    composition=composition, font_family=clip.subtitle_font_family,
                                    layer_order=(("subtitle", 0),))
                    escaped_layer = str(layered_subtitle).replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'").replace(",", "\\,")
                    original_index = len(clip.layer_order) - layer_index - 1
                    previous = "layer_base" if layer_index == 0 else f"layer_{layer_index - 1}"
                    filter_graph = filter_graph.replace(
                        f";[{previous}]null[layer_{layer_index}]",
                        f";[{previous}]subtitles=filename='{escaped_layer}'{font_option}[layer_{layer_index}]",
                    )
            else:
                filter_graph = filter_graph.replace("[vout]", "[caption_input]")
                filter_graph += f";[caption_input]subtitles=filename='{escaped}'{font_option}[vout]"
            command[filter_index] = filter_graph
    process = None
    try:
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   text=True, encoding="utf-8", errors="replace", bufsize=1)
        errors = []
        for line in process.stdout:
            if cancel_event is not None and cancel_event.is_set():
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                raise InterruptedError("Export annulé.")
            line = line.strip()
            if line.startswith("out_time_ms=") and progress_callback:
                try:
                    elapsed_ms = int(line.partition("=")[2]) // 1000
                    progress_callback(min(99, elapsed_ms * 100 // duration_ms))
                except ValueError:
                    pass
            elif line and "=" not in line:
                errors.append(line)
                errors = errors[-30:]
        if cancel_event is not None and cancel_event.is_set():
            raise InterruptedError("Export annulé.")
        if process.wait():
            raise RuntimeError("\n".join(errors) or "FFmpeg n'a pas pu exporter ce clip.")
        if not temporary.is_file() or not temporary.stat().st_size:
            raise RuntimeError("FFmpeg n'a produit aucun fichier vidéo.")
        if existing_destination is not None:
            current_stat = destination.stat()
            current_destination = (current_stat.st_dev, current_stat.st_ino,
                                  current_stat.st_size, current_stat.st_mtime_ns)
            if current_destination != existing_destination:
                raise FileExistsError(f"La destination a changé pendant l’export : {destination}")
            # Remplacer atomiquement l'ancien export une fois le nouvel encodage terminé.
            os.replace(temporary, destination)
        else:
            # Certains volumes Windows (dont des disques réseau/FAT) refusent os.link.
            # Créer exclusivement la sortie évite d'écraser un fichier apparu entre-temps.
            with temporary.open("rb") as source_file:
                destination_file = destination.open("xb")
                try:
                    with destination_file:
                        shutil.copyfileobj(source_file, destination_file)
                except Exception:
                    destination.unlink(missing_ok=True)
                    raise
        if progress_callback:
            progress_callback(100)
        return destination
    finally:
        if process is not None and process.poll() is None:
            process.kill()
            process.wait()
        if process is not None and process.stdout is not None:
            process.stdout.close()
        temporary.unlink(missing_ok=True)
        if subtitle_file is not None:
            subtitle_file.unlink(missing_ok=True)
        for layered_subtitle in subtitle_files:
            layered_subtitle.unlink(missing_ok=True)


class VideoExportWorker(threading.Thread):
    """Exporte plusieurs clips en séquence, avec progression et annulation."""

    def __init__(self, source, clips, output_directory, filenames, progress_callback, subtitles=(),
                 video_format="mp4_h264", quality="1080p", orientation="portrait", overwrite=()):
        super().__init__(daemon=True)
        self.source = source
        self.clips = tuple(clips)
        self.output_directory = Path(output_directory)
        if video_format not in EXPORT_FORMATS or quality not in EXPORT_QUALITIES:
            raise ValueError("Format ou profil de qualité non pris en charge.")
        if orientation not in EXPORT_ORIENTATIONS:
            raise ValueError("Orientation d’export non prise en charge.")
        self.video_format, self.quality, self.orientation = video_format, quality, orientation
        self.filenames = validate_output_names(filenames, video_format)
        self.overwrite = frozenset(overwrite)
        if not self.overwrite.issubset(self.filenames):
            raise ValueError("Les fichiers à remplacer doivent faire partie des sorties sélectionnées.")
        self.subtitles = tuple(subtitles)
        if len(self.clips) != len(self.filenames):
            raise ValueError("Il faut un nom de fichier pour chaque clip.")
        self.progress_callback = progress_callback
        self.cancel_event = threading.Event()
        self.exported, self.error, self.cancelled = [], None, False

    def cancel(self):
        self.cancel_event.set()

    def run(self):
        try:
            for index, (clip, filename) in enumerate(zip(self.clips, self.filenames)):
                if self.cancel_event.is_set():
                    self.cancelled = True
                    break

                def report(percent, item=index, name=filename):
                    overall = (item * 100 + percent) // len(self.clips)
                    self.progress_callback(overall, item + 1, len(self.clips), name)

                path = self.output_directory / filename
                self.exported.append(export_clip(self.source, clip, path, report, self.cancel_event,
                                                 self.subtitles, self.video_format, self.quality,
                                                 self.orientation, overwrite=filename in self.overwrite))
            self.cancelled = self.cancelled or self.cancel_event.is_set()
        except InterruptedError:
            self.cancelled = True
        except Exception as error:
            self.error = error
