# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Decide the pending links of a registry: local model first, cloud only when unsure (ADR 0011).

:func:`decide_links` goes through the pending links, oldest file first, and for one file its
newest candidate first:

1. A pair that revcite blocks (:func:`revcite.deciding.blockers`) is not asked about.
2. Two documents that state different part numbers of a series
   (:func:`~revcite_judge.questions.part_numbers_differ`) stay unsure. No model is asked, so none
   can link them, and they are not closed either.
3. The local model answers. ``different`` closes the pair; ``revision`` links it unless there is a
   doubt: :func:`revcite.deciding.doubts`, both texts naming different product codes, or less
   confidence than ``min_confidence`` asks for.
4. A pair still unsure goes to the cloud model, if the cloud is enabled, and its answer counts,
   again only with the confidence its own ``min_confidence`` asks for.
5. Whatever is still unsure stays as it is: both documents in force, the pair disclosed.

Only ``record`` mode exists so far. It stores each decision
(:meth:`revcite.Registry.record_decision`) and changes nothing else. So that the record shows what
linking would have done, the run keeps in mind which documents its own decisions would have ended:
a later file is then not compared with them.

A failure never decides. A model that cannot answer leaves the pair unsure, and a **local** failure
does not go to the cloud: a broken local model must not send a whole collection away.

What was answered is not asked again while both documents keep their revisions and the decider's
name stays the same. The name holds everything that changes what an answer leads to: the version of
these rules, each model, the prompt, the content sent and the least confidence, for example
``chain/2:small@p2>=0.999+big@p2``. Change one of them and the pairs are asked about again.
Failures are asked again in the next run.
"""

from __future__ import annotations

import hashlib
import re
import time
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from typing import Literal

from revcite import Link, LinkState, Registry, ReplaceInProgress, StaleDecision
from revcite.deciding import (
    Answer,
    LinkBasis,
    LinkDecision,
    LinkDecisionRecord,
    blockers,
    doubts,
    link_basis,
)
from revcite.judging import PairView, pair_view
from revcite_judge.models import Model, ModelError, Reply, SettingsError, failure
from revcite_judge.providers import model_name
from revcite_judge.questions import (
    PROMPT,
    part_numbers_differ,
    product_codes_differ,
    question,
    read_answer,
)
from revcite_judge.settings import Settings
from revcite_judge.views import excerpts

__all__ = ["CHAIN", "Outcome", "PairOutcome", "RunReport", "decide_links"]

CHAIN = "chain/2"
"""Name and version of the rules, part of every decider's name. Raise it with every change of what
an answer leads to, here or in the checks of :mod:`revcite_judge.questions`: decisions stored under
the old name are then not taken for decisions of the new rules.

``chain/1`` had no part numbers and no least confidence."""

Outcome = Literal["link", "close", "unsure", "blocked", "chain", "skipped"]
"""What a run decided about a pair, or would have done in record mode.

``chain``: the older document was ended by another decision of the run, so the pair is pointless.
``skipped``: the pair changed during the run, or its text could not be read."""

_TWO_TARGETS = "two-targets"
_CODES = "product-codes-differ"
_PARTS = "part-numbers-differ"
_LOW = "low-confidence"
_NO_CONFIDENCE = "no-confidence"
_REOPENED = "reopened"
_NO_TEXT = "no-text"
_CHANGED = "changed"
_ENDED = "not-in-force"
_DOUBTS = (
    "number-conflict",
    "codes-not-comparable",
    _CODES,
    _TWO_TARGETS,
    _NO_TEXT,
    _CHANGED,
    _LOW,
    _NO_CONFIDENCE,
)
"""Reasons stored with an unsure decision although the model answered ``revision``."""
_FAILED = "failed"
_TRIES = 3
_PAUSE_SECONDS = 2.0
_GIVE_UP_AFTER = 3
"""Pairs in a row without an answer, after which a run stops asking that model."""

_sleep = time.sleep


@dataclass(frozen=True, slots=True)
class PairOutcome:
    """What one run made of one pending link."""

    link_id: str
    newer: str
    older: str
    outcome: Outcome
    reason: str = ""
    decider: str | None = None
    asked: tuple[str, ...] = ()
    """The slots asked in this run: ``local``, ``cloud``. Empty when known from an earlier run."""


@dataclass(slots=True)
class RunReport:
    """What :func:`decide_links` did."""

    mode: str
    pairs: list[PairOutcome] = field(default_factory=list)
    local_calls: int = 0
    cloud_calls: int = 0
    """Every request, repeated ones included."""
    cloud_input_tokens: int = 0
    cloud_output_tokens: int = 0
    errors: list[str] = field(default_factory=list)
    """What went wrong, each kind once. No document text."""

    @property
    def counts(self) -> dict[str, int]:
        """Pairs per outcome, and per reason for those that were not linked or closed."""
        found: Counter[str] = Counter()
        for pair in self.pairs:
            found[pair.outcome] += 1
            if pair.reason and pair.outcome in ("unsure", "blocked", "skipped"):
                found[f"{pair.outcome}:{pair.reason}"] += 1
        return dict(sorted(found.items()))

    def to_dict(self) -> dict[str, object]:
        """A JSON-friendly dict without file names."""
        return {
            "mode": self.mode,
            "counts": self.counts,
            "local_calls": self.local_calls,
            "cloud_calls": self.cloud_calls,
            "cloud_input_tokens": self.cloud_input_tokens,
            "cloud_output_tokens": self.cloud_output_tokens,
            "errors": list(self.errors),
        }


@dataclass(frozen=True, slots=True)
class _Said:
    """A model's answer about a pair, from this run or a stored decision."""

    answer: Answer
    confidence: float | None = None
    unreadable: bool = False
    sent: bool = False


@dataclass(slots=True)
class _Pair:
    link: Link
    basis: LinkBasis
    local: _Said | None = None
    cloud: _Said | None = None
    local_failed: bool = False
    parts_differ: bool = False
    texts: tuple[str, str] | None = None
    asked: list[str] = field(default_factory=list)

    @property
    def target(self) -> bool:
        """Whether the newer document may continue this older one, as far as the models say. An
        unsure cloud model does not take back what the local one said."""
        said = [s.answer for s in (self.cloud, self.local) if s and s.answer != Answer.UNSURE]
        return bool(said) and said[0] == Answer.REVISION


class _Slot:
    """One model of a run: made when first needed, given up when it keeps failing."""

    def __init__(self, make: Callable[[], Model | None], budget: int | None = None) -> None:
        self._make = make
        self._model: Model | None = None
        self._failures = 0
        self.budget = budget
        self.calls = 0
        self.given_up = False
        self.sent = False
        """Whether the last question left the machine, or may have."""

    @property
    def ready(self) -> bool:
        return not self.given_up and (self.budget is None or self.calls < self.budget)

    def ask(self, text: str) -> Reply:
        """One answer, with a pause and a second and third try when that may help."""
        self.sent = False
        try:
            reply = self._ask(text)
        except ModelError as error:
            self._failures += 1
            self.given_up = error.setup or self._failures >= _GIVE_UP_AFTER
            raise
        self._failures = 0
        return reply

    def _ask(self, text: str) -> Reply:
        if self._model is None:
            self._model = self._make()
            assert self._model is not None  # noqa: S101 - an empty slot is never asked
        model = self._model
        last: ModelError | None = None
        for attempt in range(_TRIES):
            if not self.ready:
                break
            if attempt:
                _sleep(_PAUSE_SECONDS * 2 ** (attempt - 1))
            self.calls += 1
            self.sent = self.sent or model.egress is not False
            try:
                return model.ask(text)
            except ModelError as error:
                last = error
            except Exception as error:  # a Model of the host
                last = failure(model.name, error)
            if not last.transient:
                break
        assert last is not None  # noqa: S101 - the caller checked ``ready``
        raise last


def _part(slot: str | Model | None, least: float | None, mark: str = "") -> str:
    """A model's part of a decider's name: printable, without spaces, bounded. Two of them, with
    the rules' name, fit into the 200 characters that revcite allows."""
    if slot is None:
        return "none"
    name = slot if isinstance(slot, str) else slot.name
    clean = re.sub(r"[^!-~]", "-", model_name(slot) if isinstance(slot, str) else name)
    if len(clean) > 64:
        clean = f"{clean[:55]}-{hashlib.sha256(name.encode()).hexdigest()[:8]}"
    return f"{clean}@{PROMPT}{mark}" + ("" if least is None else f">={float(least)!r}")


def decide_links(
    registry: Registry,
    *,
    settings: Settings,
    text_of: Callable[[str, str], str] | None = None,
    namespace: str | None = None,
    cloud: bool | None = None,
    actor: str | None = "revcite-judge",
) -> RunReport:
    """Decide the pending links as ``settings`` say; see the module's description.

    ``text_of(namespace, doc_id)`` returns the text of a document's revision in force: revcite
    keeps none. ``cloud`` overrides ``settings.cloud.enabled`` for this run, for example per
    collection. Nothing is asked inside a database transaction. A wrong setting raises
    :class:`~revcite_judge.models.SettingsError`; a model that fails does not raise, see
    :attr:`RunReport.errors`.
    """
    report = RunReport(settings.mode)
    if settings.mode == "off":
        return report
    use_cloud = settings.cloud.enabled if cloud is None else cloud
    if use_cloud and settings.cloud.model is None:
        raise SettingsError("the cloud is switched on for this run but no cloud model is set")
    if settings.local is None and not use_cloud:
        raise SettingsError("no model to ask: set decide.local, or enable the cloud")
    with_text = settings.local is not None or settings.cloud.content == "excerpts"
    if with_text and text_of is None:
        raise SettingsError("pass text_of: these settings show the model passages of the text")
    _Run(registry, settings, text_of if with_text else None, namespace, use_cloud, actor, report)()
    return report


class _Run:
    """The state of one run."""

    def __init__(
        self,
        registry: Registry,
        settings: Settings,
        text_of: Callable[[str, str], str] | None,
        namespace: str | None,
        use_cloud: bool,
        actor: str | None,
        report: RunReport,
    ) -> None:
        self.registry = registry
        self.settings = settings
        self.text_of = text_of
        self.namespace = namespace
        self.use_cloud = use_cloud
        self.actor = actor
        self.report = report
        self.local = _Slot(settings.local_model)
        self.cloud = _Slot(settings.cloud_model, settings.cloud.max_calls_per_run)
        self.has_local = settings.local is not None
        first = f"{CHAIN}:{_part(settings.local, settings.min_confidence)}"
        self.local_name = first
        names_only = settings.cloud.content == "evidence"
        mark = "-names" if names_only else ""
        second = _part(settings.cloud.model, settings.cloud.min_confidence, mark)
        self.cloud_name = f"{first}+{second}"
        self.ended: set[str] = set()
        """Documents that this run's decisions would have ended."""
        self.known: dict[str, list[LinkDecisionRecord]] = {}
        self.reopened: set[str] = set()
        self.older: dict[str, str] = {}
        """The older document of each pair."""

    def __call__(self) -> None:
        for record in self.registry.link_decisions(namespace=self.namespace):
            self.known.setdefault(record.decision.link_id, []).append(record)
        self.reopened = {
            label.link_id
            for label in self.registry.link_labels(self.namespace)
            if label.decision == "reopen"
        }
        files: dict[str, list[Link]] = {}
        for link in self.registry.pending_links(self.namespace):
            self.older[link.link_id] = link.older_key
            files.setdefault(link.newer_key, []).append(link)
        for links in files.values():
            self._file(links)
        # Ending a document closes the pending pairs about replacing it, also earlier ones.
        self.report.pairs = [
            replace(pair, outcome="chain", reason="")
            if pair.outcome in ("unsure", "blocked") and self.older[pair.link_id] in self.ended
            else pair
            for pair in self.report.pairs
        ]
        self.report.local_calls = self.local.calls
        self.report.cloud_calls = self.cloud.calls

    # -- one file -------------------------------------------------------------------------------

    def _file(self, links: Iterable[Link]) -> None:
        """Every candidate of one file: all local answers first, because two targets of one file
        are a doubt about both."""
        pairs = self._pairs(links)
        for pair in pairs:
            self._recall(pair)
            if pair.local is None and pair.cloud is None and not pair.parts_differ:
                pair.parts_differ = self._parts_differ(pair)
                if self.has_local and not pair.parts_differ:
                    self._ask_local(pair)
        for pair in pairs:
            self._decide(pair, [other for other in pairs if other is not pair])
            pair.texts = None

    def _pairs(self, links: Iterable[Link]) -> list[_Pair]:
        found: list[tuple[int, str, _Pair]] = []
        for link in links:
            if link.older_key in self.ended:
                self._done(link, "chain")
                continue
            if link.newer_key in self.ended:
                self._done(link, "blocked", _ENDED)
                continue
            blocked = blockers(self.registry, link)
            basis = link_basis(self.registry, link)
            if blocked or basis is None:
                self._done(link, "blocked", blocked[0] if blocked else _ENDED)
                continue
            try:
                revisions = self.registry.revisions(link.namespace, link.older or "")
            except ValueError:  # purged meanwhile
                self._done(link, "skipped", _CHANGED)
                continue
            since = max(rev.created_at for rev in revisions if rev.seq == basis.older_seq)
            found.append((-since, link.older or "", _Pair(link, basis)))
        return [pair for _, _, pair in sorted(found, key=lambda item: item[:2])]

    def _recall(self, pair: _Pair) -> None:
        """What the same models already said about the same two revisions."""
        for record in self.known.get(pair.link.link_id, ()):
            decision = record.decision
            if decision.basis != pair.basis or decision.reason == _FAILED:
                continue
            if decision.reason == _PARTS:
                pair.parts_differ = pair.parts_differ or decision.decider == self.local_name
                continue
            answer = decision.verdict
            if decision.reason in _DOUBTS:
                answer = Answer.REVISION
            elif decision.reason == _REOPENED:
                answer = Answer.DIFFERENT
            said = _Said(
                answer, decision.confidence, decision.reason == "unreadable", decision.egress
            )
            if decision.decider == self.local_name:
                pair.local = said
            elif decision.decider == self.cloud_name:
                pair.cloud = said

    def _parts_differ(self, pair: _Pair) -> bool:
        """Whether the two documents say that they are different parts of a series."""
        try:
            view = pair_view(self.registry, pair.link)
        except ValueError:  # purged meanwhile; asking or keeping will notice
            return False
        return part_numbers_differ(view.older, view.newer, *(self._texts(pair) or ("", "")))

    # -- asking ---------------------------------------------------------------------------------

    def _ask_local(self, pair: _Pair) -> None:
        text = self._question(pair, with_excerpts=True)
        if text is None:
            return
        if not self.local.ready:
            pair.local_failed = True
            return
        pair.asked.append("local")
        try:
            reply = self.local.ask(text)
        except ModelError as error:
            self._note(str(error))
            pair.local_failed = True
            return
        pair.local = _said(reply)

    def _ask_cloud(self, pair: _Pair) -> str:
        """Ask the second slot. Returns why no answer came back, or an empty text."""
        text = self._question(pair, with_excerpts=self.settings.cloud.content == "excerpts")
        if text is None:
            return _NO_TEXT
        try:
            reply = self.cloud.ask(text)
        except ModelError as error:
            self._note(str(error))
            if self.cloud.sent:
                pair.asked.append("cloud")
                # Text may have left the machine, so this is kept although nothing was decided.
                self._keep(pair, self.cloud_name, Answer.UNSURE, _FAILED, None, sent=True)
            return "cloud-failed"
        pair.asked.append("cloud")
        self.report.cloud_input_tokens += reply.input_tokens or 0
        self.report.cloud_output_tokens += reply.output_tokens or 0
        pair.cloud = _said(reply, sent=self.cloud.sent)
        return ""

    def _question(self, pair: _Pair, *, with_excerpts: bool) -> str | None:
        """The question about a pair, or ``None`` when it cannot be put."""
        try:
            view: PairView = pair_view(self.registry, pair.link)
        except ValueError:  # purged meanwhile
            return None
        if with_excerpts:
            texts = self._texts(pair)
            if texts is None:
                return None
            older, newer = excerpts(*texts)
            view = view.with_excerpts(older=older, newer=newer)
        return question(view, excerpts=with_excerpts, prompt=PROMPT)

    def _texts(self, pair: _Pair) -> tuple[str, str] | None:
        """The older and the newer text, read after the basis was taken."""
        if pair.texts is None and self.text_of is not None:
            link = pair.link
            try:
                older = self.text_of(link.namespace, link.older or "")
                newer = self.text_of(link.namespace, link.newer or "")
            except Exception as error:
                self._note(f"text_of failed ({type(error).__name__})")
                return None
            if older.strip() and newer.strip():
                pair.texts = (older, newer)
        return pair.texts

    # -- deciding -------------------------------------------------------------------------------

    def _decide(self, pair: _Pair, others: list[_Pair]) -> None:
        if pair.parts_differ:
            kept = self._keep(pair, self.local_name, Answer.UNSURE, _PARTS, None)
            outcome: Outcome = "unsure" if kept else "skipped"
            self._done(pair.link, outcome, _PARTS if kept else _CHANGED, self.local_name, pair)
            return
        if self.has_local and pair.local is None and pair.cloud is None:
            if pair.local_failed:
                self._done(pair.link, "unsure", "local-failed", pair=pair)
            else:
                self._done(pair.link, "skipped", _NO_TEXT, pair=pair)
            return
        decider, answer, reason = self._judged(pair, others)
        if answer == Answer.UNSURE and pair.cloud is None and self.use_cloud:
            if pair.local is not None:
                # Kept before the cloud is asked, so that a crash does not lose it.
                self._keep(pair, decider, answer, reason, pair.local.confidence)
            problem = "cloud-not-asked"
            if self.cloud.ready:
                problem = self._ask_cloud(pair)
            elif not self.cloud.given_up:
                self._note("the calls of the cloud model are used up")
            if problem:
                self._done(pair.link, "unsure", problem, decider, pair)
                return
            decider, answer, reason = self._judged(pair, others)
        said = pair.cloud or pair.local
        assert said is not None  # noqa: S101 - otherwise the cloud was asked just now
        if not self._keep(pair, decider, answer, reason, said.confidence, sent=said.sent):
            self._done(pair.link, "skipped", _CHANGED, pair=pair)
            return
        if answer == Answer.REVISION:
            self.ended.add(pair.link.older_key)
            self._done(pair.link, "link", "", decider, pair)
        elif answer == Answer.DIFFERENT:
            self._done(pair.link, "close", "", decider, pair)
        else:
            self._done(pair.link, "unsure", reason, decider, pair)

    def _judged(self, pair: _Pair, others: list[_Pair]) -> tuple[str, Answer, str]:
        """The decider, the answer and the reason, from what the models said so far."""
        said = pair.cloud or pair.local
        decider = self.cloud_name if pair.cloud is not None else self.local_name
        if said is None or said.answer == Answer.UNSURE:
            return decider, Answer.UNSURE, "unreadable" if said and said.unreadable else ""
        if said.answer == Answer.DIFFERENT:
            if pair.link.link_id in self.reopened:
                # A person said that "different" was wrong. No model closes the pair again.
                return decider, Answer.UNSURE, _REOPENED
            return decider, Answer.DIFFERENT, ""
        if pair.cloud is None:
            least = self.settings.min_confidence
            doubt = self._doubt(pair, others) or _too_little(said, least)
        else:
            doubt = _too_little(said, self.settings.cloud.min_confidence)
        if doubt is not None:
            return decider, Answer.UNSURE, doubt
        return decider, Answer.REVISION, ""

    def _doubt(self, pair: _Pair, others: list[_Pair]) -> str | None:
        """Why a ``revision`` of the local model deserves a second opinion."""
        try:
            return self._doubts(pair, others)
        except ValueError:  # purged meanwhile: never read as "no doubt"
            return _CHANGED

    def _doubts(self, pair: _Pair, others: list[_Pair]) -> str | None:
        link = pair.link
        # revcite counts the recorded answers of all candidates, also of documents that this run
        # would have ended. The run knows better, so it looks for a second target itself.
        found = [doubt for doubt in doubts(self.registry, link) if doubt != _TWO_TARGETS]
        if found:
            return found[0]
        if any(other.target for other in others) or any(
            other.newer_key == link.newer_key
            and other.state in (LinkState.AUTO, LinkState.CONFIRMED)
            for other in self.registry.links(link.namespace, link.newer or "")
        ):
            return _TWO_TARGETS
        texts = self._texts(pair)
        if texts is None:
            return _NO_TEXT
        return _CODES if product_codes_differ(*texts, self._known_codes(link)) else None

    def _known_codes(self, link: Link) -> list[str]:
        """Document numbers and revision labels: they differ for good reasons."""
        try:
            view = pair_view(self.registry, link)
        except ValueError:  # purged meanwhile; keeping the decision will notice
            return []
        return [
            value
            for side in (view.older, view.newer)
            for value in (side.doc_number, side.label)
            if value
        ]

    # -- keeping --------------------------------------------------------------------------------

    def _keep(
        self,
        pair: _Pair,
        decider: str,
        answer: Answer,
        reason: str,
        confidence: float | None,
        *,
        sent: bool = False,
    ) -> bool:
        """Store a decision unless the last one says the same. False when the pair changed."""
        link_id = pair.link.link_id
        decision = LinkDecision(link_id, answer, decider, pair.basis, confidence, reason, sent)
        history = self.known.setdefault(link_id, [])
        last = next((r.decision for r in reversed(history) if r.decision.reason != _FAILED), None)
        if last == decision:
            return True
        try:
            history.append(self.registry.record_decision(decision, actor=self.actor))
        except (StaleDecision, ReplaceInProgress):
            return False
        return True

    def _done(
        self,
        link: Link,
        outcome: Outcome,
        reason: str = "",
        decider: str | None = None,
        pair: _Pair | None = None,
    ) -> None:
        self.report.pairs.append(
            PairOutcome(
                link.link_id,
                link.newer or "",
                link.older or "",
                outcome,
                reason,
                decider,
                () if pair is None else tuple(pair.asked),
            )
        )

    def _note(self, problem: str) -> None:
        if problem not in self.report.errors:
            self.report.errors.append(problem)


def _said(reply: Reply, *, sent: bool = False) -> _Said:
    answer = read_answer(reply.text)
    confidence = reply.confidence
    if confidence is not None and not 0.0 <= confidence <= 1.0:
        confidence = None
    if answer is None:
        return _Said(Answer.UNSURE, confidence, True, sent)
    return _Said(answer, confidence, False, sent)


def _too_little(said: _Said, least: float | None) -> str | None:
    """Why a ``revision`` is not sure enough. A model that gives no confidence never is, once the
    host asks for some: an unknown number is not a high one."""
    if least is None:
        return None
    if said.confidence is None:
        return _NO_CONFIDENCE
    return _LOW if said.confidence < least else None
