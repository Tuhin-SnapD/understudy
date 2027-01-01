import json

import pytest

from understudy.cassette import (
    GENESIS,
    Cassette,
    CassetteFormatError,
    Entry,
    Redactor,
    canonical,
    digest,
)


def test_canonical_is_order_and_spacing_stable():
    assert canonical({"b": 1, "a": [2, 3]}) == '{"a":[2,3],"b":1}'
    assert canonical({"a": [2, 3], "b": 1}) == canonical({"b": 1, "a": [2, 3]})
    assert digest({"a": 1}) != digest({"a": 2})


def test_canonical_handles_values_json_cannot_encode():
    payload = canonical({"raw": b"\x00\x01", "s": {1, 2}, "obj": object()})
    assert "__bytes__" in payload and "__set__" in payload and "__repr__" in payload


def test_redactor_scrubs_secret_keys_at_any_depth():
    redactor = Redactor()
    scrubbed = redactor.scrub(
        {
            "api_key": "abc",
            "nested": {"Authorization": "Bearer x", "keep": 1},
            "list": [{"token": "t"}],
        }
    )
    assert scrubbed["api_key"] == "[redacted]"
    assert scrubbed["nested"]["Authorization"] == "[redacted]"
    assert scrubbed["nested"]["keep"] == 1
    assert scrubbed["list"][0]["token"] == "[redacted]"


def test_redactor_scrubs_patterns_inside_strings():
    redactor = Redactor()
    scrubbed = redactor.scrub({"q": "use sk-abcdefghijklmnop1234 please", "n": 7})
    assert "sk-abcdefghijklmnop1234" not in scrubbed["q"]
    assert scrubbed["q"].startswith("use [redacted]")
    assert scrubbed["n"] == 7


def test_redactor_accepts_extra_keys():
    redactor = Redactor(extra_keys=("prompt",))
    assert redactor.scrub({"prompt": "hi", "other": "keep"}) == {
        "prompt": "[redacted]",
        "other": "keep",
    }


def _cassette_with(entries=2):
    cassette = Cassette(meta={"app": "test"})
    for index in range(entries):
        cassette.append(
            Entry(
                seq=index,
                tool="search",
                args_hash=digest(index),
                args={"i": index},
                result=index * 2,
            )
        )
    return cassette


def test_chain_verifies_and_links():
    cassette = _cassette_with(3)
    assert cassette.entries[0].prev == GENESIS
    assert cassette.entries[1].prev == cassette.entries[0].hash
    verification = cassette.verify()
    assert verification.ok and verification.entries == 3


def test_editing_an_entry_breaks_the_chain():
    cassette = _cassette_with(3)
    cassette.entries[1].result = 999
    verification = cassette.verify()
    assert not verification.ok
    assert verification.broken_at == 1


def test_removing_an_entry_breaks_the_tail():
    cassette = _cassette_with(3)
    cassette.entries.pop()
    verification = cassette.verify()
    assert not verification.ok
    assert "tail hash" in verification.message


def test_round_trip_through_disk(tmp_path):
    cassette = _cassette_with(2)
    path = cassette.save(tmp_path / "nested" / "c.json")
    reloaded = Cassette.load(path)
    assert len(reloaded) == 2
    assert reloaded.tail_hash == cassette.tail_hash
    assert reloaded.verify().ok


def test_unknown_schema_is_rejected(tmp_path):
    path = tmp_path / "old.json"
    path.write_text(json.dumps({"schema": "understudy/cassette/v0", "entries": []}))
    with pytest.raises(CassetteFormatError):
        Cassette.load(path)


def test_broken_json_is_reported_as_format_error(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text("{not json")
    with pytest.raises(CassetteFormatError):
        Cassette.load(path)
