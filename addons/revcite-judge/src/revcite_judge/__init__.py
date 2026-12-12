# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Optional judges for revcite's review queue (ADR 0009). They suggest; they never link."""

from __future__ import annotations

from revcite_judge.baselines import LayerScore, QueueOrder
from revcite_judge.features import FEATURE_NAMES, vectorize

__version__ = "0.1.0.dev0"

__all__ = ["FEATURE_NAMES", "LayerScore", "QueueOrder", "__version__", "vectorize"]
