"""Recording, replaying and auto mode for tool calls.

The recorder wraps a callable and decides, per mode, whether to run it or to
answer from the cassette::

    rec = Recorder("cassettes/search.json", mode="record")
    search = rec.tool(search)

    rec = Recorder("cassettes/search.json", mode="replay")
    search = rec.tool(search)   # same call, no network
"""

from __future__ import annotations

import functools
import os
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from .cassette import Cassette, Entry, Redactor, args_digest, canonical

MODES = ("record", "replay", "auto", "off")


class UnderstudyError(RuntimeError):
    """Base class for recorder errors."""


class CassetteMismatch(UnderstudyError):
    """The code asked for a call the cassette does not have at this position."""

    def __init__(self, seq: int, expected: dict[str, Any], actual: dict[str, Any]) -> None:
        self.seq = seq
        self.expected = expected
        self.actual = actual
        super().__init__(self._render())

    def _render(self) -> str:
        lines = [f"cassette mismatch at call {self.seq}"]
        for field in ("tool", "args"):
            want = canonical(self.expected.get(field))
            got = canonical(self.actual.get(field))
            if want != got:
                lines.append(f"  expected {field}: {want}")
                lines.append(f"  actual   {field}: {got}")
        return "\n".join(lines)

    def to_dict(self) -> dict[str, Any]:
        return {"seq": self.seq, "expected": self.expected, "actual": self.actual}


class CassetteExhausted(UnderstudyError):
    """Replay ran past the last recorded call."""


class RecordedError(UnderstudyError):
    """A call that failed when it was recorded, raised again on replay."""

    def __init__(self, tool: str, error: Mapping[str, str]) -> None:
        self.tool = tool
        self.type = str(error.get("type", "Exception"))
        self.recorded_message = str(error.get("message", ""))
        super().__init__(f"{self.tool} raised {self.type} when recorded: {self.recorded_message}")


class Recorder:
    """Wraps tool callables so they record once and replay forever."""

    def __init__(
        self,
        path: str | Path | None = None,
        mode: str = "record",
        *,
        redactor: Redactor | None = None,
        meta: dict[str, Any] | None = None,
        overwrite: bool = False,
        strict: bool = True,
    ) -> None:
        if mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}, got {mode!r}")
        self.path = Path(path) if path is not None else None
        self.mode = mode
        self.strict = strict
        self.meta = dict(meta or {})
        self.redactor = redactor or Redactor()
        self._lock = threading.Lock()
        self._cursor = 0
        self._tools: dict[str, Callable[..., Any]] = {}

        if mode == "off":
            self.cassette = Cassette(meta=self.meta)
        elif mode == "record":
            if self.path and self.path.exists() and not overwrite:
                raise FileExistsError(
                    f"{self.path} already exists; pass overwrite=True to replace it"
                )
            self.cassette = Cassette(meta=self.meta)
        else:
            if self.path is None or not self.path.exists():
                if mode == "auto":
                    self.cassette = Cassette(meta=self.meta)
                else:
                    raise FileNotFoundError(f"cannot replay {self.path}: cassette does not exist")
            else:
                self.cassette = Cassette.load(self.path)

    # -- lifecycle ---------------------------------------------------------
    def __enter__(self) -> Recorder:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        """Write the cassette if this recorder is allowed to change it."""
        if self.mode in ("record", "auto") and self.path is not None:
            self.cassette.meta.update(self.meta)
            self.cassette.save(self.path)

    def reset(self) -> None:
        """Rewind replay to the first recorded call."""
        with self._lock:
            self._cursor = 0

    # -- recording ---------------------------------------------------------
    def tool(self, fn: Callable[..., Any] | None = None, *, name: str | None = None):
        """Decorator that records or replays one callable."""

        def wrap(func: Callable[..., Any]) -> Callable[..., Any]:
            tool_name = name or func.__name__
            self._tools[tool_name] = func

            @functools.wraps(func)
            def call(*args: Any, **kwargs: Any) -> Any:
                return self.call(tool_name, func, *args, **kwargs)

            call.__understudy_tool__ = tool_name  # type: ignore[attr-defined]
            return call

        if fn is not None:
            return wrap(fn)
        return wrap

    def call(self, name: str, fn: Callable[..., Any] | None, *args: Any, **kwargs: Any) -> Any:
        """Run or replay one call by name."""
        key = args_digest(args, kwargs)
        with self._lock:
            if self.mode == "off":
                return self._invoke(name, fn, args, kwargs, None)
            if self.mode == "replay" or (self.mode == "auto" and self._cursor < len(self.cassette)):
                entry = self._take(name, key, args, kwargs)
                return self._answer(entry)
        return self._invoke(name, fn, args, kwargs, key)

    def _invoke(
        self,
        name: str,
        fn: Callable[..., Any] | None,
        args: tuple[Any, ...],
        kwargs: dict[str, Any],
        key: str | None,
    ) -> Any:
        if fn is None:
            raise UnderstudyError(f"no callable registered for {name!r}")
        started = time.perf_counter()
        try:
            result = fn(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001 - recorded, then re-raised
            if key is not None:
                self._record(
                    name,
                    key,
                    args,
                    kwargs,
                    ok=False,
                    error={"type": type(exc).__name__, "message": str(exc)},
                    started=started,
                )
            raise
        if key is not None:
            self._record(name, key, args, kwargs, ok=True, result=result, started=started)
        return result

    def _record(
        self,
        name: str,
        key: str,
        args: tuple[Any, ...],
        kwargs: dict[str, Any],
        *,
        ok: bool,
        result: Any = None,
        error: dict[str, str] | None = None,
        started: float,
    ) -> Entry:
        stored_args = self.redactor.scrub({"args": list(args), "kwargs": kwargs})
        entry = Entry(
            seq=len(self.cassette),
            tool=name,
            args_hash=key,
            args=stored_args,
            ok=ok,
            result=self.redactor.scrub(result) if ok else None,
            error=error,
            duration_ms=round((time.perf_counter() - started) * 1000, 3),
        )
        with self._lock:
            recorded = self.cassette.append(entry)
            if self.mode == "auto":
                # calls this run recorded are consumed, so the next call either
                # replays the following entry or records a new one
                self._cursor = len(self.cassette)
            return recorded

    def _take(self, name: str, key: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> Entry:
        if self._cursor >= len(self.cassette):
            where = self.path or "the cassette"
            raise CassetteExhausted(
                f"{name} was called but {where} has only {len(self.cassette)} recorded calls"
            )
        entry = self.cassette.entries[self._cursor]
        actual = {"tool": name, "args": self.redactor.scrub({"args": list(args), "kwargs": kwargs})}
        if entry.tool != name or entry.args_hash != key:
            expected = {"tool": entry.tool, "args": entry.args}
            if self.strict:
                raise CassetteMismatch(self._cursor, expected, actual)
        self._cursor += 1
        return entry

    def _answer(self, entry: Entry) -> Any:
        if not entry.ok:
            raise RecordedError(entry.tool, entry.error or {})
        return entry.result

    # -- introspection -----------------------------------------------------
    @property
    def cursor(self) -> int:
        return self._cursor

    def summary(self) -> dict[str, Any]:
        tools: dict[str, int] = {}
        failed = 0
        for entry in self.cassette:
            tools[entry.tool] = tools.get(entry.tool, 0) + 1
            failed += 0 if entry.ok else 1
        return {
            "path": str(self.path) if self.path else None,
            "mode": self.mode,
            "calls": len(self.cassette),
            "failed": failed,
            "tools": tools,
            "tail_hash": self.cassette.tail_hash,
        }


class PassthroughRecorder(Recorder):
    """A recorder that records nothing, for running the same code without a cassette."""

    def __init__(self) -> None:
        super().__init__(path=None, mode="off")


def session_from_env(env: Mapping[str, str] | None = None) -> Recorder:
    """Build a recorder from ``UNDERSTUDY_*`` environment variables.

    ``UNDERSTUDY_CASSETTE``   path to the cassette
    ``UNDERSTUDY_MODE``       record, replay, auto or off (default auto)
    ``UNDERSTUDY_REDACT``     comma-separated extra secret argument keys
    ``UNDERSTUDY_OVERWRITE``  "1" to replace an existing cassette in record mode
    """
    environ = os.environ if env is None else env
    path = environ.get("UNDERSTUDY_CASSETTE")
    mode = (environ.get("UNDERSTUDY_MODE") or "auto").lower()
    if not path:
        return PassthroughRecorder()
    extra_keys = tuple(
        k.strip() for k in (environ.get("UNDERSTUDY_REDACT") or "").split(",") if k.strip()
    )
    overwrite = environ.get("UNDERSTUDY_OVERWRITE") == "1"
    return Recorder(path, mode=mode, redactor=Redactor(extra_keys=extra_keys), overwrite=overwrite)
