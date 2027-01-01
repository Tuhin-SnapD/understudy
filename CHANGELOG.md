# Changelog

All notable changes to this project are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[semantic versioning](https://semver.org/spec/v2.0.0.html).

## [1.0.3] - 2027-01-01

### Changed

- Publishing is now a version tag and nothing else. Pushing a tag like `v1.0.3` runs
  `.github/workflows/release.yml`, which checks the tag against the version in `pyproject.toml`,
  runs ruff and the test suite, builds the sdist and wheel, and uploads with PyPI trusted
  publishing over OIDC. No API token is stored in the repository or in its secrets. A push to
  main never publishes, and a tag that does not match the manifest fails the workflow instead of
  uploading something mislabelled.

## [1.0.2] - 2027-01-01

### Fixed

- `understudy --version` reported the version hard-coded in the package rather than the
  installed distribution. It now reads `importlib.metadata`, so the two cannot drift, and a
  test asserts they match.

## [1.0.1] - 2027-01-01

### Fixed

- Project URLs (homepage, repository, issues, changelog) are in the package metadata and
  appear on PyPI.
- The demo GIF and the two workbench screenshots use absolute URLs, so they render on PyPI
  instead of showing a broken image.
- License metadata uses the SPDX expression `MIT` with the licence file included, replacing
  the deprecated table form.
- A CI badge on the README reports the real workflow state.

## [1.0.0] - 2027-01-01

### Added

- `Recorder` with `record`, `replay`, `auto` and `off` modes, for sync and async callables.
- Hash-chained cassettes (`understudy/cassette/v1`) with `prev`/`hash` per entry and a
  `tail_hash`, verified on load in replay and auto modes.
- Automatic secret redaction by key name, token pattern and URL credentials, including
  exception messages, with call matching on the unredacted arguments.
- `understudy verify`, `show`, `diff`, `run` and `ui`.
- Call-by-call drift diffs that name the field that moved.
- `benchmarks/bench.py`, the measurements behind the README table.
- `examples/github_agent.py`, five real GitHub API calls under a session.
