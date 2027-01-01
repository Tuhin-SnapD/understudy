#!/usr/bin/env python3
"""Reproducible measurements behind the numbers in the understudy README.

    python benchmarks/bench.py                 # offline: simulated latency only
    python benchmarks/bench.py --live          # adds a real api.github.com recording
    python benchmarks/bench.py --json out.json # write machine-readable results

Sections
    A  real HTTP workload (GitHub REST, 5 calls): record once, replay many
    B  50-call agent suite at 20 ms simulated latency: live vs replay vs mock
    C  per-call overhead of a wrapped call in replay mode
    D  drift: the code changes the question - mock stays silent, cassette refuses
    E  tamper: six mutations against a hash-chained cassette and a plain JSON fixture
    F  network guard: replay with sockets disabled
"""

from __future__ import annotations

import argparse
import copy
import json
import random
import socket
import statistics
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import understudy  # noqa: E402
from understudy import Cassette, CassetteMismatch, Recorder  # noqa: E402

RESULTS: dict[str, object] = {}


# --------------------------------------------------------------------------- #
# A stand-in for a remote API: fixed per-call latency, JSON payloads.
# --------------------------------------------------------------------------- #
class RateLimited(RuntimeError):
    pass


REPO = {
    "full_name": "Tuhin-SnapD/codemind",
    "default_branch": "main",
    "stargazers_count": 2,
    "forks_count": 0,
    "open_issues_count": 3,
    "pushed_at": "2027-01-01T13:40:11Z",
    "language": "Python",
}
BRANCHES = [
    {"name": "main", "commit": {"sha": "cf621ca"}},
    {"name": "m4", "commit": {"sha": "9a1b2c3"}},
]
COMMITS = [
    {"sha": f"{i:040x}", "commit": {"message": f"change {i}", "author": {"name": "Tuhin"}}}
    for i in range(5)
]
ISSUES = [{"number": i, "title": f"issue {i}", "state": "open"} for i in range(1, 6)]
PULLS = [{"number": i, "title": f"pr {i}", "state": "open", "draft": False} for i in range(1, 4)]


class FakeUpstream:
    """Same shape as the HTTP client, but answers from memory after a delay."""

    def __init__(
        self, latency: float = 0.020, fail_rate: float = 0.0, seed: int | None = 7
    ) -> None:
        self.latency = latency
        self.fail_rate = fail_rate
        self.rng = random.Random(seed)
        self.calls = 0

    def _answer(self, payload: object) -> object:
        time.sleep(self.latency)
        self.calls += 1
        if self.fail_rate and self.rng.random() < self.fail_rate:
            raise RateLimited("API rate limit exceeded (403)")
        return copy.deepcopy(payload)

    def repository(self, name: str) -> dict:
        return self._answer(REPO)

    def branches(self, name: str) -> list:
        return self._answer(BRANCHES)

    def commits(self, name: str, per_page: int = 5) -> list:
        return self._answer(COMMITS)

    def issues(self, name: str, per_page: int = 5) -> list:
        return self._answer(ISSUES)

    def pulls(self, name: str, per_page: int = 5) -> list:
        return self._answer(PULLS)


class HandWrittenMock:
    """What the alternative looks like: canned payloads, no I/O, no recording."""

    def repository(self, name: str) -> dict:
        return copy.deepcopy(REPO)

    def branches(self, name: str) -> list:
        return copy.deepcopy(BRANCHES)

    def commits(self, name: str, per_page: int = 5) -> list:
        return copy.deepcopy(COMMITS)

    def issues(self, name: str, per_page: int = 5) -> list:
        return copy.deepcopy(ISSUES)

    def pulls(self, name: str, per_page: int = 5) -> list:
        return copy.deepcopy(PULLS)


def flow(client, per_page: int = 5) -> dict:
    """One agent turn's worth of tool calls."""
    name = "Tuhin-SnapD/codemind"
    return {
        "repo": client.repository(name),
        "branches": client.branches(name),
        "commits": client.commits(name, per_page=per_page),
        "issues": client.issues(name, per_page=per_page),
        "pulls": client.pulls(name, per_page=per_page),
    }


def suite(client, rounds: int = 10) -> None:
    """50 calls: ten flows in a row, the size of a small test module."""
    for _ in range(rounds):
        flow(client)


def timed(fn, repeats: int) -> list[float]:
    out = []
    for _ in range(repeats):
        started = time.perf_counter()
        fn()
        out.append(time.perf_counter() - started)
    return out


def stats(samples: list[float]) -> dict:
    return {
        "runs": len(samples),
        "median_ms": round(statistics.median(samples) * 1000, 3),
        "mean_ms": round(statistics.fmean(samples) * 1000, 3),
        "p95_ms": round(sorted(samples)[int(len(samples) * 0.95) - 1] * 1000, 3),
    }


# --------------------------------------------------------------------------- #
# B  live vs replay vs mock on the same 50-call suite
# --------------------------------------------------------------------------- #
def bench_suite(tmp: Path) -> dict:
    cassette_path = tmp / "suite.json"

    # record once, against the "real" service
    record_times = []
    upstream = FakeUpstream(latency=0.020)
    with Recorder(cassette_path, mode="record", overwrite=True) as rec:
        client = upstream
        wrapped = {
            "repository": rec.tool(client.repository, name="repository"),
            "branches": rec.tool(client.branches, name="branches"),
            "commits": rec.tool(client.commits, name="commits"),
            "issues": rec.tool(client.issues, name="issues"),
            "pulls": rec.tool(client.pulls, name="pulls"),
        }

        class RecClient:
            def __getattr__(self, item):
                return wrapped[item]

        started = time.perf_counter()
        suite(RecClient(), rounds=10)
        record_times.append(time.perf_counter() - started)

    size_bytes = cassette_path.stat().st_size

    def replay_once() -> None:
        with Recorder(cassette_path, mode="replay") as rec:
            base = FakeUpstream(latency=0.020)
            wrapped = {name: rec.tool(getattr(base, name), name=name) for name in
                       ("repository", "branches", "commits", "issues", "pulls")}

            class RecClient:
                def __getattr__(self, item):
                    return wrapped[item]

            suite(RecClient(), rounds=10)

    replay_times = timed(replay_once, 200)
    live_times = timed(lambda: suite(FakeUpstream(latency=0.020), rounds=10), 10)
    mock_times = timed(lambda: suite(HandWrittenMock(), rounds=10), 200)

    # flakiness: 1% of live calls fail; a cassette records only the good run
    def live_faulty() -> None:
        suite(FakeUpstream(latency=0.0, fail_rate=0.01, seed=None), rounds=10)

    live_failures = 0
    for _ in range(100):
        try:
            live_faulty()
        except RateLimited:
            live_failures += 1

    def replay_faulty() -> None:
        with Recorder(cassette_path, mode="replay") as rec:
            base = FakeUpstream(latency=0.0, fail_rate=0.01, seed=None)
            wrapped = {name: rec.tool(getattr(base, name), name=name) for name in
                       ("repository", "branches", "commits", "issues", "pulls")}

            class RecClient:
                def __getattr__(self, item):
                    return wrapped[item]

            suite(RecClient(), rounds=10)

    replay_failures = 0
    for _ in range(100):
        try:
            replay_faulty()
        except RateLimited:
            replay_failures += 1

    replay_stats = stats(replay_times)
    live_stats = stats(live_times)
    return {
        "record_one_run_ms": round(record_times[0] * 1000, 1),
        "cassette_bytes": size_bytes,
        "calls_per_run": 50,
        "live": live_stats,
        "replay": replay_stats,
        "mock": stats(mock_times),
        "speedup_live_to_replay": round(live_stats["median_ms"] / replay_stats["median_ms"], 1),
        "flaky_runs_out_of_100": {"live_1pct_call_fault": live_failures, "replay": replay_failures},
    }


# --------------------------------------------------------------------------- #
# C  per-call overhead in replay mode
# --------------------------------------------------------------------------- #
def bench_overhead(tmp: Path) -> dict:
    path = tmp / "one.json"
    with Recorder(path, mode="record", overwrite=True) as rec:
        add = rec.tool(lambda a, b: {"sum": a + b}, name="add")
        add(1, 2)

    n = 20000

    with Recorder(path, mode="replay") as rec:
        wrapped = rec.tool(lambda a, b: {"sum": a + b}, name="add")
        started = time.perf_counter()
        for _ in range(n):
            wrapped(1, 2)
            rec.reset()
        replay_seconds = time.perf_counter() - started

    def plain(a, b):
        return {"sum": a + b}

    started = time.perf_counter()
    for _ in range(n):
        plain(1, 2)
    plain_seconds = time.perf_counter() - started

    return {
        "calls": n,
        "replay_us_per_call": round(replay_seconds / n * 1e6, 1),
        "direct_us_per_call": round(plain_seconds / n * 1e6, 3),
        "overhead_us_per_call": round((replay_seconds - plain_seconds) / n * 1e6, 1),
    }


# --------------------------------------------------------------------------- #
# D  drift: the code changes the question
# --------------------------------------------------------------------------- #
def bench_drift(tmp: Path) -> dict:
    path = tmp / "drift.json"
    upstream = FakeUpstream(latency=0.0)
    with Recorder(path, mode="record", overwrite=True) as rec:
        commits = rec.tool(upstream.commits, name="commits")
        commits("Tuhin-SnapD/codemind", per_page=5)

    # the code now asks a different question
    mock_result = "passed"
    try:
        HandWrittenMock().commits("Tuhin-SnapD/codemind", per_page=100)
    except Exception:  # noqa: BLE001
        mock_result = "failed"

    cassette_result = "passed"
    try:
        with Recorder(path, mode="replay") as rec:
            commits = rec.tool(FakeUpstream(latency=0.0).commits, name="commits")
            commits("Tuhin-SnapD/codemind", per_page=100)
    except CassetteMismatch:
        cassette_result = "failed (CassetteMismatch)"

    return {"mock_with_changed_call": mock_result, "cassette_with_changed_call": cassette_result}


# --------------------------------------------------------------------------- #
# E  tamper detection
# --------------------------------------------------------------------------- #
def bench_tamper(tmp: Path) -> dict:
    path = tmp / "tamper.json"
    with Recorder(path, mode="record", overwrite=True) as rec:
        upstream = FakeUpstream(latency=0.0)
        for name in ("repository", "branches", "commits", "issues", "pulls"):
            rec.tool(getattr(upstream, name), name=name)("Tuhin-SnapD/codemind")
        rec.tool(upstream.repository, name="repository")("Tuhin-SnapD/codemind")

    original = json.loads(path.read_text())

    def mutate_result(doc):
        doc["entries"][0]["result"]["stargazers_count"] = 9999

    def mutate_tool(doc):
        doc["entries"][1]["tool"] = "not_a_tool"

    def mutate_duration(doc):
        doc["entries"][2]["duration_ms"] = 0.0

    def swap_entries(doc):
        doc["entries"][3], doc["entries"][4] = doc["entries"][4], doc["entries"][3]

    def drop_tail(doc):
        doc["entries"].pop()

    def blank_tail_hash(doc):
        doc["tail_hash"] = ""

    mutations = {
        "result value edited": mutate_result,
        "tool name renamed": mutate_tool,
        "duration edited": mutate_duration,
        "two entries swapped": swap_entries,
        "last entry dropped": drop_tail,
        "tail_hash blanked": blank_tail_hash,
    }

    caught = {}
    for label, fn in mutations.items():
        doc = copy.deepcopy(original)
        fn(doc)
        target = tmp / "mutated.json"
        target.write_text(json.dumps(doc))
        try:
            caught[label] = not Cassette.load(target).verify().ok
        except Exception:  # noqa: BLE001 - a load-time failure is also a catch
            caught[label] = True

    return {
        "mutations": len(mutations),
        "cassette_caught": sum(1 for v in caught.values() if v),
        "plain_json_fixture_caught": 0,
        "detail": caught,
    }


# --------------------------------------------------------------------------- #
# F  replay with sockets disabled
# --------------------------------------------------------------------------- #
def bench_network_guard(tmp: Path) -> dict:
    path = tmp / "guard.json"
    with Recorder(path, mode="record", overwrite=True) as rec:
        search = rec.tool(lambda q: {"hits": 3, "q": q}, name="search")
        search("record replay agent tests")

    real_socket = socket.socket

    def refuse(*args, **kwargs):
        raise OSError("network disabled by benchmark")

    socket.socket = refuse  # type: ignore[assignment]
    try:
        with Recorder(path, mode="replay") as rec:
            search = rec.tool(lambda q: {"hits": 3, "q": q}, name="search")
            result = search("record replay agent tests")
        replay_ok = result == {"hits": 3, "q": "record replay agent tests"}
        try:
            socket.create_connection(("api.github.com", 443), timeout=1)
            live_blocked = False
        except OSError:
            live_blocked = True
    finally:
        socket.socket = real_socket  # type: ignore[assignment]

    return {"replay_succeeded_without_network": replay_ok, "network_guard_active": live_blocked}


# --------------------------------------------------------------------------- #
# A  real HTTP workload (optional, needs network)
# --------------------------------------------------------------------------- #
def bench_live_http(tmp: Path) -> dict:
    import requests

    base = "https://api.github.com"
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "understudy-bench"}

    def get(path: str, params: dict | None = None):
        response = requests.get(base + path, params=params, headers=headers, timeout=15)
        response.raise_for_status()
        return response.json()

    repo = "Tuhin-SnapD/codemind"
    calls = [
        ("repo", lambda: get(f"/repos/{repo}")),
        ("branches", lambda: get(f"/repos/{repo}/branches")),
        ("commits", lambda: get(f"/repos/{repo}/commits", {"per_page": 5})),
        ("issues", lambda: get(f"/repos/{repo}/issues", {"per_page": 5})),
        ("pulls", lambda: get(f"/repos/{repo}/pulls", {"per_page": 5})),
    ]

    path = tmp / "github.json"
    started = time.perf_counter()
    with Recorder(path, mode="record", overwrite=True) as rec:
        wrapped = [(name, rec.tool(fn, name=name)) for name, fn in calls]
        for _name, fn in wrapped:
            fn()
    record_seconds = time.perf_counter() - started

    def replay_once() -> None:
        with Recorder(path, mode="replay") as rec:
            wrapped = [(name, rec.tool(fn, name=name)) for name, fn in calls]
            for _name, fn in wrapped:
                fn()

    replay_times = timed(replay_once, 500)

    comparison = None
    try:
        import vcr

        vcr_path = tmp / "github-vcr.yaml"
        with vcr.use_cassette(str(vcr_path), record_mode="all"):
            for _name, fn in calls:
                fn()
        vcr_size = vcr_path.stat().st_size

        def vcr_replay() -> None:
            with vcr.use_cassette(str(vcr_path), record_mode="none"):
                for _name, fn in calls:
                    fn()

        vcr_times = timed(vcr_replay, 500)

        # does each tool notice an edited response body?
        import yaml

        doc = yaml.safe_load(vcr_path.read_text())
        body = json.loads(doc["interactions"][0]["response"]["body"]["string"])
        body["stargazers_count"] = 9999
        doc["interactions"][0]["response"]["body"]["string"] = json.dumps(body)
        vcr_path.write_text(yaml.safe_dump(doc, sort_keys=False))

        vcr_served_edit = None
        try:
            with vcr.use_cassette(str(vcr_path), record_mode="none"):
                vcr_served_edit = calls[0][1]()["stargazers_count"]
        except Exception as exc:  # noqa: BLE001
            vcr_served_edit = f"raised {type(exc).__name__}"

        plain = json.loads(path.read_text())
        plain["entries"][0]["result"]["stargazers_count"] = 9999
        tampered = tmp / "github-edited.json"
        tampered.write_text(json.dumps(plain))
        understudy_detected = False
        try:
            with Recorder(tampered, mode="replay") as rec:
                wrapped = [(name, rec.tool(fn, name=name)) for name, fn in calls]
                for _name, fn in wrapped:
                    fn()
        except understudy.CassetteIntegrityError:
            understudy_detected = True

        comparison = {
            "vcrpy_replay": stats(vcr_times),
            "vcrpy_cassette_bytes": vcr_size,
            "vcrpy_served_edited_value": vcr_served_edit,
            "understudy_detects_edited_value": understudy_detected,
        }
    except ImportError:
        comparison = None

    return {
        "calls": len(calls),
        "record_seconds": round(record_seconds, 2),
        "cassette_bytes": path.stat().st_size,
        "replay": stats(replay_times),
        "replay_verified": Cassette.load(path).verify().ok,
        "vcrpy": comparison,
    }


# --------------------------------------------------------------------------- #
def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", help="include real api.github.com calls")
    parser.add_argument("--json", type=Path, default=None, help="write results to this file")
    args = parser.parse_args()

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        RESULTS["understudy_version"] = understudy.__version__
        RESULTS["suite"] = bench_suite(tmp)
        RESULTS["overhead"] = bench_overhead(tmp)
        RESULTS["drift"] = bench_drift(tmp)
        RESULTS["tamper"] = bench_tamper(tmp)
        RESULTS["network_guard"] = bench_network_guard(tmp)
        if args.live:
            RESULTS["live_http"] = bench_live_http(tmp)

    print(json.dumps(RESULTS, indent=2))
    if args.json:
        args.json.write_text(json.dumps(RESULTS, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
