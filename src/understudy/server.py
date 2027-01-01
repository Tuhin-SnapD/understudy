"""Localhost HTTP server and JSON API for the understudy interactive UI.

No third-party dependencies: built entirely on Python's standard library.
Binds to 127.0.0.1 by default and strictly prevents path traversal outside the
configured root directory. All interactive labs run purely in memory and never
modify cassettes on disk.
"""

from __future__ import annotations

import json
import mimetypes
import os
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from . import __version__
from .cassette import (
    DEFAULT_SECRET_KEYS,
    DEFAULT_SECRET_PATTERNS,
    GENESIS,
    REDACTED,
    SCHEMA,
    Cassette,
    CassetteFormatError,
    Redactor,
    args_digest,
    digest,
)
from .diff import compare
from .recorder import (
    MODES,
    CassetteExhausted,
    CassetteIntegrityError,
    CassetteMismatch,
    RecordedError,
    Recorder,
)

UI_DIR = Path(__file__).with_name("ui")
MAX_BODY_BYTES = 2 * 1024 * 1024  # 2 MiB
MAX_SCAN_FILES = 200
MAX_FILE_BYTES = 5 * 1024 * 1024  # 5 MiB

SKIP_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".venv",
        "venv",
        "env",
        "node_modules",
        "__pycache__",
        ".pytest_cache",
        ".ruff_cache",
        ".mypy_cache",
        "dist",
        "build",
    }
)

STATIC_ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "application/javascript; charset=utf-8"),
}

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": (
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self'; "
        "img-src 'self' data:; "
        "font-src 'self'; "
        "connect-src 'self'; "
        "base-uri 'none'; "
        "form-action 'none'; "
        "frame-ancestors 'none'"
    ),
    "Cache-Control": "no-store",
}


class _BadRequestError(ValueError):
    """Client sent an invalid request payload or parameter."""


class _PayloadTooLargeError(ValueError):
    """Request body exceeded MAX_BODY_BYTES."""


class _ForbiddenError(PermissionError):
    """Requested path escapes the configured root directory."""


def _safe_resolve_cassette(root: Path, rel_path: str) -> Path:
    if not rel_path or "\x00" in rel_path:
        raise _BadRequestError("missing or invalid cassette path")
    candidate = (root / rel_path).resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise _ForbiddenError("path is outside the configured workspace directory") from exc
    if candidate.suffix.lower() != ".json":
        raise _BadRequestError("only .json cassette files can be loaded")
    if not candidate.is_file():
        raise FileNotFoundError(f"cassette not found: {rel_path}")
    if candidate.stat().st_size > MAX_FILE_BYTES:
        raise _PayloadTooLargeError("cassette file exceeds 5 MiB limit")
    return candidate


def _entry_diagnostics(cassette: Cassette) -> list[dict[str, Any]]:
    prev = GENESIS
    diagnostics: list[dict[str, Any]] = []
    for index, entry in enumerate(cassette.entries):
        expected_hash = digest({"prev": entry.prev, "body": entry.body()})
        issues: list[str] = []
        if entry.seq != index:
            issues.append(f"seq is {entry.seq}, expected {index}")
        if entry.prev != prev:
            issues.append("prev hash does not match predecessor")
        if not entry.hash:
            issues.append("entry hash is missing")
        elif entry.hash != expected_hash:
            issues.append("content hash mismatch")
        diagnostics.append(
            {
                "index": index,
                "seq": entry.seq,
                "tool": entry.tool,
                "ok": not issues,
                "issues": issues,
                "expected_prev": prev,
                "expected_hash": expected_hash,
                "actual_prev": entry.prev,
                "actual_hash": entry.hash,
            }
        )
        prev = entry.hash
    return diagnostics


def _cassette_summary(root: Path, path: Path) -> dict[str, Any] | None:
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            return None
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(raw, dict) or raw.get("schema") != SCHEMA:
        return None
    rel = path.relative_to(root).as_posix()
    try:
        cassette = Cassette.from_dict(raw)
        verification = cassette.verify()
    except CassetteFormatError as exc:
        return {
            "path": rel,
            "name": path.name,
            "valid_format": False,
            "error": str(exc),
            "calls": 0,
            "failed": 0,
            "verified": False,
            "broken_at": 0,
            "tools": {},
            "created_at": "",
            "tail_hash": "",
        }
    tools: dict[str, int] = {}
    failed = 0
    total_duration_ms = 0.0
    for entry in cassette:
        tools[entry.tool] = tools.get(entry.tool, 0) + 1
        failed += 0 if entry.ok else 1
        total_duration_ms += entry.duration_ms
    return {
        "path": rel,
        "name": path.name,
        "valid_format": True,
        "calls": len(cassette),
        "failed": failed,
        "verified": verification.ok,
        "broken_at": verification.broken_at,
        "message": verification.message,
        "tools": tools,
        "total_duration_ms": round(total_duration_ms, 3),
        "created_at": cassette.created_at,
        "tail_hash": cassette.tail_hash,
    }


def scan_cassettes(root: Path) -> list[dict[str, Any]]:
    """Find cassette JSON files inside ``root`` without descending into ignored dirs."""
    found: list[dict[str, Any]] = []
    scanned = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for filename in sorted(filenames):
            if not filename.lower().endswith(".json"):
                continue
            scanned += 1
            if scanned > MAX_SCAN_FILES:
                return found
            summary = _cassette_summary(root, Path(dirpath) / filename)
            if summary is not None:
                found.append(summary)
    return found


def _default_sim_result(tool: str, args: list[Any], kwargs: dict[str, Any], step: int) -> Any:
    if tool == "lookup_order":
        order_id = str(args[0] if args else kwargs.get("order_id", "ORD-1042"))
        return {"id": order_id, "status": "shipped", "eta_days": 2 + (step % 3)}
    if tool == "refund_policy":
        topic = str(args[0] if args else kwargs.get("topic", "returns"))
        return {"topic": topic, "window_days": 30, "restocking_fee": False}
    if tool == "get_weather":
        city = str(args[0] if args else kwargs.get("city", "Pune"))
        return {"city": city, "temp_c": 26 + (len(city) % 9), "condition": "clear"}
    if tool == "fetch_profile":
        user = str(kwargs.get("user", args[0] if args else "alice"))
        return {"user": user, "tier": "pro", "active": True}
    return {"tool": tool, "args": args, "kwargs": kwargs, "step": step, "ok": True}


def _simulate_run(payload: dict[str, Any]) -> dict[str, Any]:
    mode = str(payload.get("mode", "record")).strip().lower()
    if mode not in MODES:
        raise _BadRequestError(f"mode must be one of {MODES}, got {mode!r}")
    raw_calls = payload.get("calls")
    if not isinstance(raw_calls, list):
        raise _BadRequestError("'calls' must be a list")
    if len(raw_calls) > 50:
        raise _BadRequestError("at most 50 simulated calls per run")
    raw_extra = payload.get("extra_keys") or []
    if not isinstance(raw_extra, list) or not all(isinstance(k, str) for k in raw_extra):
        raise _BadRequestError("'extra_keys' must be a list of strings")

    redactor = Redactor(extra_keys=tuple(k.strip() for k in raw_extra if k.strip()))
    raw_cassette = payload.get("cassette")

    if mode in ("replay", "auto") and raw_cassette is not None:
        base_cassette = Cassette.from_dict(raw_cassette)
        verification = base_cassette.verify()
        if not verification.ok:
            err = CassetteIntegrityError("cassette", verification)
            return {
                "ok": False,
                "mode": mode,
                "events": [
                    {
                        "step": 0,
                        "tool": "-",
                        "action": "integrity_error",
                        "ok": False,
                        "error_type": "CassetteIntegrityError",
                        "message": str(err),
                    }
                ],
                "cassette": base_cassette.to_dict(),
                "verification": verification.to_dict(),
                "summary": {
                    "calls": len(base_cassette),
                    "live_calls": 0,
                    "replayed_calls": 0,
                    "errors": 1,
                },
            }
    elif mode == "replay" and raw_cassette is None:
        raise _BadRequestError("replay mode requires an existing cassette")
    else:
        base_cassette = Cassette(meta={"source": "understudy-ui-simulator"})

    rec = Recorder(path=None, mode="off", redactor=redactor, verify=False)
    rec.mode = mode
    rec.cassette = base_cassette

    events: list[dict[str, Any]] = []
    live_calls = 0
    replayed_calls = 0
    errors = 0

    for idx, spec in enumerate(raw_calls):
        if not isinstance(spec, dict):
            raise _BadRequestError(f"call {idx} must be an object")
        tool = spec.get("tool")
        if not isinstance(tool, str) or not tool.strip():
            raise _BadRequestError(f"call {idx} must have a non-empty 'tool' name")
        tool = tool.strip()
        call_args = spec.get("args", [])
        call_kwargs = spec.get("kwargs", {})
        if not isinstance(call_args, list) or not isinstance(call_kwargs, dict):
            raise _BadRequestError(f"call {idx} must have list 'args' and object 'kwargs'")
        should_fail = bool(spec.get("fail", False))
        fail_type = str(spec.get("fail_type") or "RuntimeError")
        fail_msg = str(spec.get("fail_msg") or "upstream service failed")
        override_result = spec.get("result")

        invoked = False

        def make_fn(
            t: str = tool,
            s: int = idx,
            sf: bool = should_fail,
            fm: str = fail_msg,
            ft: str = fail_type,
            ovr: Any = override_result,
        ):
            def _fn(*a: Any, **kw: Any) -> Any:
                nonlocal invoked
                invoked = True
                if sf:
                    raise RuntimeError(f"[{ft}] {fm}")
                if ovr is not None:
                    return ovr
                return _default_sim_result(t, list(a), kw, s)

            return _fn

        try:
            output = rec.call(tool, make_fn(), *call_args, **call_kwargs)
            if invoked:
                live_calls += 1
                action = "passthrough" if mode == "off" else "recorded"
            else:
                replayed_calls += 1
                action = "replayed"
            events.append(
                {
                    "step": idx,
                    "tool": tool,
                    "action": action,
                    "ok": True,
                    "invoked_live": invoked,
                    "result": output,
                }
            )
        except CassetteMismatch as exc:
            errors += 1
            events.append(
                {
                    "step": idx,
                    "tool": tool,
                    "action": "mismatch",
                    "ok": False,
                    "invoked_live": False,
                    "error_type": "CassetteMismatch",
                    "message": str(exc),
                    "detail": exc.to_dict(),
                }
            )
            break
        except CassetteExhausted as exc:
            errors += 1
            events.append(
                {
                    "step": idx,
                    "tool": tool,
                    "action": "exhausted",
                    "ok": False,
                    "invoked_live": False,
                    "error_type": "CassetteExhausted",
                    "message": str(exc),
                }
            )
            break
        except RecordedError as exc:
            replayed_calls += 1
            errors += 1
            events.append(
                {
                    "step": idx,
                    "tool": tool,
                    "action": "recorded_error",
                    "ok": False,
                    "invoked_live": False,
                    "error_type": f"RecordedError({exc.type})",
                    "message": str(exc),
                }
            )
        except Exception as exc:  # noqa: BLE001 - report simulated live exception
            live_calls += 1
            errors += 1
            events.append(
                {
                    "step": idx,
                    "tool": tool,
                    "action": "live_error_recorded" if mode in ("record", "auto") else "live_error",
                    "ok": False,
                    "invoked_live": True,
                    "error_type": fail_type,
                    "message": str(exc),
                }
            )

    verification = rec.cassette.verify()
    return {
        "ok": errors == 0,
        "mode": mode,
        "events": events,
        "cassette": rec.cassette.to_dict(),
        "verification": verification.to_dict(),
        "diagnostics": _entry_diagnostics(rec.cassette),
        "summary": {
            "calls": len(rec.cassette),
            "live_calls": live_calls,
            "replayed_calls": replayed_calls,
            "errors": errors,
        },
    }


def make_handler(root: Path) -> type[BaseHTTPRequestHandler]:
    resolved_root = root.resolve()

    class UnderstudyHandler(BaseHTTPRequestHandler):
        server_version = f"understudy/{__version__}"
        sys_version = ""

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_headers(self, status: int, content_type: str, length: int) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(length))
            for key, value in SECURITY_HEADERS.items():
                self.send_header(key, value)
            self.end_headers()

        def _send_json(
            self,
            payload: Any,
            status: int = HTTPStatus.OK,
            *,
            send_body: bool = True,
        ) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send_headers(status, "application/json; charset=utf-8", len(body))
            if send_body:
                self.wfile.write(body)

        def _send_error_json(self, status: int, message: str, *, send_body: bool = True) -> None:
            self._send_json({"error": message}, status=status, send_body=send_body)

        def _read_json_body(self) -> dict[str, Any]:
            raw_len = self.headers.get("Content-Length")
            if raw_len is None:
                raise _BadRequestError("missing Content-Length header")
            try:
                length = int(raw_len)
            except ValueError as exc:
                raise _BadRequestError("invalid Content-Length header") from exc
            if length < 0:
                raise _BadRequestError("invalid Content-Length header")
            if length > MAX_BODY_BYTES:
                raise _PayloadTooLargeError("request body exceeds 2 MiB limit")
            raw = self.rfile.read(length)
            try:
                data = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise _BadRequestError(f"invalid JSON body: {exc}") from exc
            if not isinstance(data, dict):
                raise _BadRequestError("JSON body must be an object")
            return data

        def do_HEAD(self) -> None:  # noqa: N802
            self._handle_get(send_body=False)

        def do_GET(self) -> None:  # noqa: N802
            self._handle_get(send_body=True)

        def _handle_get(self, *, send_body: bool) -> None:
            parsed = urlparse(self.path)
            route = parsed.path

            if route in STATIC_ASSETS:
                filename, content_type = STATIC_ASSETS[route]
                asset = UI_DIR / filename
                if not asset.is_file():
                    self._send_error_json(
                        HTTPStatus.NOT_FOUND, "UI asset not found", send_body=send_body
                    )
                    return
                body = asset.read_bytes()
                self._send_headers(HTTPStatus.OK, content_type, len(body))
                if send_body:
                    self.wfile.write(body)
                return

            if route.startswith("/assets/"):
                rel = route[len("/assets/") :]
                asset = (UI_DIR / rel).resolve()
                try:
                    asset.relative_to(UI_DIR.resolve())
                except ValueError:
                    self._send_error_json(
                        HTTPStatus.FORBIDDEN, "forbidden asset path", send_body=send_body
                    )
                    return
                if not asset.is_file():
                    self._send_error_json(
                        HTTPStatus.NOT_FOUND, "asset not found", send_body=send_body
                    )
                    return
                guessed = mimetypes.guess_type(asset.name)[0] or "application/octet-stream"
                body = asset.read_bytes()
                self._send_headers(HTTPStatus.OK, guessed, len(body))
                if send_body:
                    self.wfile.write(body)
                return

            try:
                if route == "/api/info":
                    self._send_json(
                        {
                            "version": __version__,
                            "schema": SCHEMA,
                            "genesis": GENESIS,
                            "redacted_marker": REDACTED,
                            "workspace": resolved_root.name or str(resolved_root),
                            "modes": list(MODES),
                            "default_secret_keys": list(DEFAULT_SECRET_KEYS),
                            "default_secret_patterns": list(DEFAULT_SECRET_PATTERNS),
                        },
                        send_body=send_body,
                    )
                    return

                if route == "/api/cassettes":
                    self._send_json(
                        {"cassettes": scan_cassettes(resolved_root)},
                        send_body=send_body,
                    )
                    return

                if route == "/api/cassette":
                    query = parse_qs(parsed.query)
                    rel_path = (query.get("path") or [""])[0]
                    target = _safe_resolve_cassette(resolved_root, rel_path)
                    cassette = Cassette.load(target)
                    self._send_json(
                        {
                            "path": target.relative_to(resolved_root).as_posix(),
                            "cassette": cassette.to_dict(),
                            "verification": cassette.verify().to_dict(),
                            "diagnostics": _entry_diagnostics(cassette),
                        },
                        send_body=send_body,
                    )
                    return

                self._send_error_json(
                    HTTPStatus.NOT_FOUND, f"unknown route: {route}", send_body=send_body
                )
            except _ForbiddenError as exc:
                self._send_error_json(HTTPStatus.FORBIDDEN, str(exc), send_body=send_body)
            except _PayloadTooLargeError as exc:
                self._send_error_json(
                    HTTPStatus.REQUEST_ENTITY_TOO_LARGE, str(exc), send_body=send_body
                )
            except FileNotFoundError as exc:
                self._send_error_json(HTTPStatus.NOT_FOUND, str(exc), send_body=send_body)
            except (_BadRequestError, CassetteFormatError) as exc:
                self._send_error_json(HTTPStatus.BAD_REQUEST, str(exc), send_body=send_body)
            except Exception:  # noqa: BLE001 - never leak internal tracebacks
                self._send_error_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    "internal server error",
                    send_body=send_body,
                )

        def do_POST(self) -> None:  # noqa: N802
            route = urlparse(self.path).path
            try:
                body = self._read_json_body()

                if route == "/api/verify":
                    raw = body.get("cassette")
                    cassette = Cassette.from_dict(raw)
                    self._send_json(
                        {
                            "verification": cassette.verify().to_dict(),
                            "diagnostics": _entry_diagnostics(cassette),
                            "tail_hash": cassette.tail_hash,
                            "computed_tail": cassette.last_hash,
                        }
                    )
                    return

                if route == "/api/reseal":
                    raw = body.get("cassette")
                    cassette = Cassette.from_dict(raw)
                    resealed = Cassette(meta=cassette.meta, created_at=cassette.created_at)
                    for idx, entry in enumerate(cassette.entries):
                        entry.seq = idx
                        resealed.append(entry)
                    self._send_json(
                        {
                            "cassette": resealed.to_dict(),
                            "verification": resealed.verify().to_dict(),
                            "diagnostics": _entry_diagnostics(resealed),
                        }
                    )
                    return

                if route == "/api/redact":
                    if "payload" not in body:
                        raise _BadRequestError("missing 'payload' field")
                    raw_extra = body.get("extra_keys") or []
                    if not isinstance(raw_extra, list) or not all(
                        isinstance(k, str) for k in raw_extra
                    ):
                        raise _BadRequestError("'extra_keys' must be a list of strings")
                    extra_keys = tuple(k.strip() for k in raw_extra if k.strip())
                    redactor = Redactor(extra_keys=extra_keys)
                    original = body["payload"]
                    scrubbed = redactor.scrub(original)
                    if isinstance(original, dict) and "args" in original and "kwargs" in original:
                        call_args = original["args"] if isinstance(original["args"], list) else []
                        call_kwargs = (
                            original["kwargs"] if isinstance(original["kwargs"], dict) else {}
                        )
                        match_hash = args_digest(tuple(call_args), call_kwargs)
                        scrubbed_hash = digest(scrubbed)
                    else:
                        match_hash = digest(original)
                        scrubbed_hash = digest(scrubbed)
                    self._send_json(
                        {
                            "original": original,
                            "scrubbed": scrubbed,
                            "match_hash": match_hash,
                            "stored_hash": scrubbed_hash,
                            "redacted_marker": REDACTED,
                            "changed": json.dumps(original, sort_keys=True)
                            != json.dumps(scrubbed, sort_keys=True),
                        }
                    )
                    return

                if route == "/api/diff":
                    baseline = Cassette.from_dict(body.get("baseline"))
                    candidate = Cassette.from_dict(body.get("candidate"))
                    report = compare(baseline, candidate)
                    self._send_json(report.to_dict())
                    return

                if route == "/api/simulate":
                    self._send_json(_simulate_run(body))
                    return

                self._send_error_json(HTTPStatus.NOT_FOUND, f"unknown route: {route}")
            except _PayloadTooLargeError as exc:
                self._send_error_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, str(exc))
            except (_BadRequestError, CassetteFormatError, ValueError) as exc:
                self._send_error_json(HTTPStatus.BAD_REQUEST, str(exc))
            except Exception:  # noqa: BLE001 - never leak internal tracebacks
                self._send_error_json(HTTPStatus.INTERNAL_SERVER_ERROR, "internal server error")

    return UnderstudyHandler


class _ExclusiveThreadingHTTPServer(ThreadingHTTPServer):
    """Prevent Windows SO_REUSEADDR from silently binding an already-used port."""

    allow_reuse_address = os.name != "nt"


def create_server(
    host: str = "127.0.0.1", port: int = 8765, root: str | Path = "."
) -> ThreadingHTTPServer:
    root_path = Path(root).resolve()
    if not root_path.is_dir():
        raise FileNotFoundError(f"directory does not exist: {root}")
    return _ExclusiveThreadingHTTPServer((host, port), make_handler(root_path))


def serve(
    host: str = "127.0.0.1",
    port: int = 8765,
    root: str | Path = ".",
    *,
    open_browser: bool = True,
) -> int:
    server = create_server(host=host, port=port, root=root)
    actual_host, actual_port = server.server_address[:2]
    display_host = "127.0.0.1" if actual_host == "0.0.0.0" else actual_host
    url = f"http://{display_host}:{actual_port}/"
    print(f"understudy UI running at {url}", flush=True)
    print(f"scanning cassettes in {Path(root).resolve()}", flush=True)
    print("press Ctrl+C to stop", flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopping understudy UI")
    finally:
        server.server_close()
    return 0
