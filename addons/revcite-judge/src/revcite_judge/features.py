# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Turn a link's content-free evidence into a fixed numeric vector (J1, J2).

The input is a mapping with the names of :data:`revcite.judging.LINK_FEATURES`: a
:attr:`PairView.features <revcite.judging.PairView.features>` or a reviewer label's
``features``. Scores become numbers (a missing score is 0 with a "missing" flag), categories
become one-hot columns with a fixed list of values (anything else counts as ``other``). The
column list never depends on the data, so a model fitted on one corpus reads another.
"""

from __future__ import annotations

from collections.abc import Mapping

__all__ = ["FEATURE_NAMES", "SCORES", "score_value", "vectorize"]

SCORES: tuple[str, ...] = (
    "jaccard",
    "new_in_old",
    "old_in_new",
    "text_score",
    "coverage_new",
    "coverage_old",
    "vector_score",
)
_FLAGS: tuple[str, ...] = ("vector_calibrated", "same_name")
_CATEGORIES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("level", ("auto", "flag", "none")),
    ("rule", ("source_id", "identifier", "content")),
    ("source_id", ("agree", "absent")),
    ("doc_number", ("agree", "conflict", "absent")),
    ("revision", ("newer", "same", "older", "incomparable", "absent")),
    ("xmp", ("agree", "absent")),
)

FEATURE_NAMES: tuple[str, ...] = (
    *SCORES,
    *(f"{name}_missing" for name in SCORES),
    *_FLAGS,
    *(f"{name}={value}" for name, values in _CATEGORIES for value in (*values, "other")),
)
"""The columns of :func:`vectorize`, in order."""


def score_value(value: object) -> float | None:
    """A score clipped to [0, 1], or ``None`` when absent or not a number."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return min(max(float(value), 0.0), 1.0)


def vectorize(features: Mapping[str, object]) -> list[float]:
    """One row of :data:`FEATURE_NAMES` columns for one link."""
    scores = [score_value(features.get(name)) for name in SCORES]
    row = [0.0 if s is None else s for s in scores]
    row += [1.0 if s is None else 0.0 for s in scores]
    row += [1.0 if features.get(name) is True else 0.0 for name in _FLAGS]
    for name, values in _CATEGORIES:
        value = features.get(name)
        known = value if value in values else "other"
        row += [1.0 if known == v else 0.0 for v in (*values, "other")]
    return row
