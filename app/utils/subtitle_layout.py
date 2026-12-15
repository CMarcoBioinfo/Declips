"""Disposition de sous-titres commune à l’aperçu Qt et aux fichiers ASS."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QFontMetrics, QTextLayout, QTextOption


def layout_subtitle(text, font, width, max_height):
    """Renvoie le texte replié et la police réduite pour tenir dans la zone."""
    width = max(1, int(width))
    max_height = max(1, int(max_height))
    font = QFont(font)
    flags = (int(Qt.TextFlag.TextWordWrap) | int(Qt.TextFlag.TextWrapAnywhere) |
             int(Qt.AlignmentFlag.AlignHCenter) | int(Qt.AlignmentFlag.AlignTop))

    while True:
        wrapped_lines = []
        for paragraph in str(text).replace("\r\n", "\n").replace("\r", "\n").split("\n"):
            if not paragraph:
                wrapped_lines.append("")
                continue
            layout = QTextLayout(paragraph, font)
            option = QTextOption()
            option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
            layout.setTextOption(option)
            layout.beginLayout()
            while True:
                line = layout.createLine()
                if not line.isValid():
                    break
                line.setLineWidth(width)
                wrapped_lines.append(paragraph[line.textStart():line.textStart() + line.textLength()])
            layout.endLayout()

        rendered_text = "\n".join(wrapped_lines)
        bounds = QFontMetrics(font).boundingRect(0, 0, width, max_height, flags, rendered_text)
        if bounds.height() <= max_height or font.pixelSize() <= 1:
            return rendered_text, font.pixelSize(), bounds.height()
        font.setPixelSize(max(1, font.pixelSize() - 1))
