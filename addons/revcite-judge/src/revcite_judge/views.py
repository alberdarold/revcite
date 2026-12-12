# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Bounded text excerpts for judges that read text (J3).

Documents run to hundreds of pages; a small model reads a few thousand tokens. :func:`excerpts`
keeps, for each side, the header (the first words, where document numbers and revision codes
live) and then the passages that differ between the two texts, until a word budget is used up.
:func:`text_view` adds them to revcite's :func:`~revcite.judging.pair_view`.
"""

from __future__ import annotations

import difflib
import re
from collections.abc import Callable

from revcite import Link, Registry
from revcite.judging import PairView, pair_view

__all__ = ["excerpts", "text_view"]

_PARAGRAPHS = re.compile(r"\n\s*\n|\f")


def _paragraphs(text: str) -> list[str]:
    return [" ".join(p.split()) for p in _PARAGRAPHS.split(text) if p.strip()]


def _take(parts: list[str], budget: int) -> tuple[str, ...]:
    out: list[str] = []
    for part in parts:
        words = part.split()
        if budget <= 0:
            break
        out.append(" ".join(words[:budget]))
        budget -= len(words)
    return tuple(out)


def excerpts(
    older: str, newer: str, *, header_words: int = 120, budget_words: int = 900
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Excerpts of both texts: the header, then the changed paragraphs, within the budget.

    ``budget_words`` bounds each side, header included. Unchanged paragraphs are left out; if
    nothing changed, only the headers come back.
    """
    if header_words < 0 or budget_words < header_words:
        raise ValueError("need 0 <= header_words <= budget_words")
    old_parts, new_parts = _paragraphs(older), _paragraphs(newer)
    matcher = difflib.SequenceMatcher(a=old_parts, b=new_parts, autojunk=False)
    old_changed: list[str] = []
    new_changed: list[str] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag != "equal":
            old_changed += old_parts[i1:i2]
            new_changed += new_parts[j1:j2]

    def side(text: str, changed: list[str]) -> tuple[str, ...]:
        header = " ".join(text.split()[:header_words])
        rest = _take(changed, budget_words - len(header.split()))
        return ((header,) if header else ()) + rest

    return side(older, old_changed), side(newer, new_changed)


def text_view(
    registry: Registry,
    text_of: Callable[[str, str], str],
    *,
    header_words: int = 120,
    budget_words: int = 900,
) -> Callable[[Link], PairView]:
    """A ``view`` for :func:`revcite.judging.rank_queue` that adds excerpts.

    ``text_of(namespace, doc_id)`` returns the text of a document's revision in force; the host
    supplies it, because revcite keeps no text.
    """

    def build(link: Link) -> PairView:
        view = pair_view(registry, link)
        old, new = excerpts(
            text_of(view.namespace, view.older.doc_id),
            text_of(view.namespace, view.newer.doc_id),
            header_words=header_words,
            budget_words=budget_words,
        )
        return view.with_excerpts(older=old, newer=new)

    return build
