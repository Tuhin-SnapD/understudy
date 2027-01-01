"""Compare two cassettes and report where runs drifted apart."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .cassette import Cassette, Entry, canonical


@dataclass
class Change:
    """One difference between two recorded runs."""

    seq: int
    kind: str
    tool: str
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"seq": self.seq, "kind": self.kind, "tool": self.tool, "detail": self.detail}


@dataclass
class DiffReport:
    """Result of comparing a baseline cassette with a candidate."""

    changes: list[Change] = field(default_factory=list)
    identical_calls: int = 0
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)

    @property
    def drifted(self) -> bool:
        return bool(self.changes or self.added or self.removed)

    def to_dict(self) -> dict[str, Any]:
        return {
            "drifted": self.drifted,
            "identical_calls": self.identical_calls,
            "added": self.added,
            "removed": self.removed,
            "changes": [change.to_dict() for change in self.changes],
        }


_MISSING = object()
_MAX_PATHS = 5
_MAX_VALUE = 60


def _short(value: Any) -> str:
    text = canonical(value)
    return text if len(text) <= _MAX_VALUE else text[: _MAX_VALUE - 1] + "…"


def _paths(left: Any, right: Any, path: str = "", out: list[tuple[str, Any, Any]] | None = None,
           limit: int = _MAX_PATHS) -> list[tuple[str, Any, Any]]:
    """Field-level differences between two values, as (path, left, right) triples."""
    if out is None:
        out = []
    if len(out) >= limit:
        return out
    if isinstance(left, dict) and isinstance(right, dict):
        for key in left:
            if len(out) >= limit:
                return out
            child = f"{path}.{key}" if path else str(key)
            if key in right:
                _paths(left[key], right[key], child, out, limit)
            else:
                out.append((child, left[key], _MISSING))
        for key in right:
            if len(out) >= limit:
                return out
            if key not in left:
                out.append((f"{path}.{key}" if path else str(key), _MISSING, right[key]))
        return out
    if isinstance(left, list) and isinstance(right, list):
        for index in range(min(len(left), len(right))):
            if len(out) >= limit:
                return out
            _paths(left[index], right[index], f"{path}[{index}]", out, limit)
        for index in range(len(left), len(right)):
            if len(out) >= limit:
                return out
            out.append((f"{path}[{index}]", _MISSING, right[index]))
        for index in range(len(right), len(left)):
            if len(out) >= limit:
                return out
            out.append((f"{path}[{index}]", left[index], _MISSING))
        return out
    if canonical(left) != canonical(right):
        out.append((path or "value", left, right))
    return out


def _delta_detail(left: Any, right: Any) -> str:
    """Say which fields moved, instead of printing two whole payloads."""
    found = _paths(left, right, limit=_MAX_PATHS + 1)
    if not found:
        return f"expected {_short(left)}, got {_short(right)}"
    parts: list[str] = []
    for path, before, after in found[:_MAX_PATHS]:
        if before is _MISSING:
            parts.append(f"+ {path} = {_short(after)}")
        elif after is _MISSING:
            parts.append(f"- {path} = {_short(before)}")
        else:
            parts.append(f"{path}: {_short(before)} -> {_short(after)}")
    if len(found) > _MAX_PATHS:
        parts.append(f"and {len(found) - _MAX_PATHS}+ more")
    return "; ".join(parts)


def _compare_entries(index: int, left: Entry, right: Entry, report: DiffReport) -> None:
    if left.tool != right.tool:
        report.changes.append(Change(index, "tool", right.tool, f"{left.tool} -> {right.tool}"))
        return
    if left.args_hash != right.args_hash:
        left_args = canonical(left.args)
        right_args = canonical(right.args)
        if left_args == right_args:
            detail = (
                f"redacted argument changed "
                f"(args_hash {left.args_hash[:12]} -> {right.args_hash[:12]})"
            )
        else:
            detail = _delta_detail(left.args, right.args)
        report.changes.append(Change(index, "args", right.tool, detail))
        return
    if left.ok != right.ok:
        report.changes.append(Change(index, "status", right.tool, f"ok {left.ok} -> {right.ok}"))
        return
    if left.ok and canonical(left.result) != canonical(right.result):
        report.changes.append(
            Change(
                index,
                "result",
                right.tool,
                _delta_detail(left.result, right.result),
            )
        )
        return
    if not left.ok and canonical(left.error) != canonical(right.error):
        report.changes.append(
            Change(
                index,
                "error",
                right.tool,
                _delta_detail(left.error, right.error),
            )
        )
        return
    report.identical_calls += 1


def compare(baseline: Cassette, candidate: Cassette) -> DiffReport:
    """Diff two cassettes call by call, in order."""
    report = DiffReport()
    shared = min(len(baseline), len(candidate))
    for index in range(shared):
        _compare_entries(index, baseline.entries[index], candidate.entries[index], report)
    for entry in candidate.entries[shared:]:
        report.added.append(f"{entry.seq}:{entry.tool}")
    for entry in baseline.entries[shared:]:
        report.removed.append(f"{entry.seq}:{entry.tool}")
    return report
