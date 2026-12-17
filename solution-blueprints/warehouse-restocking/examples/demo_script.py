# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Scripted demo: the "orchestrator" side, using only the socket API. Watch it in the web UI.

    uv run restock-sim --config configs/demo.toml &
    uv run python examples/demo_script.py

Story (two arm stations: station 1 = apple + orange, station 2 = kiwi + pear):
  1. PO-1001: 3 oranges, 2 apples, 2 kiwis, 1 pear -> the box stops at both stations -> complete
  2. PO-1002: 2 oranges + 1 kiwi, sent right after -> its box follows; both arms work at the same time
  3. PO-1003: a product that does not exist -> error
  4. PO-1004: 5 kiwis + 1 apple, but only 3 kiwis are left -> accepted with a shortage,
     the box ships what is there, "completed" has status "partial" and the missing items
  5. PO-1005: 2 kiwis when none are left -> rejected, no box
  6. a supplier delivery refills the shelves
"""

from __future__ import annotations

import argparse
import json
import time

from restock.client import RestockClient


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=5555)
    ap.add_argument("--host", default="127.0.0.1")
    a = ap.parse_args()

    with RestockClient(a.host, a.port) as sim:
        print("hello:", sim.hello)

        def wait_sim(seconds: float) -> None:
            """Wait in simulated time (works with --fast and real time)."""
            t0 = sim.request({"cmd": "ping"})["sim_time"]
            while sim.request({"cmd": "ping"})["sim_time"] - t0 < seconds:
                time.sleep(0.02)

        finals: dict[str, dict] = {}

        def wait_for(rid: str) -> dict:
            if rid in finals:
                return finals[rid]
            for m in sim.messages(timeout=900):
                if m.get("type") in ("completed", "failed") and m.get("request_id"):
                    finals[m["request_id"]] = m
                if rid in finals:
                    return finals[rid]
            raise TimeoutError

        def wait_event(rid: str, kind: str, n: int = 1) -> None:
            seen = 0
            for m in sim.messages(timeout=900):
                if m.get("type") in ("completed", "failed") and m.get("request_id"):
                    finals[m["request_id"]] = m
                if m.get("request_id") == rid and m.get("type") == kind:
                    seen += 1
                    if seen >= n:
                        return

        wait_sim(2.0)
        print(
            sim.request(
                {"cmd": "restock", "request_id": "PO-1001", "items": {"orange": 3, "apple": 2, "kiwi": 2, "pear": 1}}
            )
        )
        wait_sim(1.0)
        print(sim.request({"cmd": "restock", "request_id": "PO-1002", "items": {"orange": 2, "kiwi": 1}}))
        wait_event("PO-1001", "item_packed", 2)
        print(sim.request({"cmd": "restock", "request_id": "PO-1003", "items": {"banana": 4}}))
        print(json.dumps(wait_for("PO-1001")))
        print(json.dumps(wait_for("PO-1002")))
        wait_sim(1.0)
        print(sim.request({"cmd": "restock", "request_id": "PO-1004", "items": {"kiwi": 5, "apple": 1}}))
        wait_event("PO-1004", "item_packed", 1)
        print(sim.request({"cmd": "restock", "request_id": "PO-1005", "items": {"kiwi": 2}}))
        print(json.dumps(wait_for("PO-1004")))
        wait_sim(1.5)
        print(sim.request({"cmd": "refill"}))
        wait_sim(4.0)


if __name__ == "__main__":
    main()
