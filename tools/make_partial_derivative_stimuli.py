"""Generate the partial derivative tasks (stimuli/partial_derivatives/*).

    uv run python tools/make_partial_derivative_stimuli.py

12 learning tasks (each derivative with each sign once), 12 transfer tasks with
inverted or rotated axes, 12 in polar coordinates, and an instruction page for each.
The settings (times, thresholds) are in stimuli/partial_derivatives_*.yaml.

All fields are linear in their coordinates, so every derivative has the same
sign everywhere. check() makes sure of that, and that the usual mix-ups lead to
a different answer than the correct one:

* taking the wrong direction or the wrong component, or (if the answer is not zero) both.
  Exception: zero tasks with rotated axes only cover the wrong direction
* ignoring the drawn axes (transfer): reading x as "right" and y as "up"

Arrows are centred on their grid point. The images are transparent, because
the highlighted row or column is drawn behind the arrows.

Rerunning overwrites the stimulus.yaml files too: edit the tables or templates below.
"""

from __future__ import annotations

import math
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QGuiApplication, QImage, QPainter, QPen  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from make_divergence_stimuli import BLACK, BLUE, arrow  # noqa: E402

W, H = 1920, 1080
OUT = Path(__file__).resolve().parents[1] / "stimuli" / "partial_derivatives"
N, STEP = 8, 100  # grid points per side, spacing in px (about 2.4 deg on a 24" screen at 65 cm)
CX, CY = 830, 610  # centre of the plot
FIELD = (410, 190, 1250, 1030)  # AOI around the plot: x0, y0, x1, y1
POLAR_O = (440, 1000)  # origin of the polar fields, lower left corner of the plot
RINGS = [240 + 110 * k for k in range(6)]
ANGLES = [15 * m for m in range(7)]
GREY = QColor("#5B6B7F")
MIN_CHANGE = 30  # px the asked component must change across the plot, to be visible

SIGNS = {1: "positive", 0: "zero", -1: "negative"}
SHORT = {1: "pos", 0: "zero", -1: "neg"}
CARTESIAN = ("dFx_dx", "dFx_dy", "dFy_dx", "dFy_dy")
POLAR = ("dFr_dr", "dFr_dphi", "dFphi_dr", "dFphi_dphi")
LABEL = {"dFx_dx": "∂_xF_x", "dFx_dy": "∂_yF_x", "dFy_dx": "∂_xF_y", "dFy_dy": "∂_yF_y",
         "dFr_dr": "∂_rF_r", "dFr_dphi": "∂_φF_r", "dFphi_dr": "∂_rF_φ", "dFphi_dphi": "∂_φF_φ"}

# Screen directions (right, up) of the x and y axis
AXES = {
    "standard": ((1, 0), (0, 1)),
    "x_inverted": ((-1, 0), (0, 1)),
    "y_inverted": ((1, 0), (0, -1)),
    "rotated_left": ((0, 1), (-1, 0)),
    "rotated_right": ((0, -1), (1, 0)),
}


@dataclass(frozen=True)
class Item:
    asked: str
    sign: int
    others: dict  # non-zero slopes of the other derivatives, px per grid step
    offset: tuple[float, float]  # the two components in the middle of the plot, px
    axes: str = "standard"

    @property
    def polar(self) -> bool:
        return self.asked in POLAR

    def slope(self, name: str) -> float:
        return 7 * self.sign if name == self.asked else self.others.get(name, 0)

    def components(self, a: float, b: float) -> tuple[float, float]:
        """Field components at (a, b), the grid steps from the middle along x and y (or r and phi)."""
        n = POLAR if self.polar else CARTESIAN
        return (self.offset[0] + self.slope(n[0]) * a + self.slope(n[1]) * b,
                self.offset[1] + self.slope(n[2]) * a + self.slope(n[3]) * b)

    def on_screen(self, u: float, v: float) -> tuple[float, float]:
        """Cartesian: the arrow (right, up) at u steps right of and v steps above the middle."""
        ex, ey = AXES[self.axes]
        fx, fy = self.components(u * ex[0] + v * ex[1], u * ey[0] + v * ey[1])
        return fx * ex[0] + fy * ey[0], fx * ex[1] + fy * ey[1]


# In about half of the tasks the sign of the component itself differs from the sign of its change.
LEARNING = [
    Item("dFx_dx", 1, {"dFy_dx": -6}, (-32, 0)),
    Item("dFx_dx", 0, {"dFx_dy": 6, "dFy_dx": -6}, (30, 0)),
    Item("dFx_dx", -1, {"dFy_dy": 6}, (32, 0)),
    Item("dFx_dy", 1, {"dFx_dx": -6}, (32, 25)),
    Item("dFx_dy", 0, {"dFx_dx": 6, "dFy_dy": -6}, (-30, 0)),
    Item("dFx_dy", -1, {"dFy_dx": 6}, (32, 0)),
    Item("dFy_dx", 1, {"dFx_dy": -6}, (0, -32)),
    Item("dFy_dx", 0, {"dFy_dy": 6, "dFx_dx": -6}, (0, 30)),
    Item("dFy_dx", -1, {"dFx_dx": 6}, (0, 32)),
    Item("dFy_dy", 1, {"dFy_dx": -6}, (25, 32)),
    Item("dFy_dy", 0, {"dFy_dx": 6, "dFx_dy": -6}, (0, -30)),
    Item("dFy_dy", -1, {"dFx_dy": 6}, (0, 32)),
]
# Shown in this order. Inverting one axis changes only the mixed derivatives, so the others use rotated axes.
TRANSFER_AXES = [
    Item("dFx_dy", 1, {"dFx_dx": -6}, (-30, 20), "x_inverted"),
    Item("dFx_dx", -1, {"dFy_dy": 6}, (30, 0), "rotated_right"),
    Item("dFy_dx", 0, {"dFx_dy": -6, "dFy_dy": 6}, (0, 30), "rotated_left"),
    Item("dFy_dy", 1, {"dFx_dx": -6}, (0, -30), "rotated_right"),
    Item("dFy_dx", -1, {"dFy_dy": 6}, (20, 30), "x_inverted"),
    Item("dFx_dx", 0, {"dFy_dy": 6, "dFx_dy": -6}, (-30, 0), "rotated_left"),
    Item("dFx_dy", -1, {"dFy_dx": 6}, (30, 0), "y_inverted"),
    Item("dFy_dy", -1, {"dFx_dx": 6}, (0, 30), "rotated_left"),
    Item("dFy_dx", 1, {"dFx_dx": -6}, (0, -30), "y_inverted"),
    Item("dFx_dy", 0, {"dFy_dx": 6, "dFx_dx": -6}, (30, 0), "rotated_right"),
    Item("dFx_dx", 1, {"dFy_dy": -6}, (30, 0), "rotated_left"),
    Item("dFy_dy", 0, {"dFx_dx": -6, "dFy_dx": 6}, (0, -30), "rotated_right"),
]
TRANSFER_POLAR = [
    Item("dFr_dr", -1, {"dFphi_dphi": 4}, (26, 0)),
    Item("dFphi_dr", 1, {"dFr_dphi": -4}, (0, 26)),
    Item("dFr_dphi", 0, {"dFr_dr": 4, "dFphi_dphi": -4}, (28, 0)),
    Item("dFphi_dphi", -1, {"dFphi_dr": 4}, (8, 30)),
    Item("dFr_dr", 0, {"dFr_dphi": 4, "dFphi_dr": -4}, (-28, 0)),
    Item("dFphi_dphi", 1, {"dFr_dr": -4}, (18, -26)),
    Item("dFr_dphi", 1, {"dFphi_dphi": -4}, (-26, 0)),
    Item("dFphi_dr", 0, {"dFphi_dphi": 4, "dFr_dr": -4}, (0, 28)),
    Item("dFr_dphi", -1, {"dFr_dr": 4}, (32, 8)),
    Item("dFr_dr", 1, {"dFphi_dr": -4}, (-26, 14)),
    Item("dFphi_dphi", 0, {"dFphi_dr": -4, "dFr_dphi": 4}, (0, -28)),
    Item("dFphi_dr", -1, {"dFr_dphi": 4}, (0, 26)),
]

INTROS = {
    "intro_learning": ("Partielle Ableitungen in Vektorfeldern", [
        "Sie sehen nacheinander 12 Vektorfelder, jedes für kurze Zeit.",
        "Über jedem Feld steht eine partielle Ableitung, zum Beispiel ∂_xF_y:",
        "Wie ändert sich die y-Komponente des Feldes, wenn man in x-Richtung geht?",
        "",
        "Entscheiden Sie, ob die Ableitung negativ, null oder positiv ist.",
        "Antworten Sie erst, wenn das Feld ausgeblendet ist: Taste 1, 2 oder 3,",
        "dann mit der Leertaste bestätigen.",
        "",
        "Sie erfahren nicht, ob Ihre Antwort richtig war."]),
    "intro_axes": ("Neue Aufgaben: andere Achsen", [
        "Die Aufgaben bleiben gleich, aber die Achsen sind jetzt gedreht oder umgekehrt.",
        "",
        "Achten Sie bei jedem Feld auf das Achsenkreuz unten links:",
        "Es zeigt, in welche Richtung x und y zunehmen.",
        "Auch die Komponenten F_x und F_y beziehen sich auf diese Achsen."]),
    "intro_polar": ("Neue Aufgaben: Polarkoordinaten", [
        "Jetzt geht es um Ableitungen nach r und φ, zum Beispiel ∂_φF_r:",
        "Wie ändert sich die radiale Komponente, wenn man in φ-Richtung geht?",
        "",
        "r ist der Abstand vom Ursprung O, φ der Winkel gegen den Uhrzeigersinn.",
        "F_r ist die Komponente vom Ursprung weg (in Richtung e_r),",
        "F_φ die Komponente senkrecht dazu (in Richtung e_φ)."]),
}

INTRO_YAML = """\
# Instruction page. Generated by tools/make_partial_derivative_stimuli.py (edit the text there and rerun).

id: pd_{name}
image: page.png
advance: key
"""

ITEM_YAML = """\
# {title}: {sign}. {remark}
# Generated by tools/make_partial_derivative_stimuli.py (image and this file).
# Coordinates are normalized to the image (0..1, origin top-left).

id: {id}
image: field.png      # transparent background: the highlight is drawn behind the arrows

task:                 # adds the fixation cross before and the answer screen after the field
  quantity: {quantity}
  correct: {sign}

aois:
  - id: field
    rect: {field}
    color: "#0072B2"

metrics:
  - id: comparisons
    type: axis_saccades   # counts saccades along the axis of the derivative
    aoi: field
    axis: {axis}
{extra}"""

HINT_YAML = """\

# Highlights one {line}. When it appears and for how long: defaults.gaze_trigger in the session file.
hints:
  - id: cue
    highlight: {rect}
    trigger: {{metric: comparisons}}
"""


# -- checks ------------------------------------------------------------------


def sign(x: float) -> int:
    return 0 if abs(x) < 1e-9 else (1 if x > 0 else -1)


def grid(item: Item) -> list[tuple[float, float]]:
    if item.polar:
        return [(k - 2.5, m - 3) for k in range(len(RINGS)) for m in range(len(ANGLES))]
    half = (N - 1) / 2
    return [(i - half, j - half) for i in range(N) for j in range(N)]


def signs(item: Item) -> dict[str, int]:
    """The sign of each derivative from differences between neighbouring arrows; fails if it is not uniform."""
    names, out = (POLAR if item.polar else CARTESIAN), {}
    for k, name in enumerate(names):
        comp, var = divmod(k, 2)
        found = set()
        for a, b in grid(item):
            nxt = item.components(a + 1, b) if var == 0 else item.components(a, b + 1)
            found.add(sign(nxt[comp] - item.components(a, b)[comp]))
        assert len(found) == 1, f"{item}: sign of {name} is not the same everywhere"
        out[name] = found.pop()
    return out


def naive_sign(item: Item) -> int:
    """The answer of someone who ignores the drawn axes and takes x as right, y as up."""
    comp, var = divmod(CARTESIAN.index(item.asked), 2)
    a, b = item.on_screen(0, 0), item.on_screen(*((1, 0) if var == 0 else (0, 1)))
    return sign(b[comp] - a[comp])


def check(item: Item) -> None:
    s = signs(item)
    assert s[item.asked] == item.sign, item
    names = POLAR if item.polar else CARTESIAN
    comp, var = divmod(names.index(item.asked), 2)
    wrong_direction, wrong_component = names[2 * comp + 1 - var], names[2 * (1 - comp) + var]
    if item.sign:
        mixups = [n for n in names if n != item.asked]
    else:  # not both at once, otherwise all three others would have to be non-zero
        mixups = [wrong_direction] + ([wrong_component] if item.axes == "standard" else [])
    for n in mixups:
        assert s[n] != item.sign, f"{item}: confusing it with {n} gives the same answer"
    if item.axes != "standard":
        assert naive_sign(item) != item.sign, f"{item}: solvable while ignoring the axes"
    steps = (len(RINGS) if item.asked.endswith("dr") else len(ANGLES)) if item.polar else N
    assert item.sign == 0 or 7 * (steps - 1) >= MIN_CHANGE, item


def check_sets() -> None:
    for items, names in ((LEARNING, CARTESIAN), (TRANSFER_AXES, CARTESIAN), (TRANSFER_POLAR, POLAR)):
        assert sorted((i.asked, i.sign) for i in items) == sorted((n, s) for n in names for s in (-1, 0, 1))
        for i in items:
            check(i)


def saccade_axis(item: Item) -> str:
    """The direction on screen in which the asked derivative has to be compared."""
    if item.polar:
        return "radial" if item.asked.endswith("dr") else "azimuthal"
    ex, ey = AXES[item.axes]
    return "horizontal" if (ex if item.asked.endswith("dx") else ey)[0] else "vertical"


# -- drawing -----------------------------------------------------------------


def font(size: float, italic: bool = False, bold: bool = False) -> QFont:
    f = QFont("DejaVu Sans")
    f.setPixelSize(round(size))
    f.setItalic(italic)
    f.setBold(bold)
    return f


def draw_text(p: QPainter, x: float, base: float, text: str, size: float = 34, color: QColor = BLACK) -> float:
    """Text with subscripts, written like F_x. Returns the x position after it."""
    p.setPen(color)
    for part in re.split(r"([∂Fe]_[xyrφ])", text):
        pieces = [(part, font(size), 0.0)]
        if re.fullmatch(r"[∂Fe]_[xyrφ]", part):
            pieces = [(part[0], font(size, italic=part[0] != "∂"), 0.0), (part[2], font(size * 0.68, italic=True), size * 0.2)]
        for s, f, drop in pieces:
            p.setFont(f)
            p.drawText(QPointF(x, base + drop), s)
            x += QFontMetricsF(f).horizontalAdvance(s)
        x += 0.04 * size if len(pieces) == 2 else 0
    return x


def centred_arrow(p: QPainter, x: float, y: float, fx: float, fy: float) -> None:
    length = math.hypot(fx, fy)
    if length < 3:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(BLUE)
        p.drawEllipse(QPointF(x, y), 3, 3)
        return
    arrow(p, x - fx / 2, y + fy / 2, fx, fy, BLUE, 3.0, min(15.0, 0.6 * length))


def draw_axes(p: QPainter, axes: str) -> None:
    ex, ey = AXES[axes]
    ox, oy = 235 - 65 * (ex[0] + ey[0]), 870 + 65 * (ex[1] + ey[1])
    for (dx, dy), name in ((ex, "x"), (ey, "y")):
        arrow(p, ox, oy, 130 * dx, 130 * dy, BLACK, 3, 14)
        p.setPen(BLACK)
        p.setFont(font(34, italic=True))
        p.drawText(QRectF(ox + 155 * dx - 25, oy - 155 * dy - 25, 50, 50), int(Qt.AlignmentFlag.AlignCenter), name)


def draw_polar_axes(p: QPainter) -> None:
    """Sketch of r, phi and the unit vectors, plus the origin in the plot."""
    ox, oy, a, r = 110, 980, math.radians(40), 165
    p.setPen(QPen(GREY, 2, Qt.PenStyle.DashLine))
    p.drawLine(QPointF(ox, oy), QPointF(ox + 190, oy))
    x, y = ox + r * math.cos(a), oy - r * math.sin(a)
    p.setPen(QPen(BLACK, 3))
    p.drawLine(QPointF(ox, oy), QPointF(x, y))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawArc(QRectF(ox - 75, oy - 75, 150, 150), 0, round(40 * 16))
    arrow(p, x, y, 75 * math.cos(a), 75 * math.sin(a), BLACK, 3, 14)
    arrow(p, x, y, -75 * math.sin(a), 75 * math.cos(a), BLACK, 3, 14)
    draw_text(p, ox + 48, oy - 78, "r", 30)
    draw_text(p, ox + 84, oy - 18, "φ", 30)
    draw_text(p, x + 62, y - 50, "e_r", 30)
    draw_text(p, x - 92, y - 62, "e_φ", 30)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(BLACK)
    p.drawEllipse(QPointF(ox, oy), 5, 5)
    p.drawEllipse(QPointF(*POLAR_O), 6, 6)
    draw_text(p, ox - 40, oy + 12, "O", 28)
    draw_text(p, POLAR_O[0] - 12, POLAR_O[1] + 42, "O", 28)


def new_image() -> tuple[QImage, QPainter]:
    img = QImage(W, H, QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    return img, p


def draw_item(item: Item) -> QImage:
    img, p = new_image()
    draw_text(p, 100, 100, f"Ist {LABEL[item.asked]} in diesem Vektorfeld negativ, null oder positiv?", 38)
    if item.polar:
        for k, r in enumerate(RINGS):
            for m, deg in enumerate(ANGLES):
                fr, fphi = item.components(k - 2.5, m - 3)
                c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
                centred_arrow(p, POLAR_O[0] + r * c, POLAR_O[1] - r * s, fr * c - fphi * s, fr * s + fphi * c)
        draw_polar_axes(p)
    else:
        for u, v in grid(item):
            centred_arrow(p, CX + u * STEP, CY - v * STEP, *item.on_screen(u, v))
        draw_axes(p, item.axes)
    p.end()
    return img


def draw_intro(title: str, lines: list[str]) -> QImage:
    img, p = new_image()
    p.setPen(BLACK)
    draw_text(p, 220, 230, title, 54)
    for k, line in enumerate(lines):
        draw_text(p, 220, 350 + 58 * k, line, 36)
    draw_text(p, 220, 960, "Weiter mit der Leertaste", 30, GREY)
    p.end()
    return img


# -- output ------------------------------------------------------------------


def norm(x0: float, y0: float, x1: float, y1: float) -> str:
    return f"[{x0 / W:.4f}, {y0 / H:.4f}, {(x1 - x0) / W:.4f}, {(y1 - y0) / H:.4f}]"


def cue_line(item: Item) -> int:
    """Row (from below) or column to highlight: 2 to 5, i.e. never at the edge. Each sign gets each of the
    four positions once, so the position says nothing about the answer."""
    return 2 + (CARTESIAN.index(item.asked) + item.sign + 1) % 4


def cue_yaml(item: Item) -> str:
    offset = (cue_line(item) - (N - 1) / 2) * STEP
    half = N * STEP / 2
    if saccade_axis(item) == "horizontal":
        rect = (CX - half, CY - offset - STEP / 2, CX + half, CY - offset + STEP / 2)
    else:
        rect = (CX + offset - STEP / 2, CY - half, CX + offset + STEP / 2, CY + half)
    return HINT_YAML.format(line="row" if saccade_axis(item) == "horizontal" else "column", rect=norm(*rect))


def write(name: str, img: QImage, file: str, yaml: str) -> None:
    folder = OUT / name
    folder.mkdir(parents=True, exist_ok=True)
    if not img.save(str(folder / file), "PNG"):
        raise OSError(f"Could not write {folder / file}")
    (folder / "stimulus.yaml").write_text(yaml, encoding="utf-8")


def item_name(prefix: str, item: Item) -> str:
    return f"{prefix}_{item.asked}_{SHORT[item.sign]}"


def main() -> int:
    _app = QGuiApplication(sys.argv)  # noqa: F841 (needed for fonts)
    check_sets()
    for name, (title, lines) in INTROS.items():
        write(name, draw_intro(title, lines), "page.png", INTRO_YAML.format(name=name))
    for prefix, items in (("learn", LEARNING), ("axes", TRANSFER_AXES), ("polar", TRANSFER_POLAR)):
        for item in items:
            extra = cue_yaml(item) if prefix == "learn" else ""
            if item.polar:
                extra = f"    center: [{POLAR_O[0] / W:.4f}, {POLAR_O[1] / H:.4f}]\n"
            name = item_name(prefix, item)
            write(name, draw_item(item), "field.png", ITEM_YAML.format(
                title=LABEL[item.asked].replace("_", ""), sign=SIGNS[item.sign],
                remark="Polar coordinates." if item.polar else f"Axes: {item.axes}.",
                id=f"pd_{name}", quantity=item.asked, field=norm(*FIELD), axis=saccade_axis(item), extra=extra))
            print(f"  - partial_derivatives/{name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
