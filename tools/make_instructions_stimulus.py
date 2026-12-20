"""Generate the instructions slide for the Medusa game (stimuli/instructions/instructions.png).

    uv run python tools/make_instructions_stimulus.py

The slide has the same size as the Medusa image (1672 x 941), so both are
scaled the same way on screen. Edit the texts below and rerun to change it.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter  # noqa: E402

W, H = 1672, 941
TITLE = "Medusa"
BODY = "Find Perseus and avoid Medusa's gaze!"
FOOTER = "Press SPACE to start."
OUT = Path(__file__).resolve().parents[1] / "stimuli" / "instructions" / "instructions.png"


def font(size: int, bold: bool = False) -> QFont:
    f = QFont("DejaVu Sans")
    f.setPixelSize(size)
    f.setBold(bold)
    return f


def main() -> int:
    _app = QGuiApplication(sys.argv)  # noqa: F841 (needed for fonts)
    img = QImage(W, H, QImage.Format.Format_RGB32)
    img.fill(QColor("#FFFFFF"))  # white, like the session background
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    centered = int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap)

    p.setPen(QColor("#1E7A46"))  # dark green, a nod to Medusa's eyes
    p.setFont(font(96, bold=True))
    p.drawText(QRectF(0, 200, W, 140), centered, TITLE)

    p.setPen(QColor("#1A1A1A"))
    p.setFont(font(52))
    p.drawText(QRectF(120, 400, W - 240, 160), centered, BODY)

    p.setPen(QColor("#666666"))
    p.setFont(font(34))
    p.drawText(QRectF(0, 720, W, 60), centered, FOOTER)
    p.end()

    OUT.parent.mkdir(parents=True, exist_ok=True)
    if not img.save(str(OUT), "PNG"):
        print(f"Could not write {OUT}", file=sys.stderr)
        return 1
    print(f"Wrote {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
