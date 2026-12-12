# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""The change layer: what changed between two revisions, unit by unit and page by page (M4).

revcite stores no text, only each unit's locator and content hash. :func:`myers` aligns the two
revisions' hash sequences (Myers, 1986: "An O(ND) difference algorithm and its variations"), so
a paragraph inserted on page 2 shows as one added unit, not as every later unit changed.

What is not aligned is paired in two steps. First, a removed unit and an added unit with the same
content hash count as *moved*. Then, when the host supplies the texts, the most similar remaining
pairs count as *changed* if at least half of their words are the same (:data:`MIN_SIMILARITY`),
wherever they sit; without texts, a removed and an added unit in the same place and on the same page
count as changed. The rest is *removed* or *added*. Each changed pair with texts also gets a
word-level diff, computed with the same algorithm.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Hashable, Sequence
from dataclasses import dataclass, replace
from typing import TypeVar

from revcite.units import Locator

__all__ = [
    "Diff",
    "PageChange",
    "TextEdit",
    "TextSource",
    "UnitChange",
    "UnitRef",
    "diff_units",
    "myers",
    "opcodes",
    "text_diff",
    "with_summary",
]

T = TypeVar("T", bound=Hashable)

MIN_SIMILARITY = 0.5
"""Share of characters two texts must have in common for a unit to count as changed."""

MAX_EDIT_DISTANCE = 4_000
"""Beyond this many edits the middle of the sequences is reported as replaced, not aligned."""


def myers(a: Sequence[T], b: Sequence[T]) -> list[tuple[str, int, int]]:
    """A shortest edit script from ``a`` to ``b``: ``("equal", i, j)``, ``("delete", i, -1)``,
    ``("insert", -1, j)`` steps, in order.

    Common prefixes and suffixes are matched first. Within the rest, the greedy forward search
    of Myers (1986) finds a minimal script; past :data:`MAX_EDIT_DISTANCE` edits the rest is
    reported as deleted and inserted.
    """
    start = 0
    while start < len(a) and start < len(b) and a[start] == b[start]:
        start += 1
    end_a, end_b = len(a), len(b)
    while end_a > start and end_b > start and a[end_a - 1] == b[end_b - 1]:
        end_a -= 1
        end_b -= 1
    script = [("equal", i, i) for i in range(start)]
    script += _middle(a[start:end_a], b[start:end_b], start)
    shift = len(b) - len(a)
    script += [("equal", i, i + shift) for i in range(end_a, len(a))]
    return script


def _middle(a: Sequence[T], b: Sequence[T], offset: int) -> list[tuple[str, int, int]]:
    n, m = len(a), len(b)
    if n == 0 or m == 0:
        return [("delete", offset + i, -1) for i in range(n)] + [
            ("insert", -1, offset + j) for j in range(m)
        ]
    limit = min(n + m, MAX_EDIT_DISTANCE)
    best: dict[int, int] = {1: 0}
    trace: list[dict[int, int]] = []
    for d in range(limit + 1):
        trace.append(dict(best))
        for k in range(-d, d + 1, 2):
            if k == -d or (k != d and best.get(k - 1, -1) < best.get(k + 1, -1)):
                x = best.get(k + 1, 0)
            else:
                x = best.get(k - 1, 0) + 1
            y = x - k
            while x < n and y < m and a[x] == b[y]:
                x += 1
                y += 1
            best[k] = x
            if x >= n and y >= m:
                return _backtrack(trace, a, b, offset)
    return [("delete", offset + i, -1) for i in range(n)] + [
        ("insert", -1, offset + j) for j in range(m)
    ]


def _backtrack(
    trace: list[dict[int, int]], a: Sequence[T], b: Sequence[T], offset: int
) -> list[tuple[str, int, int]]:
    x, y = len(a), len(b)
    steps: list[tuple[str, int, int]] = []
    for d in range(len(trace) - 1, -1, -1):
        best = trace[d]
        k = x - y
        down = k == -d or (k != d and best.get(k - 1, -1) < best.get(k + 1, -1))
        prev_k = k + 1 if down else k - 1
        prev_x = best.get(prev_k, 0)
        prev_y = prev_x - prev_k
        while x > prev_x and y > prev_y:
            x -= 1
            y -= 1
            steps.append(("equal", offset + x, offset + y))
        if d > 0:
            if x == prev_x:
                y -= 1
                steps.append(("insert", -1, offset + y))
            else:
                x -= 1
                steps.append(("delete", offset + x, -1))
    steps.reverse()
    return steps


def opcodes(a: Sequence[T], b: Sequence[T]) -> list[tuple[str, int, int, int, int]]:
    """The edit script grouped into runs: ``(tag, a_start, a_end, b_start, b_end)`` with tags
    ``equal``, ``delete``, ``insert`` and ``replace`` (a deletion next to an insertion)."""
    runs: list[tuple[str, int, int, int, int]] = []
    i = j = 0
    pending_a: list[int] = []
    pending_b: list[int] = []

    def flush() -> None:
        if not pending_a and not pending_b:
            return
        tag = "replace" if pending_a and pending_b else ("delete" if pending_a else "insert")
        a0 = pending_a[0] if pending_a else i
        b0 = pending_b[0] if pending_b else j
        runs.append((tag, a0, a0 + len(pending_a), b0, b0 + len(pending_b)))
        pending_a.clear()
        pending_b.clear()

    for op, ai, bj in myers(a, b):
        if op == "equal":
            flush()
            if runs and runs[-1][0] == "equal" and runs[-1][2] == ai:
                tag, a0, _, b0, _ = runs[-1]
                runs[-1] = (tag, a0, ai + 1, b0, bj + 1)
            else:
                runs.append(("equal", ai, ai + 1, bj, bj + 1))
            i, j = ai + 1, bj + 1
        elif op == "delete":
            pending_a.append(ai)
        else:
            pending_b.append(bj)
    flush()
    return runs


@dataclass(frozen=True, slots=True)
class TextEdit:
    """A run of words that is unchanged, inserted or deleted."""

    op: str
    """``equal``, ``insert`` or ``delete``."""
    text: str


_TOKENS = re.compile(r"\S+|\s+")


def text_diff(old: str, new: str) -> tuple[TextEdit, ...]:
    """A word-level diff that keeps whitespace, so the runs join back into both texts."""
    a, b = _TOKENS.findall(old), _TOKENS.findall(new)
    edits: list[TextEdit] = []
    for op, i, j in myers(a, b):
        token = a[i] if op != "insert" else b[j]
        if edits and edits[-1].op == op:
            edits[-1] = TextEdit(op, edits[-1].text + token)
        else:
            edits.append(TextEdit(op, token))
    return tuple(edits)


@dataclass(frozen=True, slots=True)
class UnitRef:
    """One unit of a revision, as revcite recorded it."""

    unit_id: str
    locator: Locator
    unit_hash: str | None

    def to_dict(self, *, ids: bool = True) -> dict[str, object]:
        """A JSON-friendly dict; ``ids=False`` leaves out the point id."""
        data: dict[str, object] = {"locator": self.locator.to_dict(), "unit_hash": self.unit_hash}
        if ids:
            data["unit_id"] = self.unit_id
        return data


@dataclass(frozen=True, slots=True)
class UnitChange:
    """What happened to one unit between the two revisions."""

    kind: str
    """``unchanged``, ``changed``, ``moved``, ``added`` or ``removed``."""
    old: UnitRef | None
    new: UnitRef | None
    text: tuple[TextEdit, ...] | None = None
    """Word-level diff of a changed unit, when the host supplied both texts."""

    def to_dict(self, *, ids: bool = True) -> dict[str, object]:
        """A JSON-friendly dict."""
        return {
            "kind": self.kind,
            "old": None if self.old is None else self.old.to_dict(ids=ids),
            "new": None if self.new is None else self.new.to_dict(ids=ids),
            "text": None
            if self.text is None
            else [{"op": edit.op, "text": edit.text} for edit in self.text],
        }


@dataclass(frozen=True, slots=True)
class PageChange:
    """Whether a page changed between the two revisions."""

    page: int
    kind: str
    """``unchanged``, ``changed``, ``added`` or ``removed``."""


@dataclass(frozen=True, slots=True)
class Diff:
    """The changes from revision ``old_seq`` to revision ``new_seq`` of one document."""

    namespace: str
    doc_id: str
    old_seq: int
    new_seq: int
    old_label: str | None
    new_label: str | None
    store: str
    units: tuple[UnitChange, ...]
    pages: tuple[PageChange, ...]
    summary: str | None = None
    """Set by the host's summarizer callback, if one was given."""

    @property
    def changes(self) -> tuple[UnitChange, ...]:
        """The units that are not unchanged."""
        return tuple(change for change in self.units if change.kind != "unchanged")

    @property
    def counts(self) -> dict[str, int]:
        """How many units are unchanged, changed, moved, added and removed."""
        counts = dict.fromkeys(("unchanged", "changed", "moved", "added", "removed"), 0)
        for change in self.units:
            counts[change.kind] += 1
        return counts

    def to_dict(self, *, ids: bool = True) -> dict[str, object]:
        """A JSON-friendly dict; ``ids=False`` leaves out point ids (stable across registries)."""
        return {
            "namespace": self.namespace,
            "doc_id": self.doc_id,
            "old": {"seq": self.old_seq, "label": self.old_label},
            "new": {"seq": self.new_seq, "label": self.new_label},
            "store": self.store,
            "counts": self.counts,
            "pages": [{"page": page.page, "kind": page.kind} for page in self.pages],
            "units": [change.to_dict(ids=ids) for change in self.units],
            "summary": self.summary,
        }


TextSource = Callable[[int, Locator], str | None]
"""The host's texts: ``text(seq, locator)`` returns a unit's text, or ``None``."""


MAX_PAIRING = 10_000
"""Above this many removed-by-added candidate pairs, changed units are paired within blocks."""


def diff_units(
    old: Sequence[UnitRef],
    new: Sequence[UnitRef],
    *,
    old_seq: int,
    new_seq: int,
    text: TextSource | None = None,
) -> tuple[tuple[UnitChange, ...], tuple[PageChange, ...]]:
    """Align two revisions' units by content hash; pair the rest as moved, changed, added,
    removed."""
    old_units = sorted(old, key=lambda unit: _order(unit.locator))
    new_units = sorted(new, key=lambda unit: _order(unit.locator))
    a = [unit.unit_hash or f"\0{unit.unit_id}" for unit in old_units]
    b = [unit.unit_hash or f"\0{unit.unit_id}" for unit in new_units]
    runs = opcodes(a, b)
    # 1. Moves: a unit removed in one place and added unchanged in another.
    moved = _moved_pairs(runs, old_units, new_units)
    taken = {id(pair[1]) for pair in moved.values()}
    # 2. Changed units: the most similar remaining pairs, across the whole revision.
    removed = [u for tag, a0, a1, _, _ in runs if tag != "equal" for u in old_units[a0:a1]]
    added = [u for tag, _, _, b0, b1 in runs if tag != "equal" for u in new_units[b0:b1]]
    removed = [unit for unit in removed if id(unit) not in moved]
    added = [unit for unit in added if id(unit) not in taken]
    paired = _changed_pairs(runs, old_units, new_units, removed, added, old_seq, new_seq, text)
    taken |= {id(pair[1]) for pair in paired.values()}
    # 3. Everything in reading order.
    changes: list[UnitChange] = []
    for tag, a0, a1, b0, b1 in runs:
        if tag == "equal":
            changes += [
                UnitChange("unchanged", old_units[i], new_units[b0 + i - a0]) for i in range(a0, a1)
            ]
            continue
        for unit in old_units[a0:a1]:
            if id(unit) in moved:
                changes.append(UnitChange("moved", *moved[id(unit)]))
            elif id(unit) in paired:
                before, after, edits = paired[id(unit)]
                changes.append(UnitChange("changed", before, after, edits))
            else:
                changes.append(UnitChange("removed", unit, None))
        changes += [
            UnitChange("added", None, unit) for unit in new_units[b0:b1] if id(unit) not in taken
        ]
    return tuple(changes), _pages(old_units, new_units, changes)


def _changed_pairs(
    runs: Sequence[tuple[str, int, int, int, int]],
    old_units: Sequence[UnitRef],
    new_units: Sequence[UnitRef],
    removed: Sequence[UnitRef],
    added: Sequence[UnitRef],
    old_seq: int,
    new_seq: int,
    text: TextSource | None,
) -> dict[int, tuple[UnitRef, UnitRef, tuple[TextEdit, ...] | None]]:
    """``id(old unit) -> (old, new, word diff)`` for the units that count as changed."""
    pairs: dict[int, tuple[UnitRef, UnitRef, tuple[TextEdit, ...] | None]] = {}
    if text is not None and len(removed) * len(added) <= MAX_PAIRING:
        old_texts = {id(unit): text(old_seq, unit.locator) for unit in removed}
        new_texts = {id(unit): text(new_seq, unit.locator) for unit in added}
        candidates = []
        for i, before in enumerate(removed):
            for j, after in enumerate(added):
                old_text, new_text = old_texts[id(before)], new_texts[id(after)]
                if old_text is None or new_text is None:
                    continue
                edits = text_diff(old_text, new_text)
                score = _similarity(edits, old_text, new_text)
                if score >= MIN_SIMILARITY:
                    candidates.append((-score, i, j, edits))
        used: set[int] = set()
        for _, i, j, edits in sorted(candidates, key=lambda item: item[:3]):
            if id(removed[i]) not in pairs and j not in used:
                pairs[id(removed[i])] = (removed[i], added[j], edits)
                used.add(j)
        return pairs
    # Without texts (or for very large changes): within each block, by position, same page only.
    free_old = {id(unit) for unit in removed}
    free_new = {id(unit) for unit in added}
    for tag, a0, a1, b0, b1 in runs:
        if tag != "replace":
            continue
        olds = [unit for unit in old_units[a0:a1] if id(unit) in free_old]
        news = [unit for unit in new_units[b0:b1] if id(unit) in free_new]
        for before, after in zip(olds, news, strict=False):
            if before.locator.page == after.locator.page:
                words: tuple[TextEdit, ...] | None = None
                if text is not None:
                    old_text, new_text = text(old_seq, before.locator), text(new_seq, after.locator)
                    if old_text is not None and new_text is not None:
                        words = text_diff(old_text, new_text)
                pairs[id(before)] = (before, after, words)
    return pairs


def _moved_pairs(
    runs: Sequence[tuple[str, int, int, int, int]],
    old_units: Sequence[UnitRef],
    new_units: Sequence[UnitRef],
) -> dict[int, tuple[UnitRef, UnitRef]]:
    """Removed and added units with the same content hash: ``id(old unit) -> (old, new)``."""
    added: dict[str, list[UnitRef]] = {}
    for tag, _, _, b0, b1 in runs:
        if tag != "equal":
            for unit in new_units[b0:b1]:
                if unit.unit_hash:
                    added.setdefault(unit.unit_hash, []).append(unit)
    pairs: dict[int, tuple[UnitRef, UnitRef]] = {}
    for tag, a0, a1, _, _ in runs:
        if tag == "equal":
            continue
        for unit in old_units[a0:a1]:
            candidates = added.get(unit.unit_hash or "")
            if candidates:
                pairs[id(unit)] = (unit, candidates.pop(0))
    return pairs


def _similarity(edits: Sequence[TextEdit], old: str, new: str) -> float:
    """Share of the longer text's word characters that both texts have in common.

    Whitespace does not count, so two templated sentences about different facts ("R-02: The ...
    shall be ... .") are not taken for one changed sentence.
    """
    longest = max(len("".join(old.split())), len("".join(new.split())))
    if not longest:
        return 1.0
    common = sum(len("".join(edit.text.split())) for edit in edits if edit.op == "equal")
    return common / longest


def _order(locator: Locator) -> tuple[int, int, str, int, str]:
    return (
        locator.page if locator.page is not None else 0,
        locator.chunk if locator.chunk is not None else -1,
        locator.sheet or "",
        locator.rows[0] if locator.rows is not None else -1,
        locator.canonical(),
    )


def _pages(
    old: Sequence[UnitRef], new: Sequence[UnitRef], changes: Sequence[UnitChange]
) -> tuple[PageChange, ...]:
    old_pages = {unit.locator.page for unit in old if unit.locator.page is not None}
    new_pages = {unit.locator.page for unit in new if unit.locator.page is not None}
    touched = {
        unit.locator.page
        for change in changes
        if change.kind != "unchanged"
        for unit in (change.old, change.new)
        if unit is not None and unit.locator.page is not None
    }
    result = []
    for page in sorted(old_pages | new_pages):
        if page not in new_pages:
            kind = "removed"
        elif page not in old_pages:
            kind = "added"
        else:
            kind = "changed" if page in touched else "unchanged"
        result.append(PageChange(page, kind))
    return tuple(result)


def with_summary(diff: Diff, summarize: Callable[[Diff], str | None] | None) -> Diff:
    """Attach the host's summary of the changes, if a summarizer was given."""
    return diff if summarize is None else replace(diff, summary=summarize(diff))
