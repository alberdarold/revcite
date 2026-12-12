# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Judges that need no training and no model: J0 (today's order) and J1 (layer scores)."""

from __future__ import annotations

from collections.abc import Sequence

from revcite.judging import PairView, Suggestion
from revcite_judge.features import score_value

__all__ = ["LayerScore", "QueueOrder"]


class QueueOrder:
    """J0: the queue as a reviewer gets it today, oldest first. Suggests nothing.

    Every link gets the same score, and :func:`revcite.judging.rank_queue` keeps the queue's
    order for ties.
    """

    name = "j0-queue-order@1"

    def judge(self, views: Sequence[PairView]) -> list[Suggestion]:
        return [Suggestion(v.link_id, "dont-know", 0.5, "", self.name) for v in views]


class LayerScore:
    """J1: order by the best layer score revcite stored (text containment or vector coverage).

    Suggests nothing: the scores were calibrated for automatic links, not for verdicts.
    """

    name = "j1-layer-score@1"

    def judge(self, views: Sequence[PairView]) -> list[Suggestion]:
        out = []
        for v in views:
            scores = [score_value(v.features.get(n)) for n in ("text_score", "vector_score")]
            known = [s for s in scores if s is not None]
            best = max(known, default=0.0)
            reason = f"best layer score {best:.2f}" if known else "no layer score"
            out.append(Suggestion(v.link_id, "dont-know", best, reason, self.name))
        return out
