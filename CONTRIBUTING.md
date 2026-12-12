# Contributing to revcite

Thank you for your interest. revcite is alpha, so feedback from real pipelines is the most
valuable contribution of all.

## Where to start

- **Questions and use cases**: [Discussions](https://github.com/alberdarold/revcite/discussions).
  Telling us how your documents are revised (labels, effective dates, renamed files) shapes the
  roadmap.
- **Bugs**: an [issue](https://github.com/alberdarold/revcite/issues/new/choose) with the smallest
  reproduction you can make, ideally offline with the in-memory store or Qdrant's local mode.
- **Adapters and integrations** (pgvector, LanceDB, Chroma, LlamaIndex, LangChain): open a feature
  request first, so the design can be agreed in an ADR before code is written. An adapter must
  pass the conformance suite in `tests/test_conformance.py`.
- **Issues labelled `good first issue`** are small and well described.
- **Security problems**: never in public; see [SECURITY.md](SECURITY.md).

## Set up and check

```bash
uv sync                                         # Python 3.12 virtual environment with the dev tools
uv run ruff check . && uv run ruff format --check .
uv run mypy                                     # strict, on all Python code
uv run pytest --cov                             # offline; coverage gate 95%
```

All four must pass before a change is merged. Tests run offline: no network, no model, no secrets.
If you changed the public API, run `uv run python tools/api_doc.py`. If you changed the docs, run
`uv run python tools/check_links.py`.

The tests of the add-on's model providers and classical judges are skipped unless the vendors' packages are
installed. They use no network and no key:

```bash
uv pip install "./addons/revcite-judge[classical,openai,google,anthropic]"
uv run --no-sync pytest -rs
```

Optional checks that need a Qdrant server (the image must already be on the machine):

```bash
docker run -d --rm --pull=never --name revcite-qdrant-test -p 127.0.0.1:6333:6333 -p 127.0.0.1:6334:6334 qdrant/qdrant:v1.20.3
REVCITE_QDRANT_URL=http://127.0.0.1:6333 uv run pytest tests/test_conformance.py -k qdrant-server
uv run python bench/run.py --qdrant-url http://127.0.0.1:6333 --container revcite-qdrant-test
docker stop revcite-qdrant-test
```

The benchmark's registered run is fixed in `bench/PREREGISTRATION.md`: do not change its parameters
to get a different result; add a dated section instead.

## Repository map

| Path | Content |
|---|---|
| [`src/revcite/`](src/revcite) | The library (standard library only) |
| [`tests/`](tests) | Unit, property-based and conformance tests |
| [`examples/`](examples/README.md) | Versioned question answering with Qdrant, offline |
| [`docs/`](docs/README.md) | User guide, API reference, comparison, architecture decisions, prior art |
| [`bench/`](bench/README.md) | Pre-registered benchmarks, their harnesses and reports |
| [`addons/revcite-judge/`](addons/revcite-judge) | Optional models for the review queue (separate package, pre-alpha) |
| [`tools/`](tools) | Generators for the API reference and the README's pictures, and the link check |

Coding agents start from [AGENTS.md](AGENTS.md). Maintainers release with [RELEASING.md](RELEASING.md).

## How changes are made

- **Small, tested changes.** Each change comes with tests; behaviour that protects data (safe replace,
  recovery, purge) also gets a conformance scenario and, where it helps, a mutation check.
- **Decisions go in an ADR** (`docs/adr/`). A new ADR starts as Proposed and becomes Accepted after the
  project owner's review.
- **Milestones** end with a progress report (kept with the maintainer). The next one starts only on the maintainer's go.
- **Style:** Python 3.11+, full type hints, `mypy --strict`, ruff. The library depends on the standard
  library only; adapters and tools may use optional extras.
- **Never claim without evidence.** Reports quote test output; anything not verified is marked so.

## Developer Certificate of Origin (DCO)

revcite takes contributions under the Developer Certificate of Origin 1.1 and the Apache-2.0 licence,
without a contributor licence agreement ([ADR 0004](docs/adr/0004-license.md)).

- Every commit must carry a sign-off line, which `git commit -s` adds:

  ```text
  Signed-off-by: Your Name <you@example.com>
  ```

- By signing off you certify the DCO 1.1. In short: you wrote the change, or have the right to submit
  it under the project's licence. The full text is in the
  [Linux kernel documentation](https://www.kernel.org/doc/html/latest/process/submitting-patches.html),
  where it was verified on 2 December 2026.
- **AI-assisted changes.** The sign-off is a statement by a person: the human who reviewed and committed
  the change signs off. Commits record the assistance with a `Co-Authored-By` trailer.
- **The history so far.** Milestones M0 to M7 were developed with an AI coding assistant in a private
  repository. The public history starts from one squashed commit that the maintainer reviewed and
  signed off.

## Licence

Apache-2.0 ([LICENSE](LICENSE), [NOTICE](NOTICE)). Inbound licence equals outbound licence. Copyright
stays with each contributor, listed as "The revcite Authors" ([AUTHORS](AUTHORS)).
