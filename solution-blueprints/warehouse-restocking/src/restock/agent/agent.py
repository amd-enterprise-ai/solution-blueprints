# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Orchestrator agent: turns plain-language requests into restock orders, stock checks and vision checks.

The agent runs on any OpenAI-compatible chat endpoint. It does not need server-side tool calling: the model
answers with one JSON action per step ({"tool": ..., "args": {...}} or {"answer": ...}), the agent runs the tool
and returns the result, until the model answers or `max_steps` is reached. Every step is published to the
web UI as an `agent_step` event.
"""

from __future__ import annotations

import asyncio
import collections
import json
import logging
import random
import re
from typing import Any

from restock.agent.llm import LLMClient, LLMError, parse_json

log = logging.getLogger("restock.agent")
ORDER_ID = re.compile(r"\bAGENT-\d{4,}\b")

SYSTEM = """You are the operations agent of a small fruit fulfilment line, a digital twin of a warehouse.
Two robot arms pick fruit from crates and pack each order into its own box on a conveyor; the box ships to the
store when it leaves the line. Stock lives in the crates (the shelves). Products: {items}. One box holds at most
{capacity} items. A supplier delivery ("refill") fills the crates back up to {crate_capacity} per product. Before the robots pick from
a crate, a camera check sets bruised fruit aside: they stay in the crate but are not sold, and the next refill
takes them away. If only bruised fruit is left, an order ships short ("no good ... left").

You can use these tools:
{tools}

Rules:
- Answer each step with ONE JSON object and nothing else:
  {{"thought": "short reasoning", "tool": "<tool name>", "args": {{...}}}} to use a tool, or
  {{"thought": "short reasoning", "answer": "reply to the user"}} when you are done.
- Check the stock before you promise anything. Split requests larger than {capacity} items into several orders.
- Use the vision tools when the user asks what the cameras see, or to double-check stock before a refill.
- Every order needs its own place_order call, even when an earlier answer placed a similar one. Never invent
  tool results or order IDs. Keep answers short and concrete: say which orders you placed (their request_id)
  and what will ship, including any shortage."""

TOOLS: dict[str, dict[str, Any]] = {
    "get_stock": {
        "description": "Stock per product: on_shelf, rejected (set aside as bruised), reserved (promised to accepted "
        "orders), available, shipped_total.",
        "args": {},
    },
    "get_status": {"description": "Orders in the queue and on the belt, and the state of every box.", "args": {}},
    "list_orders": {
        "description": "Recent orders with status, contents, shortage and the vision QA verdict of their box.",
        "args": {"limit": "int, default 10"},
    },
    "place_order": {
        "description": "Send one restock order (one box). Returns what will ship and any shortage, or a rejection.",
        "args": {
            "items": 'object, product -> count, e.g. {"apple": 2}',
            "allow_partial": "bool, default true; false rejects the order if anything is missing",
        },
    },
    "refill_stock": {
        "description": "Supplier delivery to the shelves. Without arguments every crate is filled up.",
        "args": {"item": "optional product name", "count": "optional int"},
    },
    "inspect_shelves": {
        "description": "Vision check of every crate for bruised fruit; the fruit it finds is set aside (not sold) "
        "until a refill takes it away. Returns how many were set aside per product.",
        "args": {},
    },
    "check_spills": {
        "description": "Vision check: look for fruit lying outside the crates and boxes at every station.",
        "args": {},
    },
}


def _log_text(value: Any, limit: int = 300) -> str:
    """A user- or model-provided value for one log line: line breaks escaped (no forged log entries), truncated."""
    return str(value).replace("\r", "\\r").replace("\n", "\\n")[:limit]


def _tool_list() -> str:
    lines = []
    for name, t in TOOLS.items():
        args = ", ".join(f"{k}: {v}" for k, v in t["args"].items()) or "none"
        lines.append(f"- {name}: {t['description']} Args: {args}.")
    return "\n".join(lines)


class Agent:
    def __init__(self, srv, llm: LLMClient, perception):
        self.srv, self.rt, self.llm, self.perception = srv, srv.rt, llm, perception
        self.cfg = srv.rt.cfg.agent
        self.history: collections.deque[list[dict]] = collections.deque(maxlen=max(1, self.cfg.history_turns))
        self.placed: set[str] = set()  # request IDs of the orders place_order sent
        self.lock = asyncio.Lock()
        self._orders = 0
        scene = self.rt.cfg.scene
        caps = [t.capacity for _s, t in scene.world_trays() if t.is_crate]
        self.system = SYSTEM.format(
            items=", ".join(sorted(self.rt.world.items)),
            capacity=scene.box.capacity,
            crate_capacity=max(caps) if caps else "its capacity",
            tools=_tool_list(),
        )

    @property
    def busy(self) -> bool:
        return self.lock.locked()

    def reset(self) -> None:
        self.history.clear()

    def _publish(self, run_id: str, **kw) -> None:
        self.srv.hub.publish({"type": "agent_step", "run_id": run_id, **kw}, socket_clients=False)

    async def _request(self, msg: dict) -> dict:
        return await asyncio.wrap_future(self.srv.request(msg))

    async def run_tool(self, name: str, args: dict) -> Any:
        if name == "get_stock":
            return (await self._request({"cmd": "status"}))["stock"]
        if name == "get_status":
            st = await self._request({"cmd": "status"})
            return {k: st[k] for k in ("busy", "current", "queue", "boxes")}
        if name == "list_orders":
            limit = int(args.get("limit") or 10)
            return await asyncio.wrap_future(self.srv.call_in_sim(lambda rt: order_rows(rt, self.perception, limit)))
        if name == "place_order":
            self._orders += 1
            return await self._request(
                {
                    "cmd": "restock",
                    "items": args.get("items"),
                    "allow_partial": bool(args.get("allow_partial", True)),
                    "request_id": f"AGENT-{self._orders:04d}",  # never the model's: a reused ID is rejected
                }
            )
        if name == "refill_stock":
            msg: dict[str, Any] = {"cmd": "refill"}
            if args.get("item"):
                msg["item"] = args["item"]
            if args.get("count") is not None:
                msg["count"] = int(args["count"])
            return await self._request(msg)
        if name == "inspect_shelves":
            res = await self.perception.audit_shelves()
            # only what the cameras saw: the simulator's truth (found / missed) is for the UI, not the agent
            return {
                "summary": res["summary"],
                "crates": [{k: c[k] for k in ("item", "shown", "flagged", "error") if k in c} for c in res["crates"]],
            }
        if name == "check_spills":
            res = await self.perception.check_spills()
            return {"summary": res["summary"], "stations": [_strip(s) for s in res["stations"]]}
        raise ValueError(f"unknown tool {name!r}; use one of {sorted(TOOLS)}")

    async def chat(self, message: str, run_id: str | None = None) -> dict:
        run_id = run_id or f"run-{random.randrange(16**6):06x}"
        async with self.lock:
            messages: list[dict] = [{"role": "system", "content": self.system}]
            for turn in self.history:
                messages += turn
            start = len(messages)
            messages.append({"role": "user", "content": message})
            self._publish(run_id, kind="user", text=message)
            log.info("%s user: %s", _log_text(run_id, 64), _log_text(message))
            steps: list[dict] = []
            answer = None
            corrections = 0
            for _ in range(self.cfg.max_steps):
                try:
                    text = await self.llm.chat(
                        messages, max_tokens=self.cfg.max_tokens, temperature=self.cfg.temperature
                    )
                except LLMError as e:
                    answer = f"The model is not available: {e}"
                    break
                action = parse_json(text)
                if not isinstance(action, dict) or ("tool" not in action and "answer" not in action):
                    answer = text  # a plain-text reply ends the run
                elif "answer" in action and "tool" not in action:
                    answer = str(action["answer"])
                if answer is not None:
                    invented = sorted(set(ORDER_ID.findall(answer)) - self.placed)
                    if not invented or corrections >= 2:
                        break
                    # Models copy earlier answers ("Order placed: AGENT-0004") and claim orders they never sent.
                    corrections += 1
                    log.warning(
                        "%s answer names orders that were never placed: %s", _log_text(run_id, 64), _log_text(invented)
                    )
                    messages.append({"role": "assistant", "content": text})
                    messages.append(
                        {
                            "role": "user",
                            "content": f"No order {', '.join(invented)} exists: you did not call place_order for it. "
                            "Call the tool to place the order, or answer without claiming one.",
                        }
                    )
                    answer = None
                    continue
                assert isinstance(action, dict)
                thought = str(action.get("thought", ""))
                name, args = str(action.get("tool")), action.get("args") or {}
                self._publish(run_id, kind="tool_call", thought=thought, tool=name, args=args)
                try:
                    result = await self.run_tool(name, args if isinstance(args, dict) else {})
                    ok = True
                except Exception as e:  # report the error to the model; it can correct itself
                    result, ok = {"error": str(e)}, False
                if name == "place_order" and isinstance(result, dict) and result.get("request_id"):
                    self.placed.add(str(result["request_id"]))
                result_text = json.dumps(result, default=str)[:4000]
                log.info(
                    "%s %s(%s) -> %s%s",
                    _log_text(run_id, 64),
                    _log_text(name, 64),
                    _log_text(json.dumps(args)),
                    "" if ok else "ERROR ",
                    _log_text(result_text),
                )
                self._publish(run_id, kind="tool_result", tool=name, ok=ok, result=result)
                steps.append({"thought": thought, "tool": name, "args": args, "ok": ok, "result": result})
                messages.append({"role": "assistant", "content": text})
                messages.append({"role": "user", "content": f"Result of {name}: {result_text}"})
            if answer is None:
                answer = "I stopped after the maximum number of steps; see the steps above for what was done."
            # Keep the tool calls in the history: with only question / answer pairs, the model sees earlier orders
            # "placed" without a tool call and answers the next request the same way.
            turn = [
                {**m, "content": m["content"][:600]} if m["content"].startswith("Result of ") else m
                for m in messages[start:]
            ]
            self.history.append(turn + [{"role": "assistant", "content": json.dumps({"answer": answer})}])
            log.info("%s answer after %d tool call(s): %s", _log_text(run_id, 64), len(steps), _log_text(answer))
            self._publish(run_id, kind="answer", text=answer)
            return {"run_id": run_id, "answer": answer, "steps": steps}


def _strip(row: dict) -> dict:
    return {k: v for k, v in row.items() if k != "image_id"}


def order_rows(rt, perception, limit: int = 20) -> list[dict]:
    """Newest orders first (simulation thread)."""
    rows = []
    for req in list(rt.orch.requests.values())[-limit:][::-1]:
        row = {
            "request_id": req.id,
            "status": req.status,
            "items": req.items,
            "will_ship": req.will_ship,
            "packed": req.packed,
            "shortage": req.shortage,
        }
        if req.error:
            row["error"] = req.error
        qa = perception.box_qa.get(req.id) if perception else None
        if qa:
            row["box_qa"] = {k: qa.get(k) for k in ("verdict", "observed", "expected", "image_id")}
        rows.append(row)
    return rows
