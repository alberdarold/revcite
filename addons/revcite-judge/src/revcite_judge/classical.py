# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""J2: classical judges trained on the stored evidence (needs the ``[classical]`` extra).

- :class:`LogisticJudge` (J2a): logistic regression, the supervised form of the Fellegi-Sunter
  record-linkage model; interpretable, and saved as plain JSON.
- :class:`BoostedJudge` (J2b): gradient-boosted trees on the same features, the strongest cheap
  classical baseline in entity-matching comparisons.

Both read only :func:`revcite_judge.features.vectorize` columns: no text, no model download.
They learn from labelled examples: reviewers' decisions (:meth:`fit_labels`, from
``Registry.link_labels()``) or ``(features, is_revision)`` pairs from a benchmark (:meth:`fit`).

Verdicts need thresholds. By default a judge only orders the queue (``dont-know`` for every link);
``revision_at`` and ``different_at`` turn scores into verdicts, and are meant to be set from a
calibration run, not guessed.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from typing import Any

from revcite import LinkLabel
from revcite.judging import PairView, Suggestion, Verdict
from revcite_judge.features import FEATURE_NAMES, vectorize

__all__ = ["BoostedJudge", "LogisticJudge", "labelled"]


def labelled(labels: Sequence[LinkLabel]) -> list[tuple[Mapping[str, object], bool]]:
    """Training pairs from reviewers' decisions: ``confirm`` is a revision; ``reject`` and
    ``undo`` (an automatic or confirmed link found wrong) are not. ``reopen`` says neither: it only
    takes back a decider's "different", so it is left out."""
    return [
        (label.features, label.decision == "confirm")
        for label in labels
        if label.decision != "reopen"
    ]


class _Classical:
    kind = ""

    def __init__(
        self,
        *,
        revision_at: float | None = None,
        different_at: float | None = None,
        seed: int = 0,
    ) -> None:
        if revision_at is not None and different_at is not None and different_at >= revision_at:
            raise ValueError("different_at must be below revision_at")
        self.revision_at = revision_at
        self.different_at = different_at
        self.seed = seed
        self._model: Any = None
        self.version = "unfitted"

    @property
    def name(self) -> str:
        return f"{self.kind}@{self.version}"

    def _make(self) -> Any:
        raise NotImplementedError

    def fit(self, examples: Sequence[tuple[Mapping[str, object], bool]]) -> None:
        """Fit on ``(features, is_revision)`` pairs. Needs both classes."""
        targets = [bool(y) for _, y in examples]
        if len(set(targets)) < 2:
            raise ValueError("training needs both revisions and non-revisions")
        rows = [vectorize(f) for f, _ in examples]
        model = self._make()
        model.fit(rows, [int(y) for y in targets])
        self._model = model
        self.version = f"n{len(rows)}-p{sum(targets)}-s{self.seed}"

    def fit_labels(self, labels: Sequence[LinkLabel]) -> None:
        """Fit on reviewers' decisions (see :func:`labelled`)."""
        self.fit(labelled(labels))

    def probabilities(self, features: Sequence[Mapping[str, object]]) -> list[float]:
        """The probability that each link joins two revisions of one document."""
        if self._model is None:
            raise ValueError("fit the judge first")
        if not features:
            return []
        proba = self._model.predict_proba([vectorize(f) for f in features])
        return [float(row[1]) for row in proba]

    def _verdict(self, p: float) -> Verdict:
        if self.revision_at is not None and p >= self.revision_at:
            return "likely-revision"
        if self.different_at is not None and p <= self.different_at:
            return "likely-different"
        return "dont-know"

    def judge(self, views: Sequence[PairView]) -> list[Suggestion]:
        probs = self.probabilities([v.features for v in views])
        return [
            Suggestion(v.link_id, self._verdict(p), p, f"{self.kind} p={p:.2f}", self.name)
            for v, p in zip(views, probs, strict=True)
        ]


class LogisticJudge(_Classical):
    """J2a: standardised logistic regression on the evidence columns."""

    kind = "j2a-logistic"

    def _make(self) -> Any:
        from sklearn.linear_model import LogisticRegression
        from sklearn.pipeline import make_pipeline
        from sklearn.preprocessing import StandardScaler

        return make_pipeline(
            StandardScaler(), LogisticRegression(max_iter=2000, random_state=self.seed)
        )

    def weights(self) -> dict[str, float]:
        """Each column's weight on the standardised scale (positive: more like a revision)."""
        if self._model is None:
            raise ValueError("fit the judge first")
        coef = self._model[-1].coef_[0]
        return {name: float(w) for name, w in zip(FEATURE_NAMES, coef, strict=True)}

    def to_json(self) -> str:
        """The fitted model as JSON (no pickle), with its thresholds."""
        if self._model is None:
            raise ValueError("fit the judge first")
        scaler, model = self._model[0], self._model[-1]
        return json.dumps(
            {
                "kind": self.kind,
                "version": self.version,
                "columns": list(FEATURE_NAMES),
                "mean": [float(x) for x in scaler.mean_],
                "scale": [float(x) for x in scaler.scale_],
                "coef": [float(x) for x in model.coef_[0]],
                "intercept": float(model.intercept_[0]),
                "revision_at": self.revision_at,
                "different_at": self.different_at,
            }
        )

    @classmethod
    def from_json(cls, text: str) -> SavedLogistic:
        """Load a model saved by :meth:`to_json`. Needs no scikit-learn."""
        return SavedLogistic(json.loads(text))


class SavedLogistic(_Classical):
    """A logistic judge loaded from JSON: pure Python, no scikit-learn needed to run it."""

    kind = LogisticJudge.kind

    def __init__(self, data: Mapping[str, Any]) -> None:
        if data.get("kind") != self.kind or list(data.get("columns", ())) != list(FEATURE_NAMES):
            raise ValueError("not a logistic judge for these feature columns")
        super().__init__(revision_at=data["revision_at"], different_at=data["different_at"])
        self.version = str(data["version"])
        self._mean = [float(x) for x in data["mean"]]
        self._scale = [float(x) or 1.0 for x in data["scale"]]
        self._coef = [float(x) for x in data["coef"]]
        self._intercept = float(data["intercept"])
        self._model = self

    def probabilities(self, features: Sequence[Mapping[str, object]]) -> list[float]:
        out = []
        for f in features:
            z = self._intercept + sum(
                c * (x - m) / s
                for c, x, m, s in zip(
                    self._coef, vectorize(f), self._mean, self._scale, strict=True
                )
            )
            out.append(1.0 / (1.0 + math.exp(-z)) if z >= 0 else math.exp(z) / (1.0 + math.exp(z)))
        return out


class BoostedJudge(_Classical):
    """J2b: histogram gradient-boosted trees on the evidence columns."""

    kind = "j2b-boosted"

    def _make(self) -> Any:
        from sklearn.ensemble import HistGradientBoostingClassifier

        return HistGradientBoostingClassifier(random_state=self.seed)
