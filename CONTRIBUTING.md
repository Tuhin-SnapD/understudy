# Contributing

Thanks for looking. Small, focused changes are easiest to review.

## Setup

```console
git clone https://github.com/Tuhin-SnapD/understudy.git
cd understudy
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
```

## Before you open a pull request

```console
ruff check .
pytest
```

Both run in CI on Python 3.10 through 3.13. A pull request that adds behaviour
should add a test that fails without it.

## What belongs here

- fixes to recording, replay, redaction, the chain or the CLI;
- new redaction patterns for secrets that are common in the wild;
- documentation fixes, especially anything that would have confused you.

Changes to the cassette format need a version bump in `SCHEMA` and a note in the
pull request about how older cassettes behave.
