# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""J3: a local language model judges pending links (needs the ``[openvino]`` extra to run one).

The judge renders each :class:`~revcite.judging.PairView` into one fixed prompt (version
:data:`PROMPT_VERSION`), asks for one word (``REVISION``, ``DIFFERENT`` or ``UNSURE``), and turns
the answer and the model's confidence in it into a score:

- ``REVISION`` with confidence ``c``: score ``0.5 + 0.5 c``;
- ``DIFFERENT``: ``0.5 - 0.5 c``;
- ``UNSURE`` or anything else: ``0.5``.

As with the classical judges, verdicts come only from ``revision_at`` / ``different_at``, set
from a calibration run; by default the judge only orders the queue. The word the model said is
kept in the reason.

The model runs behind a :class:`Backend`: :class:`OpenVinoBackend` for OpenVINO GenAI on a CPU
or an Intel GPU, or any object with the same two methods (tests use a fake one).
"""

from __future__ import annotations

import math
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol

from revcite.judging import PairView, Suggestion, Verdict
from revcite_judge.features import score_value

__all__ = [
    "PROMPT_VERSION",
    "Backend",
    "Family",
    "Generation",
    "LocalModelJudge",
    "OpenVinoBackend",
    "parse_answer",
    "render_question",
]

PROMPT_VERSION = "p1"

Family = Literal["qwen", "gemma"]

_TEMPLATES: dict[str, str] = {
    # Qwen3.5 chat format with thinking switched off (an empty think block).
    "qwen": "<|im_start|>user\n{q}<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n",
    # Gemma 4 chat format; the tokenizer adds the start-of-text token.
    "gemma": "<|turn>user\n{q}<turn|>\n<|turn>model\n",
}

_INSTRUCTIONS = (
    "You check a document-control system. A new file arrived, and the system is unsure whether "
    "it is a later revision of an existing document or a different document (for example a "
    "sibling made from the same template, another part of a series, or an unrelated document "
    "with a similar title). Siblings can share most of their text and even a copied document "
    "number. A revision keeps the same subject and scope, and usually a newer revision code.\n\n"
    "Answer with exactly one word: REVISION if the new file is a later revision of the existing "
    "document, DIFFERENT if they are different documents, UNSURE if the evidence does not "
    "decide it."
)


@dataclass(frozen=True, slots=True)
class Generation:
    """What a backend returns for one prompt."""

    text: str
    confidence: float
    """Probability of the generated answer (1.0 if the backend cannot tell)."""
    prompt_tokens: int
    seconds: float


class Backend(Protocol):
    """A local model: one prompt in, a short answer out."""

    @property
    def model(self) -> str:
        """The model's name, copied into the judge's name."""
        ...

    def generate(self, prompt: str, *, max_new_tokens: int) -> Generation:
        """Greedy decoding of at most ``max_new_tokens`` tokens."""
        ...


def _side(label: str, side: Any) -> str:
    lines = [
        f"{label}:",
        f"- file: {side.doc_id}",
        f"- title: {side.title or 'unknown'}",
        f"- document number: {side.doc_number or 'none found'}",
        f"- revision label: {side.label or 'none'}",
    ]
    if side.excerpts:
        lines.append("- excerpts (header, then the passages that differ from the other file):")
        lines += [f"  > {passage}" for passage in side.excerpts]
    return "\n".join(lines)


def render_question(view: PairView) -> str:
    """The user message for one pending link (prompt version :data:`PROMPT_VERSION`)."""
    text = score_value(view.features.get("text_score"))
    vector = score_value(view.features.get("vector_score"))
    shown_text = "unknown" if text is None else f"{text:.2f}"
    shown_vector = "unknown" if vector is None else f"{vector:.2f}"
    evidence = [
        f"- document numbers: {view.features.get('doc_number') or 'absent'}",
        f"- revision codes, new against existing: {view.features.get('revision') or 'absent'}",
        f"- shared text (0 to 1): {shown_text}",
        f"- shared passages by meaning (0 to 1): {shown_vector}",
    ]
    if view.reasons:
        evidence.append(f"- why the system is unsure: {', '.join(view.reasons)}")
    return "\n\n".join(
        [
            _INSTRUCTIONS,
            _side("Existing document", view.older),
            _side("New file", view.newer),
            "What the system measured:\n" + "\n".join(evidence),
            "Answer:",
        ]
    )


def parse_answer(text: str) -> str:
    """``REVISION``, ``DIFFERENT`` or ``UNSURE`` from the model's output (``UNSURE`` if unclear)."""
    words = text.strip().upper().replace("*", " ").replace(".", " ").split()
    first = words[0] if words else ""
    for answer in ("REVISION", "DIFFERENT", "UNSURE"):
        if first.startswith(answer[:4]):
            return answer
    return "UNSURE"


class LocalModelJudge:
    """J3: a local language model as judge (see the module docstring)."""

    def __init__(
        self,
        backend: Backend,
        family: Family,
        *,
        revision_at: float | None = None,
        different_at: float | None = None,
        max_new_tokens: int = 4,
    ) -> None:
        if family not in _TEMPLATES:
            raise ValueError(f"unknown prompt family {family!r}")
        if revision_at is not None and different_at is not None and different_at >= revision_at:
            raise ValueError("different_at must be below revision_at")
        self.backend = backend
        self.family = family
        self.revision_at = revision_at
        self.different_at = different_at
        self.max_new_tokens = max_new_tokens
        self.last: list[Generation] = []
        """The backend's answers for the last batch, in input order (for timing)."""

    @property
    def name(self) -> str:
        return f"j3-{self.backend.model}@{PROMPT_VERSION}"

    def prompt(self, view: PairView) -> str:
        """The full prompt sent to the model for one view."""
        return _TEMPLATES[self.family].format(q=render_question(view))

    def _verdict(self, score: float) -> Verdict:
        if self.revision_at is not None and score >= self.revision_at:
            return "likely-revision"
        if self.different_at is not None and score <= self.different_at:
            return "likely-different"
        return "dont-know"

    def judge(self, views: Sequence[PairView]) -> list[Suggestion]:
        self.last = []
        out = []
        for view in views:
            generation = self.backend.generate(
                self.prompt(view), max_new_tokens=self.max_new_tokens
            )
            self.last.append(generation)
            answer = parse_answer(generation.text)
            c = min(max(generation.confidence, 0.0), 1.0)
            score = {"REVISION": 0.5 + 0.5 * c, "DIFFERENT": 0.5 - 0.5 * c}.get(answer, 0.5)
            reason = f"model said {answer} (confidence {c:.2f})"
            out.append(Suggestion(view.link_id, self._verdict(score), score, reason, self.name))
        return out


class OpenVinoBackend:
    """A model in OpenVINO IR format, run with OpenVINO GenAI (``pip install openvino-genai``).

    Vision-language checkpoints (Qwen3.5, Gemma 4) run through the VLM pipeline with text only.
    """

    def __init__(self, model_dir: str | Path, device: str = "GPU") -> None:
        import openvino_genai as ov_genai

        self.path = Path(model_dir)
        self.device = device
        started = time.perf_counter()
        self._pipe = ov_genai.VLMPipeline(str(self.path), device)
        self.load_seconds = time.perf_counter() - started
        self._config = ov_genai.GenerationConfig()
        self._config.do_sample = False
        # Without this the library reports a log-probability of 0.0 for every answer, which reads
        # as a confidence of 1.0.
        self._config.logprobs = 1
        if hasattr(self._config, "apply_chat_template"):
            self._config.apply_chat_template = False
        self._tokenizer = self._pipe.get_tokenizer()

    @property
    def model(self) -> str:
        return self.path.name

    def generate(self, prompt: str, *, max_new_tokens: int) -> Generation:
        self._config.max_new_tokens = max_new_tokens
        tokens = len(self._tokenizer.encode(prompt).input_ids.data[0])
        started = time.perf_counter()
        result = self._pipe.generate(prompt, generation_config=self._config)
        seconds = time.perf_counter() - started
        texts = list(getattr(result, "texts", [str(result)]))
        scores = list(getattr(result, "scores", []))
        confidence = math.exp(float(scores[0])) if scores else 1.0
        return Generation(texts[0] if texts else "", confidence, tokens, seconds)
