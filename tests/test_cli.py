import json
import os
import subprocess
import sys
from pathlib import Path

SCRIPT = """
import os
from understudy import session_from_env

counter = os.environ.get("COUNTER_FILE")
with session_from_env() as session:
    fetch = session.tool(lambda city: {"city": city, "temp_c": 30})
    print(fetch("Pune"))
    print(fetch("Delhi"))
if counter:
    with open(counter, "a", encoding="utf-8") as handle:
        handle.write("run\\n")
"""


def run(*args, cwd, env_extra=None):
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin:/usr/local/bin"),
        "PYTHONPATH": str(Path(cwd) / "src"),
    }
    for key in ("SYSTEMROOT", "TEMP", "TMP"):
        if key in os.environ:
            env[key] = os.environ[key]
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, "-m", "understudy", *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


def setup_project(tmp_path):
    project = tmp_path / "project"
    pkg = project / "src" / "understudy"
    pkg.mkdir(parents=True)
    for item in Path("src/understudy").glob("*.py"):
        (pkg / item.name).write_text(item.read_text(encoding="utf-8"), encoding="utf-8")
    (project / "agent.py").write_text(SCRIPT, encoding="utf-8")
    return project


def test_record_then_replay_end_to_end(tmp_path):
    project = setup_project(tmp_path)
    counter = tmp_path / "counter.txt"
    cassette = tmp_path / "cassette.json"

    recorded = run(
        "run",
        "--mode",
        "record",
        "--cassette",
        str(cassette),
        "--",
        sys.executable,
        "agent.py",
        cwd=project,
        env_extra={"COUNTER_FILE": str(counter)},
    )
    assert recorded.returncode == 0, recorded.stderr
    assert "Pune" in recorded.stdout
    assert counter.read_text().count("run") == 1

    replayed = run(
        "run",
        "--mode",
        "replay",
        "--cassette",
        str(cassette),
        "--",
        sys.executable,
        "agent.py",
        cwd=project,
        env_extra={"COUNTER_FILE": str(counter)},
    )
    assert replayed.returncode == 0, replayed.stderr
    assert replayed.stdout == recorded.stdout
    assert counter.read_text().count("run") == 2

    verified = run("verify", str(cassette), cwd=project)
    assert verified.returncode == 0
    assert "chain intact" in verified.stdout

    shown = run("show", str(cassette), "--json", cwd=project)
    assert json.loads(shown.stdout)["calls"] == 2


def test_verify_fails_on_a_tampered_cassette(tmp_path):
    project = setup_project(tmp_path)
    cassette = tmp_path / "cassette.json"
    run(
        "run",
        "--mode",
        "record",
        "--cassette",
        str(cassette),
        "--",
        sys.executable,
        "agent.py",
        cwd=project,
    )
    data = json.loads(cassette.read_text())
    data["entries"][0]["result"] = {"city": "Pune", "temp_c": 99}
    cassette.write_text(json.dumps(data))

    verified = run("verify", str(cassette), cwd=project)
    assert verified.returncode == 1
    assert "BROKEN" in verified.stderr

    shown = run("show", str(cassette), cwd=project)
    assert shown.returncode == 1
    assert "verified no" in shown.stdout
    shown_json = run("show", str(cassette), "--json", cwd=project)
    assert shown_json.returncode == 1
    assert json.loads(shown_json.stdout)["verified"] is False

    missing = run("show", str(tmp_path / "missing.json"), cwd=project)
    assert missing.returncode == 2


def test_help_documents_exit_codes(tmp_path):
    project = setup_project(tmp_path)
    top = run("--help", cwd=project)
    assert top.returncode == 0
    assert "Exit codes" in top.stdout and "verification" in top.stdout
    shown = run("show", "--help", cwd=project)
    assert shown.returncode == 0
    assert "exits 1" in shown.stdout.lower() or "exit 1" in shown.stdout.lower()


def test_diff_reports_drift_between_two_runs(tmp_path):
    project = setup_project(tmp_path)
    first = tmp_path / "a.json"
    second = tmp_path / "b.json"
    run(
        "run",
        "--mode",
        "record",
        "--cassette",
        str(first),
        "--",
        sys.executable,
        "agent.py",
        cwd=project,
    )
    run(
        "run",
        "--mode",
        "record",
        "--cassette",
        str(second),
        "--",
        sys.executable,
        "agent.py",
        cwd=project,
    )

    same = run("diff", str(first), str(second), cwd=project)
    assert same.returncode == 0
    assert "no drift" in same.stdout

    data = json.loads(second.read_text())
    data["entries"][1]["result"] = {"city": "Delhi", "temp_c": 45}
    second.write_text(json.dumps(data))
    drifted = run("diff", str(first), str(second), "--json", cwd=project)
    assert drifted.returncode == 1
    assert json.loads(drifted.stdout)["changes"][0]["kind"] == "result"
