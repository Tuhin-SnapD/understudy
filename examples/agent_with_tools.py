"""A tiny tool-using agent with no model behind it.

It exists to show the shape of an understudy session: wrap the tools, then run
the same code in record mode once and replay mode forever after.

    python examples/agent_with_tools.py                 # record
    UNDERSTUDY_MODE=replay python examples/agent_with_tools.py
"""

from __future__ import annotations

import json
import os
import random
from pathlib import Path

import understudy

CASSETTE = Path(__file__).with_name("cassettes") / "support.json"


def lookup_order(order_id: str) -> dict:
    """Stand-in for a real order service."""
    return {"id": order_id, "status": "shipped", "eta_days": random.randint(1, 4)}


def refund_policy(topic: str) -> dict:
    """Stand-in for a search over a policy index."""
    return {"topic": topic, "window_days": 30, "restocking_fee": False}


def main() -> int:
    os.environ.setdefault("UNDERSTUDY_CASSETTE", str(CASSETTE))
    os.environ.setdefault("UNDERSTUDY_MODE", "auto")
    with understudy.session_from_env() as session:
        lookup = session.tool(lookup_order)
        policy = session.tool(refund_policy)
        order = lookup("ORD-1042")
        rule = policy("returns")
        print(json.dumps({"order": order, "policy": rule}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
