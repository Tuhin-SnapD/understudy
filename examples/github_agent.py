"""A tool-using agent against the real GitHub REST API, wrapped by understudy.

Record once against api.github.com, then replay the same run with no token, no
rate-limit budget and no network:

    UNDERSTUDY_CASSETTE=cassettes/github.json UNDERSTUDY_MODE=record \
        python examples/github_agent.py
    UNDERSTUDY_CASSETTE=cassettes/github.json UNDERSTUDY_MODE=replay \
        python examples/github_agent.py
"""

from __future__ import annotations

import json
import os
import time
import urllib.parse
import urllib.request

import understudy

API = "https://api.github.com"
REPO = "Tuhin-SnapD/codemind"


def request(path: str, params: dict[str, object] | None = None) -> object:
    url = API + path + ("?" + urllib.parse.urlencode(params) if params else "")
    req = urllib.request.Request(
        url, headers={"Accept": "application/vnd.github+json", "User-Agent": "understudy-demo"}
    )
    with urllib.request.urlopen(req, timeout=15) as response:
        return json.load(response)


def repo(name: str) -> dict:
    return request(f"/repos/{name}")  # type: ignore[return-value]


def branches(name: str) -> list:
    return request(f"/repos/{name}/branches")  # type: ignore[return-value]


def commits(name: str, per_page: int = 5) -> list:
    return request(f"/repos/{name}/commits", {"per_page": per_page})  # type: ignore[return-value]


def issues(name: str, per_page: int = 5) -> list:
    return request(f"/repos/{name}/issues", {"per_page": per_page, "state": "all"})  # type: ignore[return-value]


def pulls(name: str, per_page: int = 5) -> list:
    return request(f"/repos/{name}/pulls", {"per_page": per_page, "state": "all"})  # type: ignore[return-value]


def main() -> int:
    mode = os.environ.get("UNDERSTUDY_MODE", "auto")
    started = time.perf_counter()
    with understudy.session_from_env() as session:
        get_repo = session.tool(repo)
        get_branches = session.tool(branches)
        get_commits = session.tool(commits)
        get_issues = session.tool(issues)
        get_pulls = session.tool(pulls)

        info = get_repo(REPO)
        heads = get_branches(REPO)
        history = get_commits(REPO)
        open_issues = get_issues(REPO)
        open_pulls = get_pulls(REPO)
    elapsed = (time.perf_counter() - started) * 1000

    print(f"repo     {info['full_name']}  {info['stargazers_count']} stars  "
          f"{info['open_issues_count']} open issues")
    names = [b["name"] for b in heads]
    shown = ", ".join(names[:2]) + (", …" if len(names) > 2 else "")
    print(f"branches {len(names)} ({shown})")
    subject = history[0]["commit"]["message"].splitlines()[0]
    if len(subject) > 40:
        subject = subject[:39] + "…"
    print(f"commits  {len(history)} latest {history[0]['sha'][:7]} {subject}")
    print(f"issues   {len(open_issues)}  pulls {len(open_pulls)}")

    size = os.path.getsize(os.environ["UNDERSTUDY_CASSETTE"]) if os.environ.get(
        "UNDERSTUDY_CASSETTE"
    ) else 0
    print(f"{mode}: 5 calls in {elapsed:.1f} ms, cassette {size // 1024} KB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
