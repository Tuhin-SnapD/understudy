"""Compare two cassettes and report where runs drifted apart."""

from __future__ import annotations

from collections.abc import Iterator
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


def _paths(left: Any, right: Any, path: str = "") -> Iterator[tuple[str, Any, Any]]:
    """Yield field-level differences as (path, left, right) triples."""
    if isinstance(left, dict) and isinstance(right, dict):
        for key in left:
            child = f"{path}.{key}" if path else str(key)
            if key in right:
                yield from _paths(left[key], right[key], child)
            else:
                yield child, left[key], _MISSING
        for key in right:
            if key not in left:
                yield f"{path}.{key}" if path else str(key), _MISSING, right[key]
    elif isinstance(left, list) and isinstance(right, list):
        for index in range(min(len(left), len(right))):
            yield from _paths(left[index], right[index], f"{path}[{index}]")
        for index in range(len(left), len(right)):
            yield f"{path}[{index}]", _MISSING, right[index]
        for index in range(len(right), len(left)):
            yield f"{path}[{index}]", left[index], _MISSING
    elif canonical(left) != canonical(right):
        yield path or "value", left, right


def _delta_detail(left: Any, right: Any, *, full: bool) -> str:
    """Count every changed path, formatting only those shown."""
    parts: list[str] = []
    omitted = 0
    for path, before, after in _paths(left, right):
        if not full and len(parts) >= _MAX_PATHS:
            omitted += 1
            continue
        if before is _MISSING:
            parts.append(f"+ {path} = {_short(after)}")
        elif after is _MISSING:
            parts.append(f"- {path} = {_short(before)}")
        else:
            parts.append(f"{path}: {_short(before)} -> {_short(after)}")
    if not parts:
        return f"expected {_short(left)}, got {_short(right)}"
    if omitted:
        parts.append(f"and {omitted}+ more")
    return "; ".join(parts)


def _compare_entries(
    index: int, left: Entry, right: Entry, report: DiffReport, *, full: bool
) -> None:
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
            detail = _delta_detail(left.args, right.args, full=full)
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
                _delta_detail(left.result, right.result, full=full),
            )
        )
        return
    if not left.ok and canonical(left.error) != canonical(right.error):
        report.changes.append(
            Change(
                index,
                "error",
                right.tool,
                _delta_detail(left.error, right.error, full=full),
            )
        )
        return
    report.identical_calls += 1


def compare(baseline: Cassette, candidate: Cassette, *, full: bool = False) -> DiffReport:
    """Diff two cassettes in order. Set full=True to show all changed paths per call."""
    report = DiffReport()
    shared = min(len(baseline), len(candidate))
    for index in range(shared):
        _compare_entries(
            index, baseline.entries[index], candidate.entries[index], report, full=full
        )
    for entry in candidate.entries[shared:]:
        report.added.append(f"{entry.seq}:{entry.tool}")
    for entry in baseline.entries[shared:]:
        report.removed.append(f"{entry.seq}:{entry.tool}")
    return report
