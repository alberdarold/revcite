# Guide for coding agents

revcite keeps document revisions straight in a vector store. Read this before you change code, and
[CONTRIBUTING.md](CONTRIBUTING.md) for how changes are made. A person reviews and signs off every commit;
an agent never adds a `Signed-off-by` line.

## Commands

```bash
uv sync                                    # Python 3.12 environment with the dev tools
uv run ruff check . && uv run ruff format --check .
uv run mypy                                # strict
uv run pytest --cov                        # offline; coverage gate 95%
uv run python tools/api_doc.py             # after a change of the public API: rewrites docs/api.md
uv run python tools/readme_art.py          # after a change of the README's pictures
uv run python tools/check_links.py         # links between the repository's files
```

All must pass. For one file, run `uv run pytest tests/test_links.py -k name`. The add-on's tests need the main
tests first: `uv run pytest tests/test_deciding.py addons/revcite-judge/judge_tests`.

## Where things are

| Path | What |
|---|---|
| `src/revcite/registry.py` | The public `Registry`: planning, switching, citations, links |
| `src/revcite/adapters/` | Vector stores. Each adapter passes `tests/test_conformance.py` |
| `src/revcite/detect.py` | Is this file a revision of another one? |
| `src/revcite/deciding.py`, `judging.py` | What a program or a model may say about a pending pair. No model here |
| `addons/revcite-judge/` | Models, prompts and the decision chain. A separate package |
| `docs/adr/` | Why it is built this way. Read the ADR before you change its subject |

## Rules that must hold

- The core (`src/revcite`) uses the standard library only: no model, no network. New dependencies are
  optional extras.
- Everything that changes what is in force goes through `_start_op`, `_run_op` and `recover()` in the
  registry, so that a crash at any point can be repaired.
- No model call inside a database transaction.
- A late older revision never replaces the one in force, whatever a model says.
- A program's decision is never stored as a reviewer's label.
- revcite's filters are ANDed with the host's filters and never widen them.
- Logs hold ids and counts, never document text.
- Tests run offline, with no real model and no secret.

## Ask first

Open an issue, or ask the person you work for, before you change the database schema, an accepted ADR, or public
behaviour. Do not edit a pre-registration or a report in `bench/` to get another result: add a dated section.
The prompts in `addons/revcite-judge` are frozen: a changed prompt gets a new name.

## Style

Python 3.11+, full type hints, 100 columns. Plain English, short sentences. Mark what you did not verify. A change
of behaviour comes with a test and a line in [CHANGELOG.md](CHANGELOG.md).
