# understudy

Record a real run once, replay it forever. `understudy` wraps the calls your code
makes to the outside world — HTTP, a database, a model API, a shell command — into
a cassette you commit to the repo. Tests then replay the cassette instead of
touching the network, and a diff tells you exactly which call changed when you
edit the code.

```console
$ understudy run --mode record --cassette cassettes/triage.json -- python agent.py
$ understudy run --mode replay --cassette cassettes/triage.json -- python agent.py
```

The second run makes no network calls and prints the same output as the first.

## Why

Anything that talks to a model or a third-party API is hard to test: the output
moves, the key is not in CI, and a rate limit turns a green build red. The usual
fixes are mocks that drift from reality, or skipping the test. A cassette is the
middle ground — real recorded answers, replayed deterministically, with a diff
when your code starts asking different questions.

`understudy` adds three things a plain JSON dump does not:

- **Integrity.** Every entry hashes the entry before it. An edited, reordered or
  truncated cassette fails `understudy verify` instead of replaying wrong data.
- **Redaction.** Secret-looking arguments are scrubbed before they reach disk, so
  cassettes are safe to commit. Matching still uses the real values.
- **Drift diffs.** `understudy diff` compares two runs call by call, so a prompt
  change or a renamed tool shows up as a reviewable list.

## Install

```console
pip install -e ".[dev]"
```

Python 3.10+. No runtime dependencies.

## Use it in code

```python
from understudy import Recorder

def get_weather(city: str) -> dict:
    ...  # real HTTP call

rec = Recorder("cassettes/weather.json", mode="record")
get_weather = rec.tool(get_weather)

get_weather("Pune")   # called, recorded
rec.close()
```

Switch the mode and the same code replays:

```python
rec = Recorder("cassettes/weather.json", mode="replay")
get_weather = rec.tool(get_weather)
get_weather("Pune")   # answered from the cassette
```

Modes:

| mode | behaviour |
| --- | --- |
| `record` | always calls, writes the cassette (refuses to overwrite without `overwrite=True`) |
| `replay` | never calls, answers from the cassette, raises on any difference |
| `auto` | replays what is recorded, records what is missing — useful while a cassette is growing |
| `off` | calls straight through, writes nothing |

A mismatch is loud and specific:

```text
understudy.recorder.CassetteMismatch: cassette mismatch at call 0
  expected args: {"args":["Pune"],"kwargs":{}}
  actual   args: {"args":["Delhi"],"kwargs":{}}
```

Calls that failed when recorded replay as `RecordedError`, keeping the original
exception type and message, so failure paths stay tested too.

## Use it from the environment

`session_from_env()` reads the cassette from `UNDERSTUDY_CASSETTE`, so the same
entry point works locally and in CI:

```python
import understudy

with understudy.session_from_env() as session:
    search = session.tool(search)
    ...
```

| variable | meaning |
| --- | --- |
| `UNDERSTUDY_CASSETTE` | path to the cassette; unset means passthrough |
| `UNDERSTUDY_MODE` | `record`, `replay`, `auto` (default), `off` |
| `UNDERSTUDY_REDACT` | extra argument keys to scrub, comma separated |
| `UNDERSTUDY_OVERWRITE` | `1` replaces an existing cassette in record mode |

In a pytest suite:

```python
import understudy

def test_triage_flow():
    with understudy.Recorder("cassettes/triage.json", mode="replay") as rec:
        answer = run_agent(rec)          # every tool call goes through rec
    assert answer["queue"] == "billing"
```

## CLI

```console
understudy run     --mode replay --cassette c.json -- python agent.py
understudy verify  c.json              # exit 1 if the chain is broken
understudy show    c.json --json       # calls, tools, failures, tail hash
understudy diff    old.json new.json   # exit 1 when the runs drifted
```

`understudy diff` output:

```console
call 3 result search: expected {"hits":12}, got {"hits":9}
2 identical, 1 changed
```

Use `--allow-drift` when you want the report without a failing exit code.

## Redaction

Arguments are scrubbed by key and by pattern before they are stored:

- keys: `api_key`, `token`, `secret`, `password`, `authorization`, `cookie`,
  `session_id` and friends, at any depth;
- patterns: `sk-…` keys, GitHub tokens, `Bearer …` headers.

Add your own with `Redactor(extra_keys=("prompt",))` or `UNDERSTUDY_REDACT`.
Redaction only changes the stored copy: the hash used for matching is taken from
the arguments the code actually passes, so a scrubbed cassette still replays.

## The integrity chain

Each entry stores `prev` (the previous entry's hash) and `hash`, computed over
`prev` plus the entry body. The cassette also stores `tail_hash`. That catches
the cases a checksum of the whole file does not: an entry edited in place, two
entries swapped, or entries removed from the end.

```console
$ understudy verify cassettes/triage.json
cassettes/triage.json: 12 calls, chain intact
```

## What it does not do

- It is not an HTTP interceptor. You wrap the callables you want recorded, so a
  library that opens sockets behind your back stays outside the cassette.
- It does not normalise arguments. Timestamps, ids and floats that change per run
  belong in the arguments you pass; build them from a fixed seed or strip them
  before the call, otherwise replay will (correctly) report a mismatch.
- It does not store your secrets. Redaction is pattern and key based, so give
  unusual secret names to `extra_keys`.

## Layout

```
src/understudy/cassette.py   format, canonical hashing, chain, redaction
src/understudy/recorder.py   record / replay / auto modes, env session
src/understudy/diff.py       run-to-run comparison
src/understudy/cli.py        run, verify, show, diff
tests/                       unit tests plus an end-to-end CLI test
examples/                    a small tool-using agent with a committed cassette
```

## Licence

MIT. See [LICENSE](LICENSE).
