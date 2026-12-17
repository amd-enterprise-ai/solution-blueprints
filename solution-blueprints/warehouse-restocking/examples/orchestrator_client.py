# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Example of what the store/orchestrator side does: send an order, follow the events,
update the store inventory on "completed" and handle a partial delivery.

    uv run restock-sim                    # terminal 1 (add --viewer to watch)
    uv run python examples/orchestrator_client.py
"""

from restock.client import RestockClient

store_inventory = {"apple": 0, "orange": 0}  # stands in for the store database

with RestockClient("127.0.0.1", 5555) as sim:
    print("connected:", sim.hello)

    def on_event(ev):
        print(f"  [{ev['sim_time']:7.2f}s] {ev['type']:<12} {ev.get('packed') or ev.get('contents') or ''}")

    result = sim.restock({"orange": 3, "apple": 2}, request_id="PO-1001", on_event=on_event)
    if result["type"] == "completed":
        for item, n in result["contents"].items():
            store_inventory[item] += n
        print("store inventory updated:", store_inventory)
        if result["status"] == "partial":
            print("missing items (order them again later):", result["shortage"])
    elif result["type"] == "rejected":
        print("order rejected:", result["reason"], "missing:", result["shortage"])
    else:
        print("order failed:", result.get("error"))
