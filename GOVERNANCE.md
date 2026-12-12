# Governance

revcite is an alpha project under the Apache-2.0 licence.

## Roles

- **Project owner.** Sets direction and priorities, accepts or rejects ADRs, decides on releases and on
  publication, and changes this document. Today the owner is also the only maintainer.
- **Maintainers** (listed in [AUTHORS](AUTHORS)) review and merge changes and keep the checks green.
- **Contributors** propose changes under the rules in [CONTRIBUTING.md](CONTRIBUTING.md).

## How decisions are made

- **Architecture decisions** are written as ADRs in `docs/adr/`. An ADR starts as Proposed and becomes
  Accepted only after the project owner's review. The index is `docs/adr/README.md`.
- **Work proceeds in milestones.** Each ends with a progress report, including what was
  not done or not verified, and the next milestone starts only on the owner's explicit go.
- **Claims need evidence.** A report quotes test output; benchmarks follow a committed
  pre-registration (`bench/PREREGISTRATION.md`) and report against it, whatever the result.

## Publication and releases

- Releases, announcements and posts in the project's name need the project owner's OK.
- Before 1.0: a freeze of the public API, the citation URI format and the register columns.
- Releases will follow semantic versioning, with changes listed in [CHANGELOG.md](CHANGELOG.md).

## Changing this document

Only the project owner changes this document.
