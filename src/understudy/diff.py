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
            detail = f"expected {left_args}, got {right_args}"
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
                f"expected {canonical(left.result)}, got {canonical(right.result)}",
            )
        )
        return
    if not left.ok and canonical(left.error) != canonical(right.error):
        report.changes.append(
            Change(
                index,
                "error",
                right.tool,
                f"expected {canonical(left.error)}, got {canonical(right.error)}",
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
