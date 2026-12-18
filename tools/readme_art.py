# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Draw the README's pictures, each in a light and a dark version.

Usage: ``uv run python tools/readme_art.py`` (writes the files) or ``--check`` (exits 1 if stale).
Only system fonts are used, because an SVG shown as an image cannot load others. The timeline
tells the story of ``examples/versioned_qa.py``: when that story changes, change it here too.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from html import escape
from pathlib import Path

TARGET = Path(__file__).resolve().parent.parent / "docs" / "assets" / "readme"
WIDTH = 1200
SANS = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif"
MONO = "ui-monospace, SFMono-Regular, Menlo, Consolas, 'Liberation Mono', monospace"
TEAL, AMBER, CREAM, NAVY = "#36b7a5", "#ffbf46", "#fff4de", "#1f214f"


@dataclass(frozen=True)
class Theme:
    name: str
    ground: str
    card: str
    line: str
    ink: str
    quiet: str
    accent: str


LIGHT = Theme("light", "#fffaf0", "#ffffff", "#ddd5c3", NAVY, "#5b5d7e", "#127a6c")
DARK = Theme("dark", "#16183b", "#1f214f", "#3b3e74", CREAM, "#b4b6d3", "#4fd0bd")


def text(
    x: float,
    y: float,
    words: str,
    fill: str,
    size: int = 18,
    *,
    weight: int = 400,
    anchor: str = "start",
    font: str = SANS,
    spacing: float = 0,
) -> str:
    return (
        f'<text x="{x:g}" y="{y:g}" fill="{fill}" font-family="{font}" font-size="{size}" '
        f'font-weight="{weight}" text-anchor="{anchor}" letter-spacing="{spacing:g}">'
        f"{escape(words)}</text>"
    )


def box(
    x: float, y: float, w: float, h: float, fill: str, stroke: str = "none", r: float = 12
) -> str:
    return (
        f'<rect x="{x:g}" y="{y:g}" width="{w:g}" height="{h:g}" rx="{r:g}" fill="{fill}" '
        f'stroke="{stroke}" stroke-width="1.5"/>'
    )


def line(x1: float, y1: float, x2: float, y2: float, stroke: str, dash: str = "") -> str:
    return (
        f'<line x1="{x1:g}" y1="{y1:g}" x2="{x2:g}" y2="{y2:g}" stroke="{stroke}" '
        f'stroke-width="2" stroke-dasharray="{dash}"/>'
    )


def picture(theme: Theme, height: int, title: str, *parts: str) -> str:
    ground = box(1, 1, WIDTH - 2, height - 2, theme.ground, theme.line, 20)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {height}" role="img">\n'
        f"<title>{escape(title)}</title>\n" + "\n".join((ground, *parts)) + "\n</svg>\n"
    )


def owl(x: float, y: float, scale: float) -> str:
    """The logo's owl (``docs/assets/revcite-logo.png``), drawn in the logo's 512 px square."""
    return f"""<g transform="translate({x:g} {y:g}) scale({scale:g})">
<g stroke="{TEAL}" stroke-width="18" stroke-linecap="round">
<path d="M278 380V434M336 372V434M226 434H408"/></g>
<path fill="{TEAL}" d="M186 188C182 120 226 94 299 94C372 94 413 124 412 180C411 206 405 226 394 242
C401 258 404 274 404 292C404 350 360 394 290 394C266 394 244 392 224 388C204 404 182 422 160 424
C145 425 139 414 142 402L172 296C160 254 164 214 186 188Z"/>
<path fill="{CREAM}" d="M186 262C256 258 312 296 314 354C288 348 262 350 244 364
C230 354 214 356 204 372C192 368 180 378 174 392C172 350 194 306 186 262Z"/>
<circle cx="262" cy="180" r="31" fill="{AMBER}"/><circle cx="346" cy="180" r="31" fill="{AMBER}"/>
<circle cx="267" cy="182" r="15" fill="{NAVY}"/><circle cx="341" cy="182" r="15" fill="{NAVY}"/>
<path fill="{CREAM}" d="M290 204H318L304 232Z"/>
<path fill="{CREAM}" d="M304 174C288 150 262 138 224 149C212 152 210 136 220 132C256 118
288 126 304 148C320 126 352 118 388 132C398 136 396 152 384 149C346 138 320 150 304 174Z"/>
<g stroke="{CREAM}" stroke-width="11" stroke-linecap="round">
<path d="M344 268V292M372 290V314M344 318V342"/></g>
</g>"""


def hero(theme: Theme) -> str:
    middle = WIDTH / 2
    return picture(
        theme,
        430,
        "revcite: version control for the documents behind your RAG",
        owl(middle - 73, 6, 0.285),
        text(
            middle,
            178,
            "DOCUMENT REVISIONS FOR RAG",
            theme.accent,
            17,
            weight=600,
            anchor="middle",
            font=MONO,
            spacing=3,
        ),
        text(
            middle,
            250,
            "Version control for the documents",
            theme.ink,
            54,
            weight=700,
            anchor="middle",
        ),
        text(middle, 322, "behind your RAG.", theme.accent, 54, weight=700, anchor="middle"),
        text(
            middle,
            376,
            "Keep every revision straight in your vector store, and check any citation later.",
            theme.quiet,
            23,
            anchor="middle",
        ),
    )


STEPS = (
    ("01", "Register", "New document, or a", "revision of an old one?"),
    ("02", "Switch", "Old out, new in, at one", "instant. Safe in a crash."),
    ("03", "Filter", "Only what is in force:", "now, or as of a date."),
    ("04", "Cite", "Pin each source. Check", "later if it still holds."),
)


def how(theme: Theme) -> str:
    parts = [text(48, 56, "YOUR PIPELINE", theme.quiet, 15, weight=600, font=MONO, spacing=2)]
    for row, name in enumerate(("Parse", "Chunk", "Embed")):
        parts.append(box(48, 82 + row * 62, 150, 46, theme.card, theme.line, 10))
        parts.append(text(123, 111 + row * 62, name, theme.ink, 18, weight=600, anchor="middle"))
    parts.append(text(266, 56, "REVCITE", theme.accent, 15, weight=600, font=MONO, spacing=2))
    parts.append(line(198, 167, 266, 167, TEAL))
    for column, (number, name, first, second) in enumerate(STEPS):
        x = 266 + column * 226
        if column:
            parts.append(line(x - 18, 167, x, 167, TEAL))
        parts.append(box(x, 82, 208, 170, theme.card, theme.line))
        parts.append(text(x + 18, 116, number, theme.accent, 15, weight=600, font=MONO))
        parts.append(text(x + 18, 156, name, theme.ink, 28, weight=700))
        parts.append(text(x + 18, 196, first, theme.quiet, 16))
        parts.append(text(x + 18, 220, second, theme.quiet, 16))
    parts.append(line(123, 252, 123, 296, TEAL, "2 6"))
    parts.append(line(370, 252, 370, 296, TEAL, "2 6"))
    parts.append(line(596, 252, 596, 296, TEAL, "2 6"))
    parts.append(line(822, 252, 822, 296, TEAL, "2 6"))
    parts.append(box(48, 296, 1104, 74, theme.card, TEAL))
    parts.append(text(72, 341, "Your vector store", theme.ink, 21, weight=700))
    parts.append(
        text(
            1128,
            341,
            "Your vectors stay yours. revcite adds a few fields to each point and returns filters.",
            theme.quiet,
            17,
            anchor="end",
        )
    )
    return picture(theme, 400, "How revcite works, in four steps", *parts)


LEFT, DAY = 216, 38  # where day 0 is, and the width of one day


def at(day: float) -> float:
    return LEFT + day * DAY


def timeline(theme: Theme) -> str:
    fills = {"A": (theme.line, theme.ink), "B": (AMBER, NAVY), "C": (TEAL, NAVY)}
    parts: list[str] = []
    for day in (0, 10, 17, 18, 20):
        parts.append(line(at(day), 112, at(day), 300, theme.line, "2 6"))
        shift = {17: -10, 18: 10}.get(day, 0)
        label = f"day {day}" if day not in {17, 18} else str(day)
        parts.append(text(at(day) + shift, 100, label, theme.quiet, 15, anchor="middle", font=MONO))
    parts.append(text(at(10), 48, "Rev.B is released", theme.ink, 17, weight=600, anchor="middle"))
    parts.append(text(at(10), 70, "for day 17", theme.quiet, 16, anchor="middle"))
    parts.append(text(at(20), 48, "Rev.C is released late", theme.ink, 17, weight=600))
    parts.append(text(at(20), 70, "and applies from day 18", theme.quiet, 16))
    lanes = (
        (130, "What applied", "as known today", (("A", 0, 17), ("B", 17, 18), ("C", 18, 24.6))),
        (
            222,
            "What was answered",
            "at that moment",
            (("A", 0, 17), ("B", 17, 20), ("C", 20, 24.6)),
        ),
    )
    torque = {"A": "Rev.A  12 Nm", "B": "B  14 Nm", "C": "Rev.C  15 Nm"}
    for y, name, note, spans in lanes:
        parts.append(text(36, y + 26, name, theme.ink, 17, weight=600))
        parts.append(text(36, y + 48, note, theme.quiet, 15))
        for revision, start, end in spans:
            fill, ink = fills[revision]
            parts.append(box(at(start) + 1, y, (end - start) * DAY - 2, 62, fill, r=6))
            words = "B" if end - start < 2 else torque[revision]
            middle = (at(start) + at(end)) / 2
            parts.append(text(middle, y + 38, words, ink, 18, weight=700, anchor="middle"))
    questions = (
        ("Asked on day 10", "12 Nm", "Rev.A. Rev.B is there, not yet in force."),
        ("What applied on day 19?", "15 Nm", "Rev.C, released late for day 18."),
        ("What did we say on day 19?", "14 Nm", "Rev.B. Rev.C was not known yet."),
    )
    for column, (question, answer, why) in enumerate(questions):
        x = 36 + column * 378
        parts.append(box(x, 326, 360, 124, theme.card, theme.line))
        parts.append(text(x + 20, 358, question, theme.quiet, 17))
        parts.append(text(x + 20, 399, answer, theme.accent, 32, weight=700))
        parts.append(text(x + 20, 430, why, theme.ink, 16))
    return picture(
        theme, 486, "Three questions about one torque value, three right answers", *parts
    )


def files() -> dict[Path, str]:
    drawings = (("hero", hero), ("how-it-works", how), ("timeline", timeline))
    return {
        TARGET / f"{name}-{theme.name}.svg": draw(theme)
        for name, draw in drawings
        for theme in (LIGHT, DARK)
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Draw the README's pictures.")
    parser.add_argument("--check", action="store_true", help="exit 1 if a file is stale")
    wanted = files()
    if parser.parse_args().check:
        stale = [
            path.name
            for path, svg in wanted.items()
            if not path.exists() or path.read_text(encoding="utf-8") != svg
        ]
        if stale:
            print(f"stale, run tools/readme_art.py: {', '.join(stale)}", file=sys.stderr)
        return int(bool(stale))
    TARGET.mkdir(parents=True, exist_ok=True)
    for path, svg in wanted.items():
        path.write_text(svg, encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
