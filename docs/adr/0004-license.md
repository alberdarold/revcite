# ADR 0004: Licence: Apache-2.0 with DCO sign-off

- Status: Accepted (2 December 2026). The project owner chose Apache-2.0 with DCO sign-off and no
  CLA (D2), copyright holder "The revcite Authors" (D3), and the commit identity (D4).
- Not legal advice. If the intellectual-property strategy matters, ask a lawyer before the first public
  release.

## Decision

1. **Code and docs are licensed under the [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0)**,
   with a `LICENSE` file, a `NOTICE` file, and SPDX headers in every source file:

   ```python
   # SPDX-License-Identifier: Apache-2.0
   # SPDX-FileCopyrightText: 2026 <copyright holder, see DECISION below>
   ```

2. **Contributions are accepted under the Developer Certificate of Origin 1.1** (DCO): every commit
   carries `Signed-off-by: Name <email>` (`git commit -s`). There is no contributor licence agreement
   (CLA). Inbound licence = outbound licence (Apache-2.0). A DCO check runs in CI once the repository is
   public.
   - The DCO text was verified in the Linux kernel documentation; developercertificate.org did not
     resolve on 2 December 2026.

## Why Apache-2.0

- **Permissive.** Companies can use revcite inside closed products, including the project's own
  sponsor, partners and competitors. For a small infrastructure library, adoption is the point.
- **Explicit patent grant,** with termination for anyone who sues over patents. MIT and BSD have no
  explicit grant, and enterprise legal teams ask about it.
- **Compatible with the planned dependencies:** `qdrant-client` (Apache-2.0), `llama-index-core` (MIT),
  `langchain-core` (MIT). The core uses only the standard library.
- **Rejected alternatives:**
  - GPL and AGPL: an adoption barrier for a library.
  - Business Source License: not open source.

## Why DCO and not a CLA

- **For:** DCO is lighter for contributors. It is a per-commit statement that they have the right to
  submit the code, and it involves no copyright assignment.
- **Against: hard to undo.** Without a CLA, relicensing revcite later (for example to a dual licence)
  would need the consent of every contributor. Apache-2.0 already lets the sponsor use revcite
  commercially, so a CLA only matters if relicensing the library itself might ever be wanted.

## Consequences

- **Trademark.** Apache-2.0 grants no trademark rights (section 6). Check the name for trademarks before
  publishing (see the name check in `docs/research/prior-art.md`).
- **NOTICE.** It lists the copyright holder and any third-party notices. Nothing third-party is copied
  today. Code from AGPL projects, notably EAER, must never be copied; we have not read their source.
- **Benchmark data is not committed.** It is downloaded at run time: VersionQA-Software mixes several
  licences, including GPLv2 files. Attribution goes in `bench/REPORT.md`.
- **AI-assisted code.** Much of the code will be written with an AI coding assistant.
  - A DCO sign-off is a statement by a human. The human who reviewed and committed the code signs off.
  - Commits record the assistance in a `Co-Authored-By` trailer, for transparency.
  - In some jurisdictions, copyright in purely machine-generated material may be limited. Apache-2.0
    still grants whatever rights exist.

## Resolved (2 December 2026)

- Copyright holder: "The revcite Authors", listed in `AUTHORS` (D3).
- DCO only, no CLA (D2). Consequence accepted: relicensing the library later would need every
  contributor's consent.
- Commit identity: set in this repository's local git configuration (D4); the M0 commits were
  rewritten to it. Nothing has been published.
- Not legal advice: ask a lawyer before the first public release if the IP strategy matters.
