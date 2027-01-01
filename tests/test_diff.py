from understudy import Cassette, Entry, compare
from understudy.cassette import digest


def build(rows):
    cassette = Cassette()
    for index, (tool, args, result) in enumerate(rows):
        cassette.append(
            Entry(
                seq=index,
                tool=tool,
                args_hash=digest({"args": [args], "kwargs": {}}),
                args=args,
                result=result,
            )
        )
    return cassette


def test_identical_runs_have_no_drift():
    report = compare(
        build([("search", "q", "a"), ("fetch", "u", "b")]),
        build([("search", "q", "a"), ("fetch", "u", "b")]),
    )
    assert not report.drifted
    assert report.identical_calls == 2
    assert report.to_dict()["changes"] == []


def test_changed_result_is_reported():
    report = compare(build([("search", "q", "a")]), build([("search", "q", "different")]))
    assert report.drifted
    change = report.changes[0]
    assert change.kind == "result" and change.seq == 0 and change.tool == "search"


def test_changed_arguments_are_reported():
    report = compare(build([("search", "q", "a")]), build([("search", "other", "a")]))
    assert report.changes[0].kind == "args"


def test_changed_tool_is_reported():
    report = compare(build([("search", "q", "a")]), build([("lookup", "q", "a")]))
    assert report.changes[0].kind == "tool"


def test_longer_and_shorter_runs_report_added_and_removed():
    baseline = build([("a", 1, 1), ("b", 2, 2), ("c", 3, 3)])
    candidate = build([("a", 1, 1)])
    report = compare(baseline, candidate)
    assert report.removed == ["1:b", "2:c"]
    assert report.added == []

    report = compare(candidate, baseline)
    assert report.added == ["1:b", "2:c"]


def test_redacted_arg_hash_drift_is_explained():
    left = Cassette()
    left.append(
        Entry(
            seq=0,
            tool="call",
            args_hash="1" * 64,
            args={"api_key": "[redacted]"},
            result="ok",
        )
    )
    right = Cassette()
    right.append(
        Entry(
            seq=0,
            tool="call",
            args_hash="9" * 64,
            args={"api_key": "[redacted]"},
            result="ok",
        )
    )
    report = compare(left, right)
    assert report.drifted
    assert "redacted argument changed" in report.changes[0].detail


def test_changed_result_reports_the_field_that_moved():
    report = compare(
        build([("repo", "x", {"full_name": "a/b", "stargazers_count": 2})]),
        build([("repo", "x", {"full_name": "a/b", "stargazers_count": 9})]),
    )
    detail = report.changes[0].detail
    assert "stargazers_count" in detail
    assert "2 -> 9" in detail
    assert "full_name" not in detail


def test_added_and_removed_fields_are_marked():
    report = compare(
        build([("repo", "x", {"a": 1, "gone": True})]),
        build([("repo", "x", {"a": 1, "new": "yes"})]),
    )
    detail = report.changes[0].detail
    assert "- gone" in detail and "+ new" in detail


def test_full_diff_shows_every_changed_path():
    left = build([("fetch", "x", {f"field{i}": 0 for i in range(8)})])
    right = build([("fetch", "x", {f"field{i}": 1 for i in range(8)})])
    summary = compare(left, right).changes[0].detail
    assert summary.endswith("and 3+ more")
    assert "field4" in summary and "field5" not in summary
    detail = compare(left, right, full=True).changes[0].detail
    assert detail == "; ".join(f"field{i}: 0 -> 1" for i in range(8))


def test_full_diff_includes_nested_argument_changes():
    left = build([("lookup", {"ids": list(range(7))}, None)])
    right = build([("lookup", {"ids": []}, None)])
    detail = compare(left, right, full=True).changes[0].detail
    assert "- ids[6] = 6" in detail
    assert "more" not in detail
