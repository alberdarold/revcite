# Releasing revcite

For maintainers. Nothing is uploaded from a laptop: GitHub Actions builds the package and uploads it to PyPI
with Trusted Publishing, so there is no stored token ([release.yml](.github/workflows/release.yml)).

1. Choose the version. Before 1.0, a minor version may break the API and a patch version may not.
2. In one pull request:
   - set the version in `pyproject.toml`, `src/revcite/__init__.py` and `CITATION.cff`;
   - in [CHANGELOG.md](CHANGELOG.md), move the entries from "Unreleased" to the version, with the date, and read
     the known issues again.
3. Merge when CI is green.
4. Try the upload: run the Release workflow by hand. It uploads to TestPyPI only.
5. Create a GitHub release with the tag `vX.Y.Z` and the changelog section as its text. The workflow stops if the
   tag and the version differ. A maintainer then approves the `pypi` environment.
6. Check the page on PyPI, and `pip install "revcite[qdrant]"` in an empty environment.

A bad release is yanked on PyPI, not deleted, and a fixed patch version follows.

The add-on `revcite-judge` is not on PyPI yet.
