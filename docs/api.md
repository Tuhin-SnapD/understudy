# API

Everything public is exported from `understudy`. The package has no runtime dependencies and
nothing here does I/O except the `Recorder` and `Cassette` methods that take a path.

## `Recorder`

```python
Recorder(path=None, mode="record", *, redactor=None, meta=None,
         overwrite=False, strict=True, verify=True)
```

The object that decides, per call, whether to run your function or answer from the cassette.

| Argument | Meaning |
| --- | --- |
| `path` | Cassette file. `None` records in memory and never writes. |
| `mode` | `record`, `replay`, `auto` or `off`. See the README's recording-modes table. |
| `redactor` | A `Redactor`; defaults to `Redactor()` with the built-in keys and patterns. |
| `meta` | Free-form metadata stored in the cassette, redacted before writing. |
| `overwrite` | Allow `record` to replace an existing file. |
| `strict` | In `replay`, raise `CassetteMismatch` when the call does not match. Set `False` to consume entries in order regardless. |
| `verify` | Verify the chain when loading in `replay` or `auto`. Leave it on. |

The recorder is a context manager; `close()` writes the cassette in `record` and `auto` modes.

### `rec.tool(fn=None, *, name=None)`

Returns a wrapper that records or replays `fn`. Works for plain functions and `async def`
coroutines. `name` defaults to the function's `__name__` and is what the cassette stores and
what mismatch errors show. Use it as a decorator or call it directly:

```python
search = rec.tool(search)
fetch = rec.tool(fetch, name="github.request")
```

### `rec.call(name, fn, *args, **kwargs)`

The underlying call, for when you do not have a function object to wrap: `fn` may be `None`
in `replay` mode, because nothing is invoked.

### `rec.reset()`

Rewind the replay cursor to the first recorded call. Useful for replaying the same cassette
inside a loop.

### `rec.summary()`

Counts, tool names, recorded failures, total recorded duration, tail hash and whether the
chain verifies. This is what `understudy show` prints.

### `session_from_env(env=None)`

Builds a recorder from `UNDERSTUDY_CASSETTE`, `UNDERSTUDY_MODE`, `UNDERSTUDY_REDACT` and
`UNDERSTUDY_OVERWRITE`. With no cassette set it returns a `PassthroughRecorder`, so the same
code path runs with no recording at all. This is how `understudy run` works.

## `Cassette` and `Entry`

`Cassette` is the file: `schema`, `created_at`, `meta`, `entries`, `tail_hash`.
`Cassette.load(path)` parses and validates the shape; `Cassette.save(path)` writes atomically
(temp file, `fsync`, `os.replace`).

`Entry` is one call: `seq`, `tool`, `args_hash`, `args`, `ok`, `result`, `error`,
`duration_ms`, `at`, `prev`, `hash`.

```python
from understudy import Cassette

cassette = Cassette.load("cassettes/search.json")
report = cassette.verify()
print(report.ok, report.entries, report.broken_at, report.message)
```

`verify()` returns a `Verification` and never raises. `Recorder` turns a failed verification
into `CassetteIntegrityError` on load.

## `Redactor`

```python
Redactor(keys=None, patterns=None, extra_keys=())
```

`scrub(value)` walks dicts, lists and strings and replaces matching keys, token patterns and
URL credentials with `[redacted]`. Circular references become `[circular]`. Pass `extra_keys`
for a domain secret the defaults do not cover, or set `UNDERSTUDY_REDACT=prompt,email`.

## `compare(baseline, candidate)`

Returns a `DiffReport` with `changes`, `identical_calls`, `added`, `removed` and a `drifted`
flag. Each `Change` has `seq`, `kind` (`tool`, `args`, `status`, `result`, `error`), `tool`
and a `detail` string naming the fields that moved. This is what `understudy diff` prints.

## Exceptions

All inherit `UnderstudyError`, itself a `RuntimeError`.

| Exception | Raised when |
| --- | --- |
| `CassetteMismatch` | The code asks a different question than the one recorded at that position. |
| `CassetteExhausted` | Replay runs past the last recorded call. |
| `CassetteIntegrityError` | The chain fails verification on load. |
| `CassetteFormatError` | The file is not a cassette this version can read. |
| `RecordedError` | Replays an exception that was recorded; `type` and `recorded_message` are kept. |

## Wrapping your own callable

The whole surface is one rule: wrap the function that talks to the outside world, name it,
and pass the same arguments on replay.

```python
import understudy

def ask_model(prompt: str, *, temperature: float = 0.0) -> dict:
    ...  # your SDK call

with understudy.Recorder("cassettes/model.json", mode="record") as rec:
    ask = rec.tool(ask_model)
    answer = ask("classify this ticket", temperature=0.2)

with understudy.Recorder("cassettes/model.json", mode="replay") as rec:
    ask = rec.tool(ask_model)
    answer = ask("classify this ticket", temperature=0.2)  # no network, no key
```

Arguments are hashed before redaction, so a cassette that stores `[redacted]` for a key still
matches the real call. Results are deep-copied on the way out, so a caller that mutates what
it gets back cannot corrupt the cassette.
