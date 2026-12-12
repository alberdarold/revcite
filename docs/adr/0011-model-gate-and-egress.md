# ADR 0011: The model gate, and when text may leave the machine

- Status: Accepted (12 December 2026), after the owner's review of this text.
- Implemented in the add-on (M8.2 and M8.3), tested offline only: no cloud model has been called.
- Extends [ADR 0005](0005-security.md) (threat model). Applies to the add-on `revcite-judge` only.

## Context

- Hosts differ: some must stay local, some already use a cloud model, some have no hardware for a local one.
- Most pairs are easy. On development data about 8% stayed unsure after the local model and the checks.
- Document text is often confidential. Sending it must be a choice somebody made, not a side effect.

## Decision

1. **Two slots.** `local` is asked first. `cloud` is asked only about pairs that stay unsure. Either can be
   left empty.
2. **Cloud is off by default** and switched on per run, so a host can decide per collection. While off, no
   cloud client is created.
3. **Any provider fits either slot through one small contract:** a name, whether text leaves the machine,
   and a question that returns a short answer. Confidence is optional. Built in: OpenVINO, OpenAI-compatible
   servers, Google, Anthropic, and the host's own function.
4. **`local` refuses a provider that sends text away.** A custom address counts as away unless it is this
   machine. A host's own function must say which it is; unsaid means away.
5. **Bounded content.** At most 900 words per document: the first 120 and the changed paragraphs. The
   setting `evidence` sends titles, numbers and scores only.
6. **A failure is an unsure answer,** never a link.
7. **Credentials** come from the vendor's own mechanism or a named environment variable. They and document
   text never appear in logs, errors or the registry.
8. **Vendor packages are optional extras.** No universal LLM library is a dependency.

## Consequences

- ADR 0005's "no network calls from the library" stays true for `revcite`. The add-on makes them when the
  host turns the cloud on.
- revcite records that text was sent, to which model and when, not the text.
- Titles and file names can be confidential too, so `evidence` reduces exposure and does not remove it.
- revcite cannot check a host's contract with its vendor, or what a host's own function does.

## Alternatives

- **One slot only:** simpler, but forces a choice between staying local and solving hard pairs.
- **Ask two models about every pair:** more cost and more text sent, with no measured gain.
- **A universal LLM library:** one dependency for all vendors, but a large one that handles every
  credential. One such package was compromised on PyPI in March 2026.

## Open questions

- Is `evidence` accurate enough to be useful? To be measured in M8.4.
- Which cloud models pass the M8.4 test? None has been tested.
