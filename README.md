<div align="center">

# understudy

**Record a real run once, replay it deterministically forever.**

Tamper-evident hash-chained cassettes, automatic secret redaction, drift diffs, and a zero-dependency local workbench for testing code that calls the outside world.

[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776ab.svg)](pyproject.toml)
[![Runtime Dependencies: 0](https://img.shields.io/badge/runtime%20deps-0-10b981.svg)](pyproject.toml)
[![Schema v1](https://img.shields.io/badge/schema-understudy%2Fcassette%2Fv1-3b82f6.svg)](src/understudy/cassette.py)
[![License: MIT](https://img.shields.io/badge/license-MIT-64748b.svg)](LICENSE)

<br>

![record, replay, verify, tamper: a real understudy session](replay-demo.gif)

<sub>Five real GitHub API calls, recorded once. Then the same five replayed with no token and no
network, and one edited value the replay refuses to load.</sub>

</div>

---

## The short version

**Problem.** Code that calls an API, a database or an LLM cannot be tested deterministically. The live call is slow, rate limited and flaky, and a hand-written mock keeps answering after the thing underneath it has changed.

**Number.** On the 50-call suite in `benchmarks/bench.py`: live 1,005 ms, replay **1.8 ms (549x)**, hand-written mock 0.4 ms. With 1% of live calls failing, **40 of 100 runs failed**; on replay, **0 of 100**. Six tampering mutations: the cassette caught **6 of 6**, a plain JSON fixture caught **0 of 6**. Reproduce with `python benchmarks/bench.py`.

**For.** Anyone writing tests for an agent loop, a tool-calling pipeline, an LLM SDK wrapper or a service client that talks to something you do not control.

**Demo.** [`replay-demo.gif`](replay-demo.gif) is one real session: record, replay, tamper, verify, diff.

### Instead of

| Instead of | Use it when | This is for |
|---|---|---|
| `vcr.py` / `pytest-recording` | You only need HTTP, and you trust the cassette file | Recording anything callable from Python, and refusing to replay a cassette that was edited: on the same five calls `vcr.py` served an edited body without complaint |
| `responses` / `requests-mock` | The response is short and fixed | Behaviour you did not hand-write, so a change in the call (`per_page` 5 to 100) is caught instead of silently answered |
| Hand-written mocks | You need the fastest possible unit test (0.4 ms per call above) | The rows mocks cannot cover: drift, tampering, and the 40 of 100 flaky runs |

---

## Contents

- [Why `understudy`?](#why-understudy)
- [Benchmarks](#benchmarks)
- [Features](#features)
- [Installation](#installation)
- [Quick Start](#quick-start)
- [Recording Modes](#recording-modes)
- [Environment & CI Integration](#environment--ci-integration)
- [CLI Reference](#cli-reference)
- [Interactive Web UI](#interactive-web-ui)
- [Cassette Format & Integrity Chain](#cassette-format--integrity-chain)
- [Secret Redaction](#secret-redaction)
- [What It Deliberately Does Not Do](#what-it-deliberately-does-not-do)
- [Project Layout](#project-layout)
- [Development & Testing](#development--testing)
- [Contributing](#contributing)
- [License](#license)

---

## Why `understudy`?

Anything that talks to an LLM, database, or third-party HTTP API is hard to test: outputs drift, credentials are absent in CI, and a rate limit turns a green build red. Hand-written mocks drift from reality, while skipping tests hides regressions.

`understudy` wraps the callables your code invokes and records real responses into a committed JSON cassette. Tests replay the cassette with zero network calls — and fail loudly when your code asks a different question or the file is altered.

| Approach | Real responses | Works offline in CI | Catches tampering | Scrubs secrets | Call-by-call drift diff |
| --- | :---: | :---: | :---: | :---: | :---: |
| Live integration tests | Yes | No | — | — | No |
| Hand-written mocks | No | Yes | No | Manual | No |
| Plain JSON fixtures | Yes | Yes | No | Manual | No |
| **`understudy`** | **Yes** | **Yes** | **Yes (SHA-256 chain)** | **Yes (automatic)** | **Yes (`understudy diff`)** |

---

## Features

- **Tamper-evident hash chain** — Every entry hashes `prev + body` with SHA-256, capped by `tail_hash`. Edits, reordered entries, truncation, or missing/empty tail hashes fail verification instead of silently replaying bad data.
- **Automatic secret redaction** — Keys (`api_key`, `authorization`, `password`, `x-api-key`, …) and token patterns (`sk-…`, `ghp_…`, `AKIA…`, `AIza…`, `xox…`, `Bearer …`, `Basic …`, URL credentials) are scrubbed from stored arguments, results, metadata, **and exception messages** before writing to disk. Call matching still hashes the real input so scrubbed cassettes replay accurately.
- **Actionable drift diffs** — `understudy diff` compares runs call-by-call across tool name, arguments (including redacted-value hash changes), status, results, errors, additions, and removals.
- **Sync & async support** — `rec.tool(fn)` seamlessly wraps both regular functions and `async def` coroutines.
- **Recorded errors stay testable** — Exceptions raised during recording are replayed as `RecordedError`, preserving the original exception type and redacted message.
- **Production-safe runtime** — Atomic cassette writes (`tempfile` + `fsync` + `os.replace`), integrity verification on replay load (`CassetteIntegrityError`), deep-copied replay results so caller mutations cannot corrupt the chain, and thread-safe recorder state.
- **Zero runtime dependencies** — Pure Python 3.10+ standard library, including the built-in interactive web UI.

---

## A run it actually did

The first real cassette came from `codemind`'s GitHub REST client, the one place that talks to
api.github.com. Its tests mocked the transport, so nothing checked the shape of the payloads the
client parses, and a test that wanted real data needed a token and a rate-limit budget.

Five calls were recorded against the live API — repository, branches, commits, issues, pull
requests — into a 156 KB cassette, in 1.99 seconds. The same five calls replay in **6 ms** with no
token and no network, and they now run as a test in that repo:

```python
with understudy.Recorder("tests/cassettes/github_public_repo.json", mode="replay") as rec:
    client = GitHubClient(token=None)
    client._request = rec.tool(client._request, name="github.request")
    repository = client.get_repository("Tuhin-SnapD/codemind")
```

What that bought, in the repo's own terms:

- the client's request building is exercised for real, not against a hand-written stub;
- the payload fields it reads (`full_name`, `stargazers_count`, `sha`, `number`) are asserted against
  what GitHub actually returned;
- a second test asks for a different repository and expects `CassetteMismatch`, so a call that
  changes shape fails loudly instead of quietly matching something else;
- the cassette is 156 KB of JSON in the repo, and `understudy verify` proves it has not been edited.

What it does not prove: that GitHub's API is unchanged today. A cassette is a recording of one
afternoon; re-record it (`--mode record`) when an endpoint changes, and let the diff show you what
moved.

## Benchmarks

`benchmarks/bench.py` measures the same work three ways: against a live service, from a cassette, and
through hand-written mocks. Reproduce it with `python benchmarks/bench.py`; add `--live` to include
real `api.github.com` calls.

| What | Live | `understudy` replay | Hand-written mock |
| --- | ---: | ---: | ---: |
| 50-call agent suite, 20 ms per call | 1,003 ms | **1.8 ms** | 0.42 ms |
| 100 runs, with 1% of live calls failing | 39 failed | **0 failed** | 0 failed |
| the code changes the question (`per_page` 5 → 100) | — | **`CassetteMismatch`** | passes silently |
| one value edited in the stored data | — | **`CassetteIntegrityError`** | nothing to detect |

A replayed call costs 8.0 µs on Python 3.10, measured over 20,000 calls with the deep-copied results
included. The mock column is faster, and it should be: a mock is a dictionary lookup. The two rows
under it are what a mock cannot do.

Against the real GitHub API, five calls (repository, branches, commits, issues, pull requests)
record in 0.3 to 2 s into a 304 KB cassette and replay in 6 ms with no token, no rate-limit budget and no
sockets. On the same five calls vcr.py replays in 10.4 ms, and it serves an edited response body
without complaint; `understudy` verifies the chain on load and refuses. vcr.py covers HTTP, which is
the right scope for a record/replay HTTP library and the wrong one when the thing you need to record
is an LLM SDK function, a database client or a tool of your own.

---

## Installation

```console
pip install understudy-cli
```

The distribution is `understudy-cli`. The repository and the package you import are both
`understudy`. There is an unrelated PyPI package called `understudy`, and it is not this one.

Until the first release is on PyPI, install from the repository:

```console
pip install "understudy-cli @ git+https://github.com/Tuhin-SnapD/understudy"
```

For development:

```console
pip install -e ".[dev]"
```

Requires **Python 3.10+**. No runtime dependencies are installed; `pytest` and `ruff` are included under `[dev]`.

To use a local virtual environment on Windows (PowerShell):

```powershell
uv venv
uv pip install -e ".[dev]"
.venv\Scripts\Activate.ps1
```

---

## Quick Start

### Python (synchronous)

```python
from understudy import Recorder

def get_weather(city: str) -> dict:
    ...  # real HTTP call

# Record once against the real service
with Recorder("cassettes/weather.json", mode="record") as rec:
    get_weather = rec.tool(get_weather)
    result = get_weather("Pune")

# Replay forever with zero network calls
with Recorder("cassettes/weather.json", mode="replay") as rec:
    get_weather = rec.tool(get_weather)
    same = get_weather("Pune")
```

### Python (`async def`)

```python
from understudy import Recorder

async def fetch_order(order_id: str) -> dict:
    ...  # real async call

with Recorder("cassettes/orders.json", mode="replay") as rec:
    fetch_order = rec.tool(fetch_order)
    order = await fetch_order("ORD-1042")
```

### Loud, specific mismatch errors

```text
understudy.recorder.CassetteMismatch: cassette mismatch at call 0
  expected args: {"args":["Pune"],"kwargs":{}}
  actual   args: {"args":["Delhi"],"kwargs":{}}
```

If only a redacted secret changed while the stored JSON looks identical:

```text
understudy.recorder.CassetteMismatch: cassette mismatch at call 0
  reason: arguments differ in a redacted value (args_hash mismatch)
```

---

## Recording Modes

| Mode | Calls real tool | Behavior |
| --- | --- | --- |
| `record` | Always | Writes a new sealed cassette. Refuses to overwrite an existing file unless `overwrite=True` (or `--overwrite`). |
| `replay` | Never | Verifies the cassette chain on load (`verify=True`), replays recorded results/errors, and raises on mismatch or exhaustion. |
| `auto` | Only new calls | Replays existing recorded calls in order, then invokes and appends any additional calls after the cursor. |
| `off` | Always | Calls straight through without reading or writing any cassette. |

---

## Environment & CI Integration

Use `session_from_env()` so the same entry point works locally, in replay CI, or without any cassette attached:

```python
import understudy

with understudy.session_from_env() as session:
    search = session.tool(search)
    ...
```

| Variable | Meaning |
| --- | --- |
| `UNDERSTUDY_CASSETTE` | Path to the cassette JSON file; unset or blank returns a `PassthroughRecorder`. |
| `UNDERSTUDY_MODE` | `record`, `replay`, `auto` (default), or `off`. |
| `UNDERSTUDY_REDACT` | Extra argument keys to scrub, comma-separated. |
| `UNDERSTUDY_OVERWRITE` | Set to `1` to allow replacing an existing cassette in `record` mode. |

In a `pytest` suite:

```python
import understudy

def test_triage_flow():
    with understudy.Recorder("cassettes/triage.json", mode="replay") as rec:
        answer = run_agent(rec)
    assert answer["queue"] == "billing"
```

---

## CLI Reference

```console
understudy --version
understudy run     --mode record --cassette c.json -- python agent.py
understudy run     --mode replay --cassette c.json -- python agent.py
understudy verify  c.json [--json]
understudy show    c.json [--json]
understudy diff    old.json new.json [--json] [--allow-drift]
understudy ui      [--host 127.0.0.1] [--port 8765] [--dir .] [--no-open]
```

### Example output

```console
$ understudy verify examples/cassettes/support.json
examples/cassettes/support.json: 2 calls, chain intact

$ understudy show examples/cassettes/support.json
examples/cassettes/support.json
  created  2027-01-01T12:54:41.717+00:00
  calls    2 (0 recorded failures)
  duration 0.044 ms
  tools    lookup_order x1, refund_policy x1
  verified yes

$ understudy diff baseline.json candidate.json
call 0 result lookup_order: expected {"eta_days":4,...}, got {"eta_days":9,...}
1 identical, 1 changed
```

### Exit codes

| Code | Meaning |
| --- | --- |
| `0` | Success (intact chain, no drift, or `--allow-drift`) |
| `1` | Verification failed or drift detected |
| `2` | Usage, format, or I/O error |
| `130` | Interrupted by user (`Ctrl+C`) |

---

## Interactive Web UI

`understudy` ships with a built-in, zero-dependency web workbench for exploring cassettes, understanding how the hash chain and redactor work, and simulating runs in memory:

```console
understudy ui --dir . --port 8765
```

![understudy Cassette Explorer](docs/images/cassette-explorer.png)

![understudy Replay Simulator](docs/images/replay-simulator.png)

### Included tabs

| Tab | What it does |
| --- | --- |
| **How It Works** | Interactive overview of the lifecycle, recording modes, quick-start snippets, and scope boundaries. |
| **Cassette Explorer** | Scans workspace cassettes, shows duration/failure/tail-hash metrics, and visualizes the linked SHA-256 chain (`GENESIS → #0 → #1 → …`). |
| **Tamper Lab** | Mutate results, swap entries, truncate the tail, strip `tail_hash`, or edit raw JSON — then run the real Python `Cassette.verify()` or re-seal in memory. |
| **Redaction Lab** | Scrub LLM calls, cloud credentials, URL passwords, exception messages, and custom `extra_keys`, comparing `match_hash` vs stored hash. |
| **Drift Diff** | Compare two cassettes call-by-call with the real Python `compare()` engine, including redacted-value hash drift. |
| **Replay Simulator** | Execute an in-memory `Recorder` across `record`, `replay`, `auto`, and `off` modes — including `CassetteMismatch`, `CassetteExhausted`, and `RecordedError`. |

### Local API & Security Model

The UI server (`src/understudy/server.py`) uses only Python's standard library and never mutates cassettes on disk:

- Binds to `127.0.0.1` by default (with `allow_reuse_address = False` on Windows so occupied ports fail cleanly instead of silently sharing sockets).
- Enforces strict path containment inside `--dir` (rejects `..`, symlink escapes, and non-`.json` paths).
- Sets strict security headers (`Content-Security-Policy: default-src 'self'`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store`).
- Caps request payloads at 2 MiB and never leaks stack traces in API errors.

| Endpoint | Purpose |
| --- | --- |
| `GET /api/info` | Version, schema, default secret keys/patterns, supported modes |
| `GET /api/cassettes` | Scan workspace directory for `understudy/cassette/v1` JSON files |
| `GET /api/cassette?path=…` | Load cassette, verification result, and per-entry chain diagnostics |
| `POST /api/verify` | Verify an arbitrary cassette payload in memory |
| `POST /api/reseal` | Re-seal a cassette's hash chain in memory |
| `POST /api/redact` | Scrub secrets via `Redactor` and compare match vs stored hashes |
| `POST /api/diff` | Compare baseline and candidate cassettes via `compare()` |
| `POST /api/simulate` | Run an in-memory `Recorder` sequence in any mode |

---

## Cassette Format & Integrity Chain

A cassette is a UTF-8 JSON document (`understudy/cassette/v1`):

```json
{
  "schema": "understudy/cassette/v1",
  "created_at": "2027-01-01T12:54:41.717+00:00",
  "meta": {},
  "tail_hash": "eeb9398689e7b7d2158cf49b13623eb5e3a71a60e84132fa51b6ad7b748d312c",
  "entries": [
    {
      "seq": 0,
      "tool": "lookup_order",
      "args_hash": "a90e11c6e24886b1769312ab23d1b7f838220eccf4a2b14aaa7b47f6faa39755",
      "args": { "args": ["ORD-1042"], "kwargs": {} },
      "ok": true,
      "result": { "id": "ORD-1042", "status": "shipped", "eta_days": 4 },
      "error": null,
      "duration_ms": 0.035,
      "at": "2027-01-01T12:54:41.717+00:00",
      "prev": "0000000000000000000000000000000000000000000000000000000000000000",
      "hash": "e0b10bf1c71999380eef5a998d04136140bf6e89259f6f3258c7e2cc2fe1a908"
    }
  ]
}
```

Each entry stores `prev` (its predecessor's hash, starting from 64 zeros `GENESIS`) and `hash = sha256(canonical({"prev": prev, "body": body}))`. `tail_hash` must equal the final entry's hash. `Cassette.verify()` catches:

- modified arguments, results, errors, timestamps, or tool names,
- swapped, duplicated, or non-sequential entries,
- entries deleted from the end or inserted mid-chain,
- missing, blank, or mismatched `tail_hash`.

`Recorder` runs `verify()` automatically on load in `replay` and `auto` modes and raises `CassetteIntegrityError` on failure (pass `verify=False` only when intentionally debugging a broken cassette).

---

## Secret Redaction

Before any entry is stored, `Redactor.scrub()` recursively replaces sensitive values with `[redacted]` across arguments, results, metadata, and error messages:

- **Default keys** (case-insensitive, any nesting depth): `api_key`, `api-key`, `apikey`, `x-api-key`, `access_token`, `refresh_token`, `token`, `secret`, `api_secret`, `client_secret`, `password`, `passphrase`, `authorization`, `proxy-authorization`, `auth`, `bearer`, `cookie`, `set-cookie`, `session_id`, `private_key`, `credential`, `credentials`, `openai_api_key`, `anthropic_api_key`, `gemini_api_key`, `aws_secret_access_key`.
- **Default string patterns**: OpenAI/Anthropic-style `sk-…` keys, GitHub tokens (`ghp_`, `gho_`, `ghu_`, `ghs_`, `ghr_`), GitLab PATs (`glpat-…`), Slack tokens (`xox…-…`), AWS access keys (`AKIA…`), Google API keys (`AIza…`), `Bearer …` / `Basic …` headers, and URL credentials (`scheme://user:pass@host`).

Add custom secret names with `Redactor(extra_keys=("prompt",))` or `UNDERSTUDY_REDACT=prompt,customer_email`. Circular references in dicts/lists are replaced with `[circular]`.

Because `args_hash` is computed from the **real** arguments before scrubbing, redacted cassettes remain safe to commit while still matching exact inputs on replay.

---

## What It Deliberately Does Not Do

- **Not an HTTP proxy.** You wrap the callables you want recorded; libraries opening sockets behind your back stay outside the cassette.
- **Does not strip non-determinism.** Timestamps, UUIDs, or unstable floats passed as arguments should be seeded or normalized before the call so replay stays exact.
- **Does not guarantee detection of unknown secret names.** Add domain-specific secret keys via `extra_keys` or `UNDERSTUDY_REDACT`.

---

## Project Layout

```text
src/understudy/
├── cassette.py    Format, canonical JSON hashing, hash chain, atomic save, redaction
├── recorder.py    record / replay / auto / off modes, async support, env session
├── diff.py        Call-by-call cassette comparison & redacted-arg drift detection
├── server.py      Localhost JSON API & static UI server (zero dependencies)
├── cli.py         CLI commands: run, verify, show, diff, ui
└── ui/            Offline-capable HTML/CSS/JS workbench (strict CSP)

tests/             Unit, CLI, and HTTP server integration tests (49 tests)
examples/          Runnable tool-using agent + committed support.json cassette
docs/images/       Screenshots of the interactive workbench
```

---

## Development & Testing

```console
ruff check .
pytest
node --check src/understudy/ui/app.js
```

Run the example agent in replay mode:

```console
understudy run --mode replay --cassette examples/cassettes/support.json -- python examples/agent_with_tools.py
```

CI runs `ruff check .` and `pytest` across Python 3.10 through 3.13.

---

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for guidelines. Changes to the cassette format require a version bump in `SCHEMA`.

## License

MIT. See [LICENSE](LICENSE).
