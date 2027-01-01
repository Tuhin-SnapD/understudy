import asyncio

import pytest

from understudy import (
    Cassette,
    CassetteExhausted,
    CassetteIntegrityError,
    CassetteMismatch,
    PassthroughRecorder,
    RecordedError,
    Recorder,
    session_from_env,
)


def test_record_then_replay_avoids_the_real_call(tmp_path):
    path = tmp_path / "c.json"
    calls = []

    def lookup(city):
        calls.append(city)
        return {"city": city, "temp_c": 31}

    with Recorder(path, mode="record") as rec:
        tool = rec.tool(lookup)
        assert tool("Pune") == {"city": "Pune", "temp_c": 31}

    with Recorder(path, mode="replay") as rec:
        tool = rec.tool(lookup)
        assert tool("Pune") == {"city": "Pune", "temp_c": 31}

    assert calls == ["Pune"]


def test_replay_with_different_arguments_reports_the_mismatch(tmp_path):
    path = tmp_path / "c.json"
    with Recorder(path, mode="record") as rec:
        rec.tool(lambda city: city)("Pune")

    with Recorder(path, mode="replay") as rec:
        with pytest.raises(CassetteMismatch) as caught:
            rec.tool(lambda city: city)("Delhi")
    assert "Pune" in str(caught.value) and "Delhi" in str(caught.value)
    assert caught.value.to_dict()["seq"] == 0


def test_replay_past_the_end_raises(tmp_path):
    path = tmp_path / "c.json"
    with Recorder(path, mode="record") as rec:
        rec.tool(lambda: 1)()
    with Recorder(path, mode="replay") as rec:
        tool = rec.tool(lambda: 1)
        tool()
        with pytest.raises(CassetteExhausted):
            tool()


def test_recorded_exception_replays_as_recorded_error(tmp_path):
    path = tmp_path / "c.json"

    def boom():
        raise ValueError("upstream said no")

    with Recorder(path, mode="record") as rec:
        with pytest.raises(ValueError):
            rec.tool(boom)()

    with Recorder(path, mode="replay") as rec:
        with pytest.raises(RecordedError) as caught:
            rec.tool(boom)()
    assert caught.value.type == "ValueError"
    assert "upstream said no" in str(caught.value)


def test_auto_mode_replays_then_records(tmp_path):
    path = tmp_path / "c.json"
    seen = []

    def step(n):
        seen.append(n)
        return n * 10

    with Recorder(path, mode="auto") as rec:
        tool = rec.tool(step)
        assert tool(1) == 10
        assert tool(2) == 20
    assert seen == [1, 2]

    seen.clear()
    with Recorder(path, mode="auto") as rec:
        tool = rec.tool(step)
        assert tool(1) == 10
        assert tool(2) == 20
        assert tool(3) == 30
    assert seen == [3]


def test_secrets_are_redacted_on_disk_but_still_match_on_replay(tmp_path):
    path = tmp_path / "c.json"

    def call(api_key, query):
        return {"ok": True}

    with Recorder(path, mode="record") as rec:
        rec.tool(call)(api_key="sk-live-abcdefghijklmnop", query="refunds")

    raw = path.read_text()
    assert "sk-live-abcdefghijklmnop" not in raw
    assert "[redacted]" in raw

    with Recorder(path, mode="replay") as rec:
        assert rec.tool(call)(api_key="sk-live-abcdefghijklmnop", query="refunds") == {"ok": True}


def test_off_mode_calls_through_and_writes_nothing(tmp_path):
    path = tmp_path / "c.json"
    rec = Recorder(path, mode="off")
    assert rec.tool(lambda x: x + 1)(1) == 2
    rec.close()
    assert not path.exists()


def test_record_refuses_to_overwrite_unless_asked(tmp_path):
    path = tmp_path / "c.json"
    with Recorder(path, mode="record") as rec:
        rec.tool(lambda: 1)()
    with pytest.raises(FileExistsError):
        Recorder(path, mode="record")
    with Recorder(path, mode="record", overwrite=True) as rec:
        rec.tool(lambda: 2)()
    assert Cassette.load(path).entries[0].result == 2


def test_replay_without_a_cassette_is_an_error(tmp_path):
    with pytest.raises(FileNotFoundError):
        Recorder(tmp_path / "missing.json", mode="replay")


def test_keyword_order_does_not_change_the_call_identity(tmp_path):
    path = tmp_path / "c.json"
    with Recorder(path, mode="record") as rec:
        rec.call("t", lambda **kw: "ok", a=1, b=2)
    with Recorder(path, mode="replay") as rec:
        assert rec.call("t", lambda **kw: "ok", b=2, a=1) == "ok"


def test_summary_counts_tools_and_failures(tmp_path):
    path = tmp_path / "c.json"
    with Recorder(path, mode="record") as rec:
        rec.tool(lambda: 1)()
        with pytest.raises(ZeroDivisionError):
            rec.tool(lambda: 1 / 0)()
    summary = Recorder(path, mode="replay").summary()
    assert summary["calls"] == 2
    assert summary["failed"] == 1
    assert summary["tools"] == {"<lambda>": 2}


def test_session_from_env_builds_a_recorder_and_a_passthrough(tmp_path):
    path = tmp_path / "c.json"
    rec = session_from_env({"UNDERSTUDY_CASSETTE": str(path), "UNDERSTUDY_MODE": "record"})
    assert isinstance(rec, Recorder) and rec.mode == "record"
    rec.tool(lambda: 1)()
    rec.close()
    assert path.exists()
    assert isinstance(session_from_env({}), PassthroughRecorder)
    assert isinstance(session_from_env({"UNDERSTUDY_CASSETTE": "   "}), PassthroughRecorder)


def test_error_messages_are_redacted(tmp_path):
    path = tmp_path / "err.json"

    def fail():
        raise RuntimeError("failed with key sk-live-abcdefghijklmnop1234")

    with Recorder(path, mode="record") as rec:
        with pytest.raises(RuntimeError):
            rec.tool(fail)()

    raw = path.read_text(encoding="utf-8")
    assert "sk-live-abcdefghijklmnop1234" not in raw
    assert "[redacted]" in raw


def test_replay_refuses_tampered_cassette_by_default(tmp_path):
    path = tmp_path / "c.json"
    with Recorder(path, mode="record") as rec:
        rec.tool(lambda: {"ok": True})()

    import json

    data = json.loads(path.read_text(encoding="utf-8"))
    data["entries"][0]["result"] = {"ok": False}
    path.write_text(json.dumps(data), encoding="utf-8")

    with pytest.raises(CassetteIntegrityError):
        Recorder(path, mode="replay")


def test_replay_returns_deep_copy_so_mutation_cannot_break_chain(tmp_path):
    path = tmp_path / "c.json"
    with Recorder(path, mode="record") as rec:
        rec.tool(lambda: {"items": [1, 2]})()

    with Recorder(path, mode="replay") as rec:
        first = rec.tool(lambda: {})()
        first["items"].append(999)
        rec.reset()
        second = rec.tool(lambda: {})()
        assert second == {"items": [1, 2]}
        assert rec.cassette.verify().ok


def test_redacted_value_mismatch_explains_reason(tmp_path):
    path = tmp_path / "c.json"

    def call(api_key):
        return "ok"

    with Recorder(path, mode="record") as rec:
        rec.tool(call)(api_key="sk-first-secret-key-123456")

    with Recorder(path, mode="replay") as rec:
        with pytest.raises(CassetteMismatch) as caught:
            rec.tool(call)(api_key="sk-other-secret-key-654321")
    assert "redacted value" in str(caught.value)


def test_async_tool_record_and_replay(tmp_path):
    path = tmp_path / "async.json"
    calls = 0

    async def fetch(city: str) -> dict:
        nonlocal calls
        calls += 1
        return {"city": city, "temp": 29}

    async def run_flow():
        with Recorder(path, mode="record") as rec:
            wrapped = rec.tool(fetch)
            assert await wrapped("Pune") == {"city": "Pune", "temp": 29}

        with Recorder(path, mode="replay") as rec:
            wrapped = rec.tool(fetch)
            assert await wrapped("Pune") == {"city": "Pune", "temp": 29}

    asyncio.run(run_flow())
    assert calls == 1
