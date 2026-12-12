# ADR 0009: A small interface for judges of the review queue

- Status: Proposed (M7, 10 December 2026).
- Implemented in M7 step 1: `revcite.judging`. No judge ships with revcite; the first ones live
  in the add-on `addons/revcite-judge/`.

## Context

- **Automatic links are killed and off by default** (M6, ADR 0007). Every would-be link is
  pending, and the queue holds about half of the files that arrive under a new id. Nobody works it
  in the benchmark, so the answers stay almost as stale and mixed as without detection.
- **M7 tests whether a judge can make the queue cheaper to work:** a classical model on the stored
  evidence, or a local language model, that orders the queue and suggests a verdict.
- **revcite must stay model-free** (zero runtime dependencies, tests offline), and a judge must
  never link by itself: M6 showed that automatic links need far more evidence than one benchmark
  gives.

## Decision

revcite gets one small module, `revcite.judging`, and nothing else:

- **`PairView`** (with two `DocSide`s): what a judge may see of a pending link: both document ids,
  titles, document numbers, the newest released revision label, the link's content-free evidence
  (`link_features`, the same names as a reviewer's label features), the unsure reasons, and
  optional text excerpts that only the host or an add-on can add (`with_excerpts`).
- **`Suggestion`**: `likely-revision`, `likely-different` or `dont-know`, a score in [0, 1] that
  orders the queue, a short reason, and the judge's name and version. Validated on creation.
- **`LinkJudge`**: a protocol with a `name` and a batch call `judge(views)`.
- **`pair_view(registry, link)`** and **`rank_queue(registry, judge, ...)`**: build views and
  order the queue by score. `rank_queue` checks that the judge answered each link exactly once
  and changes nothing in the registry.

Not decided here: storing suggestions in the registry (the host keeps them for now), showing them
in citations, or any automatic action on them.

## Consequences

- A judge can be written, tested and shipped without touching revcite.
- Judges trained on reviewers' labels (`Registry.link_labels`) see the same feature names at run
  time.
- The registry's label code now uses `link_features`, so the two lists cannot drift apart.
- The interface carries no text by default. Judges that need text depend on the host to add it.

## Alternatives

- **A judge inside revcite:** rejected; it would bring model dependencies into the core.
- **A callback in `Registry.plan`:** rejected; it would put a model on the ingestion path and blur
  "suggest" with "decide".
- **No interface at all (the add-on reads private fields):** rejected; the add-on would break with
  every internal change.

## Open questions

- Should suggestions become registry labels, with their own log events?
- Should a disclosure mention a judge's suggestion?
