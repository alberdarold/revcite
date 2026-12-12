# ADR 0010: A decider may link revisions without a person

- Status: Accepted (12 December 2026), after the owner's review of this text.
- Points 1 and 3 to 6 are implemented in the core (M8.1), point 7 in the add-on (M8.3). Points 2 and 8
  are not: `mode = "auto"` is refused.
- Amends [ADR 0007](0007-revision-detection.md) (who may link) and
  [ADR 0009](0009-judging-interface.md) ("a judge never links").

## Context

- Files arrive in batches with nobody watching (ADR 0007). A review queue that nobody works leaves both
  versions in force: with links off, 6.1% of answers are stale and 40.1% mix versions (M6 follow-up).
- Fixed rules are not safe enough to link alone: 2 false links in 212 (M6).
- A local language model made 2 false suggestions in 1,476 on synthetic data (M7). It was tested for
  suggestions, not for decisions.
- A false link hides a valid document. A missed link leaves two versions. The first is worse.

## Decision

1. **revcite stays the backbone and contains no model.** It finds candidates, keeps evidence, applies and
   undoes decisions, and keeps the history. It accepts a decision from outside: a model, a rule, a person.
2. **A decider may link without a person**, when the host turns this on. The default is off.
3. **Core has the last word on facts.** It refuses a link, whatever the decider says, when the new file's
   revision code is older or the same, when the arrival order is unknown and the code does not settle it,
   or when either document is no longer in force.
4. **Three answers:** revision, different, unsure. Unsure changes nothing: both documents stay in force and
   answers disclose the pair.
5. **Decisions are kept apart from people's.** Each records who decided, on which revisions, with what
   confidence and whether text left the machine. They are never stored as reviewers' labels.
6. **Everything can be reversed:** `undo_link` for a link, `reopen_link` for a pair closed as different.
7. **Record-only mode** runs the whole process and changes nothing but the record. Hosts should use it
   first on each collection.
8. **`auto` is recommended only after a pre-registered test of decisions** passes on fresh data.

## Consequences

- Nobody has to work a queue. The list of unsure pairs remains for those who want it.
- Some errors will go unnoticed until somebody meets them. The log and undo limit the damage, they do not
  prevent it.
- The registry schema goes to version 5.
- ADR 0009's interface stays: a judge still only suggests. A decider is a separate step that uses one.

## Alternatives

- **Always ask a person:** rejected by the owner; nobody works the queue.
- **Use `confirm_link` with a model's name as actor:** works today, but stores model answers as
  reviewers' labels and lets a late older revision replace the current one.
- **Put the decider in core:** rejected; it would bring models and network calls into the library.
- **Trust the model's confidence alone:** rejected; not yet measured, and not every provider returns one.

## Open questions

- Should an automatic link be disclosed in answers by default? Proposed: the host chooses.
- Amendments change a document without replacing it. Should revcite get a link type for them? Not in M8;
  the decider must answer "different".
