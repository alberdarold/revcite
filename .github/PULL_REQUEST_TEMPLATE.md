## What and why

<!-- What does this change, and which problem does it solve? Link the issue: "Closes #123". -->

## How it was tested

<!-- New or changed tests; for data-protecting behaviour (safe replace, recovery, purge), the conformance scenario. -->

## Checklist

- [ ] Every commit is signed off (`git commit -s`, Developer Certificate of Origin 1.1)
- [ ] `uv run ruff check . && uv run ruff format --check .`
- [ ] `uv run mypy` (strict)
- [ ] `uv run pytest --cov` (offline, coverage gate 95%)
- [ ] `uv run python tools/api_doc.py` if the public API changed
- [ ] `CHANGELOG.md` updated under "Unreleased" for user-visible changes
- [ ] A design decision has an ADR in `docs/adr/` (or none was needed)
