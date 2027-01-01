"""Command line interface: verify, show, diff and run a cassette."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

from . import __version__
from .cassette import Cassette, CassetteFormatError
from .diff import compare

EXIT_OK = 0
EXIT_BROKEN = 1
EXIT_USAGE = 2
EXIT_INTERRUPTED = 130


def _load(path: str) -> Cassette:
    return Cassette.load(path)


def _cmd_verify(args: argparse.Namespace) -> int:
    verification = _load(args.cassette).verify()
    if args.json:
        print(json.dumps(verification.to_dict(), indent=2))
    elif verification.ok:
        print(f"{args.cassette}: {verification.entries} calls, chain intact")
    else:
        print(
            f"{args.cassette}: BROKEN at call {verification.broken_at}: {verification.message}",
            file=sys.stderr,
        )
    return EXIT_OK if verification.ok else EXIT_BROKEN


def _cmd_show(args: argparse.Namespace) -> int:
    cassette = _load(args.cassette)
    verification = cassette.verify()
    tools: dict[str, int] = {}
    failed = 0
    total_duration_ms = 0.0
    for entry in cassette:
        tools[entry.tool] = tools.get(entry.tool, 0) + 1
        failed += 0 if entry.ok else 1
        total_duration_ms += entry.duration_ms
    summary = {
        "path": args.cassette,
        "created_at": cassette.created_at,
        "calls": len(cassette),
        "failed": failed,
        "tools": tools,
        "total_duration_ms": round(total_duration_ms, 3),
        "tail_hash": cassette.tail_hash,
        "meta": cassette.meta,
        "verified": verification.ok,
        "verification": verification.to_dict(),
    }
    if args.json:
        print(json.dumps(summary, indent=2))
        return EXIT_OK if verification.ok else EXIT_BROKEN
    print(f"{summary['path']}")
    print(f"  created  {summary['created_at']}")
    print(f"  calls    {summary['calls']} ({summary['failed']} recorded failures)")
    print(f"  duration {summary['total_duration_ms']:.3f} ms")
    listing = ", ".join(f"{name} x{count}" for name, count in sorted(tools.items())) or "none"
    print(f"  tools    {listing}")
    if verification.ok:
        status = "yes"
    else:
        status = f"no (call {verification.broken_at}: {verification.message})"
    print(f"  verified {status}")
    return EXIT_OK if verification.ok else EXIT_BROKEN


def _cmd_diff(args: argparse.Namespace) -> int:
    report = compare(_load(args.baseline), _load(args.candidate), full=args.full)
    if args.json:
        print(json.dumps(report.to_dict(), indent=2))
    else:
        if not report.drifted:
            print(f"no drift across {report.identical_calls} calls")
        for change in report.changes:
            print(f"call {change.seq} {change.kind} {change.tool}: {change.detail}")
        for added in report.added:
            print(f"added   {added}")
        for removed in report.removed:
            print(f"removed {removed}")
        parts = [f"{report.identical_calls} identical", f"{len(report.changes)} changed"]
        if report.added:
            parts.append(f"{len(report.added)} added")
        if report.removed:
            parts.append(f"{len(report.removed)} removed")
        print(", ".join(parts))
    return EXIT_OK if not report.drifted or args.allow_drift else EXIT_BROKEN


def _cmd_run(args: argparse.Namespace) -> int:
    command = list(args.command)
    if command and command[0] == "--":
        command = command[1:]
    if not command:
        print("nothing to run: pass a command after --", file=sys.stderr)
        return EXIT_USAGE
    environ = dict(os.environ)
    environ["UNDERSTUDY_CASSETTE"] = str(Path(args.cassette).resolve())
    environ["UNDERSTUDY_MODE"] = args.mode
    if args.redact:
        environ["UNDERSTUDY_REDACT"] = args.redact
    else:
        environ.pop("UNDERSTUDY_REDACT", None)
    if args.overwrite:
        environ["UNDERSTUDY_OVERWRITE"] = "1"
    else:
        environ.pop("UNDERSTUDY_OVERWRITE", None)
    completed = subprocess.run(command, env=environ, check=False)
    return completed.returncode


def _cmd_ui(args: argparse.Namespace) -> int:
    from .server import serve

    return serve(host=args.host, port=args.port, root=args.dir, open_browser=not args.no_open)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="understudy",
        description="Record tool calls once, replay them deterministically.",
        epilog=(
            "Exit codes: 0 intact/success, 1 verification or drift failure, "
            "2 usage or load error."
        ),
    )
    parser.add_argument("--version", action="version", version=f"understudy {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    verify = sub.add_parser("verify", help="check a cassette's integrity chain")
    verify.add_argument("cassette")
    verify.add_argument("--json", action="store_true")
    verify.set_defaults(func=_cmd_verify)

    show = sub.add_parser(
        "show",
        help="summarise a cassette (exit 1 when verification fails)",
        description=(
            "Summarise a cassette. Exits 1 when its integrity chain fails verification, "
            "matching verify; 2 on usage or load errors."
        ),
    )
    show.add_argument("cassette")
    show.add_argument("--json", action="store_true")
    show.set_defaults(func=_cmd_show)

    diff = sub.add_parser("diff", help="compare two cassettes")
    diff.add_argument("baseline")
    diff.add_argument("candidate")
    diff.add_argument("--json", action="store_true")
    diff.add_argument("--full", action="store_true", help="show every changed path per call")
    diff.add_argument("--allow-drift", action="store_true", help="exit 0 even when the runs differ")
    diff.set_defaults(func=_cmd_diff)

    run = sub.add_parser("run", help="run a command with a cassette attached")
    run.add_argument("--mode", choices=("record", "replay", "auto", "off"), default="auto")
    run.add_argument("--cassette", required=True)
    run.add_argument("--redact", default="", help="extra argument keys to scrub, comma separated")
    run.add_argument("--overwrite", action="store_true")
    run.add_argument("command", nargs=argparse.REMAINDER)
    run.set_defaults(func=_cmd_run)

    ui = sub.add_parser("ui", help="launch the interactive local web UI")
    ui.add_argument("--host", default="127.0.0.1", help="bind address (default: 127.0.0.1)")
    ui.add_argument("--port", type=int, default=8765, help="port to listen on (default: 8765)")
    ui.add_argument("--dir", default=".", help="directory to scan for cassette JSON files")
    ui.add_argument(
        "--no-open", action="store_true", help="do not open a browser tab automatically"
    )
    ui.set_defaults(func=_cmd_ui)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except KeyboardInterrupt:
        return EXIT_INTERRUPTED
    except (CassetteFormatError, OSError, ValueError) as exc:
        print(f"understudy: {exc}", file=sys.stderr)
        return EXIT_USAGE


if __name__ == "__main__":
    raise SystemExit(main())
