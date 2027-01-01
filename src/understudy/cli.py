"""Command line interface: verify, show, diff and run a cassette."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

from .cassette import Cassette, CassetteFormatError
from .diff import compare

EXIT_OK = 0
EXIT_BROKEN = 1
EXIT_USAGE = 2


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
    tools: dict[str, int] = {}
    failed = 0
    for entry in cassette:
        tools[entry.tool] = tools.get(entry.tool, 0) + 1
        failed += 0 if entry.ok else 1
    summary = {
        "path": args.cassette,
        "created_at": cassette.created_at,
        "calls": len(cassette),
        "failed": failed,
        "tools": tools,
        "tail_hash": cassette.tail_hash,
        "meta": cassette.meta,
        "verified": cassette.verify().ok,
    }
    if args.json:
        print(json.dumps(summary, indent=2))
        return EXIT_OK
    print(f"{summary['path']}")
    print(f"  created  {summary['created_at']}")
    print(f"  calls    {summary['calls']} ({summary['failed']} recorded failures)")
    listing = ", ".join(f"{name} x{count}" for name, count in sorted(tools.items())) or "none"
    print(f"  tools    {listing}")
    print(f"  verified {'yes' if summary['verified'] else 'no'}")
    return EXIT_OK


def _cmd_diff(args: argparse.Namespace) -> int:
    report = compare(_load(args.baseline), _load(args.candidate))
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
        print(f"{report.identical_calls} identical, {len(report.changes)} changed")
    return EXIT_OK if not report.drifted or args.allow_drift else EXIT_BROKEN


def _cmd_run(args: argparse.Namespace) -> int:
    command = list(args.command)
    if command and command[0] == "--":
        command = command[1:]
    if not command:
        print("nothing to run: pass a command after --", file=sys.stderr)
        return EXIT_USAGE
    environ = dict(os.environ)
    environ["UNDERSTUDY_CASSETTE"] = str(Path(args.cassette))
    environ["UNDERSTUDY_MODE"] = args.mode
    if args.redact:
        environ["UNDERSTUDY_REDACT"] = args.redact
    if args.overwrite:
        environ["UNDERSTUDY_OVERWRITE"] = "1"
    completed = subprocess.run(command, env=environ, check=False)
    return completed.returncode


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="understudy", description="Record tool calls once, replay them deterministically."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    verify = sub.add_parser("verify", help="check a cassette's integrity chain")
    verify.add_argument("cassette")
    verify.add_argument("--json", action="store_true")
    verify.set_defaults(func=_cmd_verify)

    show = sub.add_parser("show", help="summarise a cassette")
    show.add_argument("cassette")
    show.add_argument("--json", action="store_true")
    show.set_defaults(func=_cmd_show)

    diff = sub.add_parser("diff", help="compare two cassettes")
    diff.add_argument("baseline")
    diff.add_argument("candidate")
    diff.add_argument("--json", action="store_true")
    diff.add_argument("--allow-drift", action="store_true", help="exit 0 even when the runs differ")
    diff.set_defaults(func=_cmd_diff)

    run = sub.add_parser("run", help="run a command with a cassette attached")
    run.add_argument("--mode", choices=("record", "replay", "auto", "off"), default="auto")
    run.add_argument("--cassette", required=True)
    run.add_argument("--redact", default="", help="extra argument keys to scrub, comma separated")
    run.add_argument("--overwrite", action="store_true")
    run.add_argument("command", nargs=argparse.REMAINDER)
    run.set_defaults(func=_cmd_run)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (CassetteFormatError, FileNotFoundError) as exc:
        print(f"understudy: {exc}", file=sys.stderr)
        return EXIT_USAGE


if __name__ == "__main__":
    raise SystemExit(main())
