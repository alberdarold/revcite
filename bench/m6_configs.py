# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Detector settings of the M6 systems, frozen from the calibration split (PREREGISTRATION-M6).

D4 uses revcite's defaults (``DetectorConfig()``), which hold the calibrated values. D2 and D3
are the same detector with layers switched off.
"""

from __future__ import annotations

from dataclasses import replace

from m6_systems import MODEL

from revcite import DetectorConfig

D4 = DetectorConfig()
D3 = replace(D4, use_vectors=False)
D2 = replace(D4, use_vectors=False, use_identifiers=False, use_source_id=False)
CONFIGS = {"D2": D2, "D3": D3, "D4": D4}

assert D4.embedding_model == MODEL, "the defaults must be calibrated for the bench embedder"
