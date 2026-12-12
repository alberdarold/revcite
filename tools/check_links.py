# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Check the links between the repository's own files, headings included. Needs no network.

Usage: ``uv run python tools/check_links.py`` (exits 1 if a link is broken). Links to other sites
are not checked. Links to this repository on GitHub are checked against the files here.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKIPPED = {".git", ".venv", "node_modules", "dist"}
HERE = re.compile(
    r"https://(?:github\.com/alberdarold/revcite/(?:blob|tree)"
    r"|raw\.githubusercontent\.com/alberdarold/revcite)/main/(.*)"
)
LINK = re.compile(r"\]\(([^)\s]+)\)|(?:href|src|srcset)=\"([^\"\s]+)\"")


def anchors(path: Path) -> set[str]:
    """The heading anchors of a Markdown file, as GitHub makes them."""
    found = set()
    for heading in re.findall(r"^#+ (.*)$", path.read_text(encoding="utf-8"), re.MULTILINE):
        words = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", heading)
        found.add(re.sub(r"[^\w\- ]", "", words).strip().lower().replace(" ", "-"))
    return found


def broken(path: Path, root: Path = ROOT) -> list[str]:
    """The links of one file that lead nowhere."""
    prose = re.sub(r"```.*?```", "", path.read_text(encoding="utf-8"), flags=re.DOTALL)
    wrong = []
    for match in LINK.finditer(prose):
        link = match.group(1) or match.group(2)
        own = HERE.fullmatch(link)
        if own is None and re.match(r"[a-z]+:", link):
            continue
        name, _, anchor = (own.group(1) if own else link).partition("#")
        target = path if not name else (root if own else path.parent) / name
        if not target.exists() or (
            anchor and target.suffix == ".md" and anchor not in anchors(target)
        ):
            wrong.append(link)
    return wrong


def main() -> int:
    files = [
        path
        for pattern in ("*.md", "llms.txt")
        for path in ROOT.rglob(pattern)
        if not SKIPPED.intersection(path.relative_to(ROOT).parts)
    ]
    wrong = [f"{path.relative_to(ROOT)}: {link}" for path in files for link in broken(path)]
    print("\n".join(wrong) or f"{len(files)} files, no broken link")
    return int(bool(wrong))


if __name__ == "__main__":
    sys.exit(main())
