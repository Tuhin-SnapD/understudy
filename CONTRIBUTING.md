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

## Reporting a bug

Open an issue with the smallest cassette and the smallest snippet that reproduces it. If the
cassette contains anything private, reproduce it with `rec.redactor` and a fake payload
instead; never paste a real token, even a redacted one.

## Good first issues

Issues labelled `good first issue` are scoped so that one pull request finishes them, with
the test to write named in the issue. If you want one, comment on it and say you are taking
it, so two people do not build the same change.

## Commit messages

One line, imperative, with the area first: `recorder: keep the cursor after a recorded
error`, `cli: exit 1 when show fails verification`. The body explains why, not what.

## What belongs here

- fixes to recording, replay, redaction, the chain or the CLI;
- new redaction patterns for secrets that are common in the wild;
- documentation fixes, especially anything that would have confused you.

Changes to the cassette format need a version bump in `SCHEMA` and a note in the
pull request about how older cassettes behave.
