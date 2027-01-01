import json
import threading
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from understudy import Recorder
from understudy.server import create_server


@pytest.fixture()
def live_server(tmp_path):
    cassette_path = tmp_path / "cassettes" / "demo.json"
    with Recorder(cassette_path, mode="record") as rec:
        lookup = rec.tool(lambda city: {"city": city, "temp_c": 28}, name="get_weather")
        lookup("Pune")

    server = create_server(host="127.0.0.1", port=0, root=tmp_path)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}", tmp_path, cassette_path
    finally:
        server.shutdown()
        server.server_close()


def _get(url):
    with urlopen(url, timeout=5) as resp:
        return resp.status, resp.headers, resp.read().decode("utf-8")


def _post_json(url, payload):
    data = json.dumps(payload).encode("utf-8")
    req = Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
    with urlopen(req, timeout=5) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def test_serves_ui_and_security_headers(live_server):
    base, _, _ = live_server
    status, headers, body = _get(f"{base}/")
    assert status == 200
    assert "understudy" in body
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["X-Frame-Options"] == "DENY"
    assert "default-src 'self'" in headers["Content-Security-Policy"]


def test_api_info_and_cassettes_list(live_server):
    base, _, _ = live_server
    status, _, raw = _get(f"{base}/api/info")
    assert status == 200
    info = json.loads(raw)
    assert info["schema"] == "understudy/cassette/v1"
    assert "api_key" in info["default_secret_keys"]

    status, _, raw = _get(f"{base}/api/cassettes")
    assert status == 200
    items = json.loads(raw)["cassettes"]
    assert len(items) == 1
    assert items[0]["path"] == "cassettes/demo.json"
    assert items[0]["verified"] is True


def test_api_prevents_path_traversal(live_server):
    base, _, _ = live_server
    with pytest.raises(HTTPError) as caught:
        _get(f"{base}/api/cassette?path=../../secret.json")
    assert caught.value.code == 403


def test_api_verify_and_reseal(live_server):
    base, _, _ = live_server
    _, _, raw = _get(f"{base}/api/cassette?path=cassettes/demo.json")
    loaded = json.loads(raw)["cassette"]

    loaded["entries"][0]["result"] = {"city": "Pune", "temp_c": 99}
    status, verify_res = _post_json(f"{base}/api/verify", {"cassette": loaded})
    assert status == 200
    assert verify_res["verification"]["ok"] is False
    assert verify_res["verification"]["broken_at"] == 0

    status, reseal_res = _post_json(f"{base}/api/reseal", {"cassette": loaded})
    assert status == 200
    assert reseal_res["verification"]["ok"] is True


def test_api_redact_and_diff(live_server):
    base, _, _ = live_server
    status, redact_res = _post_json(
        f"{base}/api/redact",
        {
            "payload": {"args": [], "kwargs": {"api_key": "sk-test-1234567890abcdef", "q": "hi"}},
            "extra_keys": ["q"],
        },
    )
    assert status == 200
    assert redact_res["scrubbed"]["kwargs"]["api_key"] == "[redacted]"
    assert redact_res["scrubbed"]["kwargs"]["q"] == "[redacted]"
    assert redact_res["match_hash"] != redact_res["stored_hash"]

    _, _, raw = _get(f"{base}/api/cassette?path=cassettes/demo.json")
    baseline = json.loads(raw)["cassette"]
    candidate = json.loads(json.dumps(baseline))
    candidate["entries"][0]["result"]["temp_c"] = 40
    status, diff_res = _post_json(
        f"{base}/api/diff", {"baseline": baseline, "candidate": candidate}
    )
    assert status == 200
    assert diff_res["drifted"] is True
    assert diff_res["changes"][0]["kind"] == "result"


def test_api_simulate_record_then_replay_and_mismatch(live_server):
    base, _, _ = live_server
    calls = [{"tool": "get_weather", "args": ["Pune"], "kwargs": {}, "fail": False}]
    status, rec_res = _post_json(f"{base}/api/simulate", {"mode": "record", "calls": calls})
    assert status == 200
    assert rec_res["summary"]["live_calls"] == 1
    cassette = rec_res["cassette"]

    status, rep_res = _post_json(
        f"{base}/api/simulate", {"mode": "replay", "cassette": cassette, "calls": calls}
    )
    assert status == 200
    assert rep_res["summary"]["replayed_calls"] == 1
    assert rep_res["summary"]["live_calls"] == 0

    bad_calls = [{"tool": "get_weather", "args": ["Delhi"], "kwargs": {}, "fail": False}]
    status, mismatch_res = _post_json(
        f"{base}/api/simulate", {"mode": "replay", "cassette": cassette, "calls": bad_calls}
    )
    assert status == 200
    assert mismatch_res["ok"] is False
    assert mismatch_res["events"][0]["action"] == "mismatch"


def _head(url):
    req = Request(url, method="HEAD")
    with urlopen(req, timeout=5) as resp:
        return resp.status, resp.headers, resp.read()


def test_head_requests_match_get_headers_with_empty_body(live_server):
    base, _, _ = live_server
    for path in ("/", "/styles.css", "/app.js", "/api/info"):
        get_status, get_headers, get_body = _get(f"{base}{path}")
        head_status, head_headers, head_body = _head(f"{base}{path}")
        assert head_status == get_status == 200
        assert head_body == b""
        assert head_headers["Content-Type"] == get_headers["Content-Type"]
        assert head_headers["Content-Length"] == get_headers["Content-Length"]
        assert head_headers["X-Content-Type-Options"] == "nosniff"
        assert head_headers["X-Frame-Options"] == "DENY"

    with pytest.raises(HTTPError) as caught:
        _head(f"{base}/does-not-exist")
    assert caught.value.code == 404
