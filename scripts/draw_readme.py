"""Draw the README figures: python3 scripts/draw_readme.py

Plain animated SVG in a light and a dark version, without dependencies.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

Theme = dict[str, Any]
Colors = tuple[str, str, str]
Point = Sequence[float]

OUT = Path(__file__).resolve().parents[1] / "docs" / "images"
FONT = "ui-sans-serif, system-ui, -apple-system, 'Segoe UI', Helvetica, Arial, sans-serif"

THEMES: dict[str, Theme] = {
    "light": {
        "sky": ("#cddcfa", "#f3f7ff"),
        "grid": "#b7c9ee",
        "surface": "#ffffff",
        "ink": "#14203a",
        "muted": "#4c5b78",
        "hairline": "#dfe4ec",
        "accent": "#257de0",
        "trace": "#94abd8",
        "tile": ("#ffffff", "#d5dff2", "#bccae6"),
        "off": ("#e6ecf7", "#c9d4e8", "#b3c0d8"),
    },
    "dark": {
        "sky": ("#111a30", "#0d1117"),
        "grid": "#1d2946",
        "surface": "#0d1117",
        "ink": "#f0f4ff",
        "muted": "#a3b1cc",
        "hairline": "#2a2f37",
        "accent": "#338ced",
        "trace": "#3d5a8f",
        "tile": ("#24335a", "#1a2646", "#131d37"),
        "off": ("#33425f", "#27334d", "#1e283f"),
    },
}
# top, front, side
BLUE = ("#7db4f7", "#338ced", "#1f62b0")
NAVY = ("#4a5f8c", "#33466e", "#243353")
WHITE = ("#ffffff", "#f3f6fc", "#c9d3e6")
GREEN = ("#7fe0a0", "#2fb85f", "#1f8a44")
ORANGE = ("#ffb38a", "#f47230", "#bb4f18")
VIOLET = ("#b3a2f7", "#7c5fe8", "#5a40bd")
RED = ("#ffb1ad", "#e5534b", "#b3352e")
PAPER_INK, PAPER_MUTED = "#1b2333", "#5c6880"


class Scene:
    """Boxes in a fixed parallel projection: x runs right, y towards the reader, z up."""

    def __init__(
        self,
        origin: tuple[float, float],
        x: tuple[float, float] = (46, 8),
        y: tuple[float, float] = (-26, 22),
        z: float = 44,
    ) -> None:
        self.origin, self.x, self.y, self.z = origin, x, y, z

    def at(self, x: float, y: float, z: float = 0.0) -> tuple[float, float]:
        ox, oy = self.origin
        return (
            round(ox + x * self.x[0] + y * self.y[0], 1),
            round(oy + x * self.x[1] + y * self.y[1] - z * self.z, 1),
        )

    def face(self, corners: Sequence[Point], fill: str, extra: str = "") -> str:
        points = " ".join("{},{}".format(*self.at(*c)) for c in corners)
        return f'<polygon points="{points}" fill="{fill}"{extra}/>'

    def box(self, x: Point, y: Point, z: Point, colors: Colors) -> str:
        (x0, x1), (y0, y1), (z0, z1) = x, y, z
        top, front, side = colors
        return (
            self.face([(x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)], top)
            + self.face([(x1, y0, z1), (x1, y1, z1), (x1, y1, z0), (x1, y0, z0)], side)
            + self.face([(x0, y1, z1), (x1, y1, z1), (x1, y1, z0), (x0, y1, z0)], front)
        )

    def write(
        self,
        x: float,
        y: float,
        z: float,
        words: str,
        size: float,
        fill: str,
        weight: int = 400,
        anchor: str = "start",
    ) -> str:
        """Text lying on a front face."""
        px, py = self.at(x, y, z)
        slope = round(self.x[1] / self.x[0], 3)
        return (
            f'<text transform="matrix(1 {slope} 0 1 {px} {py})" font-size="{size}" fill="{fill}" '
            f'font-weight="{weight}" text-anchor="{anchor}">{words}</text>'
        )

    def line(self, points: Sequence[Point], stroke: str, width: float = 2, extra: str = "") -> str:
        path = "M" + "L".join("{} {}".format(*self.at(*p)) for p in points)
        return (
            f'<path d="{path}" fill="none" stroke="{stroke}" stroke-width="{width}" '
            f'stroke-linejoin="round" stroke-linecap="round"{extra}/>'
        )

    def trace(self, points: Sequence[Point], color: str, light: str, delay: float = 0.0) -> str:
        """A line on the floor with a light running along it."""
        pulse = (
            f' class="pulse" style="animation-delay:-{delay}s" pathLength="100" '
            'stroke-dasharray="10 90"'
        )
        return self.line(points, color, 6) + self.line(points, light, 6, pulse)


def label(point: tuple[float, float], name: str, note: str, t: Theme) -> str:
    """Upright text over an object."""
    x, y = point
    return (
        f'<text x="{x}" y="{y}" font-size="22" font-weight="700" fill="{t["ink"]}" '
        f'text-anchor="middle">{name}</text>'
        f'<text x="{x}" y="{y + 22}" font-size="17" fill="{t["muted"]}" '
        f'text-anchor="middle">{note}</text>'
    )


def person(s: Scene, x: float, y: float, colors: Colors) -> str:
    """A figure made of a box and a ball."""
    px, py = s.at(x, y, 2.05)
    return (
        s.box((x - 0.42, x + 0.42), (y - 0.3, y + 0.3), (0, 1.5), colors)
        + f'<circle cx="{px}" cy="{py}" r="19" fill="#f2c6a0"/>'
        f'<path d="M{px - 19} {py}a19 19 0 0 1 38 0q-19 -12 -38 0" fill="#4b3326"/>'
    )


STYLE = (
    ".pulse{animation:pulse 3.2s linear infinite}"
    "@keyframes pulse{from{stroke-dashoffset:100}to{stroke-dashoffset:0}}"
    ".blink{animation:blink 2.4s ease-in-out infinite alternate}"
    "@keyframes blink{from{opacity:.3}to{opacity:1}}"
    ".hover{animation:hover 3s ease-in-out infinite alternate}"
    "@keyframes hover{from{transform:translateY(3px)}to{transform:translateY(-6px)}}"
)


def svg(width: float, height: int, words: str, body: str, style: str = "") -> str:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img" '
        f'aria-label="{words}" font-family="{FONT}"><style>{style}'
        "@media (prefers-reduced-motion:reduce){*{animation-play-state:paused!important}}"
        f"</style>\n{body}\n</svg>\n"
    )


def stage(t: Theme, s: Scene, height: int, parts: list[str], words: str, style: str = "") -> str:
    """A scene on a grid floor inside a rounded frame."""
    floor = []
    for i in range(-22, 23, 2):
        floor.append(s.line([(i, -13, -0.6), (i, 13, -0.6)], t["grid"], 1))
    for i in range(-13, 14, 2):
        floor.append(s.line([(-22, i, -0.6), (22, i, -0.6)], t["grid"], 1))
    body = [
        '<defs><linearGradient id="sky" x1="0" y1="0" x2="0" y2="1">'
        f'<stop stop-color="{t["sky"][0]}"/><stop offset="1" stop-color="{t["sky"][1]}"/>'
        f'</linearGradient><clipPath id="frame"><rect width="1200" height="{height}" rx="18"/>'
        "</clipPath></defs>",
        f'<g clip-path="url(#frame)"><rect width="1200" height="{height}" fill="url(#sky)"/>',
        *floor,
        *parts,
        "</g>",
    ]
    return svg(1200, height, words, "\n".join(body), STYLE + style)


def save(figures: dict[str, Callable[[Theme], str]]) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, draw in figures.items():
        for theme, colors in THEMES.items():
            (OUT / f"{name}-{theme}.svg").write_text(draw(colors), encoding="utf-8")


LOOP = 16  # seconds for one film frame to cross the belt
REACH = 13.5
GATES = [
    (-7.6, "CADENCE", "at most 2 a day", BLUE),
    (-2.6, "BUDGET", "spending limit", BLUE),
    (2.4, "VARIATION", "last 50 videos", BLUE),
    (7.4, "A PERSON", "watches every video", ORANGE),
]
# sky, hill, delay in seconds, gate that stops it, reason
FRAMES = [
    ("#27407a", "#1b2c57", -1.0, None, ""),
    ("#f0a15e", "#b7643a", -5.0, 2, "too similar"),
    ("#4fa3c7", "#2c6f58", -9.0, None, ""),
    ("#7a5bb0", "#46327a", -13.0, 3, "rejected"),
]


def film(s: Scene, sky: str, hill: str, index: int, delay: float) -> str:
    half, y = 1.05, 0.16
    parts = [s.box((-half, half), (-y, y), (0.12, 1.72), NAVY)]
    window = [(-0.88, y, 0.4), (0.88, y, 0.4), (0.88, y, 1.44), (-0.88, y, 1.44)]
    parts.append(s.face(window, sky))
    parts.append(
        s.face(
            [(-0.88, y, 0.4), (0.88, y, 0.4), (0.88, y, 0.62), (0.2, y, 0.95), (-0.88, y, 0.6)],
            hill,
        )
    )
    mx, my = s.at(0.5, y, 1.2)
    parts.append(f'<circle cx="{mx}" cy="{my}" r="7" fill="#fff3c9"/>')
    for z in (0.2, 1.52):
        for k in range(6):
            a = -0.9 + k * 0.32
            parts.append(
                s.face(
                    [(a, y, z), (a + 0.16, y, z), (a + 0.16, y, z + 0.12), (a, y, z + 0.12)],
                    "#c7d2e8",
                )
            )
    return f'<g class="film{index}" style="animation-delay:{delay}s">{"".join(parts)}</g>'


def tags(s: Scene) -> str:
    """Why a frame was stopped. Drawn last, so that no gate covers it."""
    parts = []
    for index, (_, _, delay, stopped, reason) in enumerate(FRAMES):
        if stopped is None:
            continue
        px, py = s.at(0, 1.3, -0.25)
        width = 24 + len(reason) * 10
        parts.append(
            f'<g class="film{index}" style="animation-delay:{delay}s"><g class="tag{index}" '
            f'style="animation-delay:{delay}s"><rect x="{px - width / 2}" y="{py - 16}" '
            f'width="{width}" height="31" rx="15" fill="{RED[1]}"/>'
            f'<text x="{px}" y="{py + 6}" font-size="17" font-weight="700" fill="#ffffff" '
            f'text-anchor="middle">{reason}</text></g></g>'
        )
    return "".join(parts)


def motion(s: Scene, index: int, stopped: int | None) -> str:
    def shift(x: float, y: float = 0.0, z: float = 0.0) -> str:
        dx = x * s.x[0] + y * s.y[0]
        dy = x * s.x[1] + y * s.y[1] - z * s.z
        return f"transform:translate({dx:.0f}px,{dy:.0f}px)"

    def looped(name: str, steps: str) -> str:
        return f".{name}{{animation:{name} {LOOP}s linear infinite}}@keyframes {name}{{{steps}}}"

    if stopped is None:
        steps = f"0%{{{shift(-REACH)};opacity:0}}5%,95%{{opacity:1}}"
        return looped(f"film{index}", f"{steps}100%{{{shift(REACH)};opacity:0}}")
    x = GATES[stopped][0] - 1.75
    when = round(100 * (x + REACH) / (2 * REACH), 1)
    steps = (
        f"0%{{{shift(-REACH)};opacity:0}}5%{{opacity:1}}{when}%{{{shift(x)};opacity:1}}"
        f"{when + 12}%{{{shift(x)};opacity:1}}{when + 19}%{{{shift(x, 3.6, -1.2)};opacity:0}}"
        f"100%{{{shift(x, 3.6, -1.2)};opacity:0}}"
    )
    tag = f"0%,{when}%{{opacity:0}}{when + 1.5}%,100%{{opacity:1}}"
    return looped(f"film{index}", steps) + looped(f"tag{index}", tag)


def hero(t: Theme) -> str:
    s = Scene((600, 325))
    belt = ("#46526b", "#2f394e", "#263044")
    parts = [s.box((-15, 15), (-1.3, 1.3), (-0.55, 0), belt)]
    parts += [s.line([(x, -1.3, 0), (x, 1.3, 0)], belt[2], 2) for x in range(-14, 15)]
    parts += [
        s.box((x - 0.22, x + 0.22), (-1.7, -1.35), (-0.6, 2.9), colors) for x, _, _, colors in GATES
    ]
    parts += [film(s, sky, hill, i, delay) for i, (sky, hill, delay, _, _) in enumerate(FRAMES)]
    for x, name, note, colors in GATES:
        parts.append(s.box((x - 0.22, x + 0.22), (1.35, 1.7), (-0.6, 2.9), colors))
        parts.append(s.box((x - 1.4, x + 1.4), (-1.75, 1.75), (2.9, 3.5), colors))
        parts.append(s.write(x, 1.75, 3.07, name, 18, "#ffffff", 800, "middle"))
        px, py = s.at(x, 0, 3.5)
        parts.append(
            f'<text x="{px}" y="{py - 56}" font-size="19" font-weight="600" fill="{t["ink"]}" '
            f'text-anchor="middle">{note}</text>'
        )
    parts.append(tags(s))
    parts.append(person(s, 9.6, 2.5, ORANGE))
    style = "".join(motion(s, i, frame[3]) for i, frame in enumerate(FRAMES))
    words = (
        "Film frames move along a belt through four gates: cadence, budget, variation and a "
        "person. "
        "One is stopped because it is too similar to earlier videos, one is rejected by the "
        "person, two get through."
    )
    return stage(t, s, 480, parts, words, style)


if __name__ == "__main__":
    save({"readme-hero": hero})
