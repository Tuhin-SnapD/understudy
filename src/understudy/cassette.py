"""Cassette format, canonical hashing, integrity chain and secret redaction.

A cassette is a JSON document with one entry per recorded tool call::

    {
      "schema": "understudy/cassette/v1",
      "created_at": "2027-01-01T18:30:00+00:00",
      "meta": {"app": "support-agent"},
      "tail_hash": "<hash of the last entry>",
      "entries": [{"seq": 0, "tool": "search", ...}]
    }

Each entry carries the hash of the entry before it, so a cassette is an
append-only chain: an edited, reordered or truncated cassette fails
:meth:`Cassette.verify` instead of silently replaying wrong data.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA = "understudy/cassette/v1"
GENESIS = "0" * 64
REDACTED = "[redacted]"

#: Argument keys whose values never belong in a cassette.
DEFAULT_SECRET_KEYS = (
    "api_key",
    "api-key",
    "apikey",
    "x-api-key",
    "access_token",
    "refresh_token",
    "token",
    "secret",
    "api_secret",
    "client_secret",
    "password",
    "passphrase",
    "authorization",
    "proxy-authorization",
    "auth",
    "bearer",
    "cookie",
    "set-cookie",
    "session_id",
    "private_key",
    "credential",
    "credentials",
    "openai_api_key",
    "anthropic_api_key",
    "gemini_api_key",
    "aws_secret_access_key",
)

#: Patterns scrubbed out of string values wherever they appear.
DEFAULT_SECRET_PATTERNS = (
    r"sk-[A-Za-z0-9_\-]{16,}",
    r"gh[pousr]_[A-Za-z0-9]{20,}",
    r"glpat-[A-Za-z0-9_\-]{20,}",
    r"xox[baprs]-[A-Za-z0-9\-]{10,}",
    r"AKIA[0-9A-Z]{16}",
    r"AIza[0-9A-Za-z_\-]{35}",
    r"(?i)bearer\s+[A-Za-z0-9._\-]{16,}",
    r"(?i)basic\s+[A-Za-z0-9+/=]{12,}",
    r"(?<=://)[^/\s:@]+:[^/\s:@]+(?=@)",
)


class CassetteFormatError(ValueError):
    """Raised when a file is not a cassette this version can read."""


def _json_default(value: Any) -> Any:
    if isinstance(value, (bytes, bytearray)):
        return {"__bytes__": bytes(value).hex()}
    if isinstance(value, (set, frozenset)):
        return {"__set__": sorted(map(repr, value))}
    return {"__repr__": repr(value)}


def canonical(value: Any) -> str:
    """Stable JSON text for ``value``: key order and spacing never vary."""
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=_json_default,
    )


def digest(value: Any) -> str:
    """Full sha256 of the canonical form of ``value``."""
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def args_digest(args: tuple[Any, ...], kwargs: dict[str, Any]) -> str:
    """Hash identifying one call: positional order matters, keyword order does not."""
    return digest({"args": list(args), "kwargs": kwargs})


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class Redactor:
    """Scrubs secrets from a recorded argument tree before it is written.

    Redaction only affects the copy stored in the cassette. Matching on replay
    uses the arguments the code actually passes, so a redacted cassette still
    replays exactly.
    """

    def __init__(
        self,
        keys: tuple[str, ...] | None = None,
        patterns: tuple[str, ...] | None = None,
        extra_keys: tuple[str, ...] = (),
    ) -> None:
        base = DEFAULT_SECRET_KEYS if keys is None else keys
        self._keys = {k.lower() for k in tuple(base) + tuple(extra_keys)}
        self._patterns = [
            re.compile(p) for p in (DEFAULT_SECRET_PATTERNS if patterns is None else patterns)
        ]

    def scrub(self, value: Any) -> Any:
        return self._scrub(value, set())

    def _scrub(self, value: Any, seen: set[int]) -> Any:
        if isinstance(value, dict):
            obj_id = id(value)
            if obj_id in seen:
                return "[circular]"
            seen.add(obj_id)
            try:
                return {
                    key: (REDACTED if str(key).lower() in self._keys else self._scrub(item, seen))
                    for key, item in value.items()
                }
            finally:
                seen.discard(obj_id)
        if isinstance(value, (list, tuple)):
            obj_id = id(value)
            if obj_id in seen:
                return "[circular]"
            seen.add(obj_id)
            try:
                return [self._scrub(item, seen) for item in value]
            finally:
                seen.discard(obj_id)
        if isinstance(value, str):
            scrubbed = value
            for pattern in self._patterns:
                scrubbed = pattern.sub(REDACTED, scrubbed)
            return scrubbed
        return value


@dataclass
class Entry:
    """One recorded tool call."""

    seq: int
    tool: str
    args_hash: str
    args: Any
    ok: bool = True
    result: Any = None
    error: dict[str, str] | None = None
    duration_ms: float = 0.0
    at: str = field(default_factory=utcnow)
    prev: str = GENESIS
    hash: str = ""

    def body(self) -> dict[str, Any]:
        """The part of the entry the chain hash covers."""
        return {
            "seq": self.seq,
            "tool": self.tool,
            "args_hash": self.args_hash,
            "args": self.args,
            "ok": self.ok,
            "result": self.result,
            "error": self.error,
            "duration_ms": self.duration_ms,
            "at": self.at,
        }

    def seal(self, prev: str) -> Entry:
        self.prev = prev
        self.hash = digest({"prev": prev, "body": self.body()})
        return self

    def to_dict(self) -> dict[str, Any]:
        data = self.body()
        data["prev"] = self.prev
        data["hash"] = self.hash
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Entry:
        if not isinstance(data, dict):
            raise CassetteFormatError("entry must be a JSON object")
        try:
            raw_seq = data["seq"]
            if isinstance(raw_seq, bool) or not isinstance(raw_seq, int):
                raise TypeError("seq must be an integer")
            if raw_seq < 0:
                raise ValueError("seq must be non-negative")
            raw_tool = data["tool"]
            if not isinstance(raw_tool, str) or not raw_tool:
                raise TypeError("tool must be a non-empty string")
            raw_args_hash = data["args_hash"]
            if not isinstance(raw_args_hash, str) or not raw_args_hash:
                raise TypeError("args_hash must be a non-empty string")
            raw_ok = data.get("ok", True)
            if not isinstance(raw_ok, bool):
                raise TypeError("ok must be a boolean")
            raw_error = data.get("error")
            if raw_error is not None and not isinstance(raw_error, dict):
                raise TypeError("error must be an object or null")
            raw_duration = data.get("duration_ms", 0.0)
            if isinstance(raw_duration, bool):
                raise TypeError("duration_ms must be a number")
            duration_ms = float(0.0 if raw_duration is None else raw_duration)
            if not math.isfinite(duration_ms) or duration_ms < 0:
                raise ValueError("duration_ms must be finite and non-negative")
            raw_at = data.get("at", "")
            if raw_at is None:
                raw_at = ""
            if not isinstance(raw_at, str):
                raise TypeError("at must be a string")
            raw_prev = data.get("prev")
            if raw_prev is None:
                raw_prev = ""
            if not isinstance(raw_prev, str):
                raise TypeError("prev must be a string")
            raw_hash = data.get("hash")
            if raw_hash is None:
                raw_hash = ""
            if not isinstance(raw_hash, str):
                raise TypeError("hash must be a string")
            return cls(
                seq=raw_seq,
                tool=raw_tool,
                args_hash=raw_args_hash,
                args=data.get("args"),
                ok=raw_ok,
                result=data.get("result"),
                error=raw_error,
                duration_ms=duration_ms,
                at=raw_at,
                prev=raw_prev,
                hash=raw_hash,
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise CassetteFormatError(
                f"entry is invalid or missing required fields: {exc}"
            ) from exc


@dataclass
class Verification:
    """Result of checking a cassette's integrity chain."""

    ok: bool
    entries: int
    broken_at: int | None = None
    message: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "entries": self.entries,
            "broken_at": self.broken_at,
            "message": self.message,
        }


class Cassette:
    """An ordered set of recorded calls plus its integrity chain."""

    def __init__(
        self,
        entries: list[Entry] | None = None,
        meta: dict[str, Any] | None = None,
        created_at: str | None = None,
    ) -> None:
        self.entries: list[Entry] = list(entries or [])
        self.meta: dict[str, Any] = dict(meta or {})
        self.created_at = created_at or utcnow()
        self.tail_hash: str = self.entries[-1].hash if self.entries else GENESIS

    def __len__(self) -> int:
        return len(self.entries)

    def __iter__(self) -> Iterator[Entry]:
        return iter(self.entries)

    @property
    def last_hash(self) -> str:
        return self.entries[-1].hash if self.entries else GENESIS

    def append(self, entry: Entry) -> Entry:
        entry.seal(self.last_hash)
        self.entries.append(entry)
        self.tail_hash = entry.hash
        return entry

    def verify(self) -> Verification:
        """Recompute the chain and the tail hash."""
        prev = GENESIS
        for index, entry in enumerate(self.entries):
            if entry.seq != index:
                return Verification(
                    False, len(self.entries), index, f"entry {index} has seq {entry.seq}"
                )
            if entry.prev != prev:
                return Verification(
                    False,
                    len(self.entries),
                    index,
                    f"entry {index} does not link to its predecessor",
                )
            if not entry.hash:
                return Verification(
                    False,
                    len(self.entries),
                    index,
                    f"entry {index} is missing its hash",
                )
            expected = digest({"prev": entry.prev, "body": entry.body()})
            if entry.hash != expected:
                return Verification(
                    False,
                    len(self.entries),
                    index,
                    f"entry {index} content does not match its hash",
                )
            prev = entry.hash
        if not self.tail_hash:
            return Verification(
                False,
                len(self.entries),
                len(self.entries),
                "tail hash is missing",
            )
        if self.tail_hash != prev:
            return Verification(
                False,
                len(self.entries),
                len(self.entries),
                "tail hash does not match the chain: entries were added or removed "
                "after the cassette was written",
            )
        return Verification(True, len(self.entries), None, "chain intact")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": SCHEMA,
            "created_at": self.created_at,
            "meta": self.meta,
            "tail_hash": self.tail_hash,
            "entries": [entry.to_dict() for entry in self.entries],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Cassette:
        if not isinstance(data, dict):
            raise CassetteFormatError("cassette must be a JSON object")
        if data.get("schema") != SCHEMA:
            raise CassetteFormatError(f"unsupported cassette schema: {data.get('schema')!r}")
        raw_entries = data.get("entries", [])
        if raw_entries is None:
            raw_entries = []
        if not isinstance(raw_entries, list):
            raise CassetteFormatError("cassette 'entries' must be a list")
        raw_meta = data.get("meta", {})
        if raw_meta is None:
            raw_meta = {}
        if not isinstance(raw_meta, dict):
            raise CassetteFormatError("cassette 'meta' must be a JSON object")
        raw_created = data.get("created_at")
        if raw_created is not None and not isinstance(raw_created, str):
            raise CassetteFormatError("cassette 'created_at' must be a string")
        entries = [Entry.from_dict(item) for item in raw_entries]
        cassette = cls(entries=entries, meta=raw_meta, created_at=raw_created)
        raw_tail = data.get("tail_hash")
        if raw_tail is None:
            cassette.tail_hash = ""
        elif not isinstance(raw_tail, str):
            raise CassetteFormatError("cassette 'tail_hash' must be a string")
        else:
            cassette.tail_hash = raw_tail
        return cassette

    @classmethod
    def load(cls, path: str | Path) -> Cassette:
        try:
            text = Path(path).read_text(encoding="utf-8")
        except UnicodeDecodeError as exc:
            raise CassetteFormatError(f"{path} is not valid UTF-8: {exc}") from exc
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise CassetteFormatError(f"{path} is not valid JSON: {exc}") from exc
        return cls.from_dict(data)

    def save(self, path: str | Path) -> Path:
        target = Path(path)
        parent = target.parent if target.parent and str(target.parent) != "" else Path(".")
        parent.mkdir(parents=True, exist_ok=True)
        self.tail_hash = self.last_hash
        payload = (
            json.dumps(self.to_dict(), indent=2, ensure_ascii=False, default=_json_default) + "\n"
        )
        fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=parent)
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, target)
        except BaseException:
            tmp_path.unlink(missing_ok=True)
            raise
        return target
