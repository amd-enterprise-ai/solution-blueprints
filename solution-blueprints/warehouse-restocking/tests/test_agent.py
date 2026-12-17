# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Tests of the AI layer without a model endpoint or MuJoCo: reply parsing, the agent loop and helpers."""

import asyncio
import json
import random
from types import SimpleNamespace

import numpy as np
from restock.agent.agent import Agent
from restock.agent.llm import LLMError, parse_json
from restock.agent.perception import _count_pieces, _number, _numbers, mark_fruit
from restock.config import SimConfig
from restock.web.app import random_order


def test_parse_json_finds_the_object_in_fenced_or_chatty_replies():
    assert parse_json('{"tool": "get_stock", "args": {}}') == {"tool": "get_stock", "args": {}}
    assert parse_json('```json\n{"apple": 2}\n```') == {"apple": 2}
    assert parse_json('Sure! {"spilled": false, "where": "a {curly} note"} hope that helps') == {
        "spilled": False,
        "where": "a {curly} note",
    }
    assert parse_json('[1, 2] then {not json} and {"ok": 1}') == {"ok": 1}
    assert parse_json("no json here") is None


def test_vision_helpers():
    items = ["apple", "kiwi", "pear"]
    pieces = [{"type": "Kiwis"}, {"type": " apple "}, {"type": "kiwi"}, {"type": "banana"}, "pear", 3, {}]
    assert _count_pieces(pieces, items) == {"kiwi": 2, "apple": 1, "pear": 1}
    assert _count_pieces("not a list", items) == {}
    assert [_number(v) for v in (12, "12", 11.6, "about 12", -1, None)] == [12, 12, 12, None, None, None]
    assert _numbers([3, "7", "#2", 3, 0, 99, "x"], 10) == [3, 7, 2] and _numbers("3, 7", 10) == []
    # marks in reading order: top row left to right, then the next row; points outside the image get none
    pixels = np.array([[300.0, 200.0], [100.0, 40.0], [50.0, 200.0], [300.0, 42.0], [900.0, 100.0]])
    _img, order = mark_fruit(np.zeros((300, 400, 3), np.uint8), pixels)
    assert order == [1, 3, 2, 0]


def test_random_order_respects_stock_and_capacity():
    stock = {"apple": {"available": 1}, "kiwi": {"available": 0}, "pear": {"available": 9}}
    rng = random.Random(1)
    for _ in range(50):
        order = random_order(stock, 3, rng)
        assert order and "kiwi" not in order and sum(order.values()) <= 3 and order.get("apple", 0) <= 1
    assert random_order({"apple": {"available": 0}}, 12, rng) == {}


class _FakeLLM:
    def __init__(self, replies):
        self.replies, self.calls = list(replies), []

    async def chat(self, messages, **kw):
        self.calls.append(list(messages))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


class _FakeAgent(Agent):
    """The agent loop with stubbed tools (no simulation)."""

    def __init__(self, llm, tool_results):
        cfg = SimConfig()
        cfg.agent.max_steps, cfg.agent.history_turns = 4, 2
        world = SimpleNamespace(items={i.name: i for i in cfg.scene.items})
        super().__init__(SimpleNamespace(rt=SimpleNamespace(cfg=cfg, world=world)), llm, perception=None)
        self.tool_results, self.published = tool_results, []

    def _publish(self, run_id, **kw):
        self.published.append(kw)

    async def run_tool(self, name, args):
        result = self.tool_results[name]
        if isinstance(result, Exception):
            raise result
        return result


def test_agent_runs_tools_until_it_answers_and_reports_tool_errors():
    llm = _FakeLLM(
        [
            '{"thought": "check", "tool": "get_stock", "args": {}}',
            '{"tool": "place_order", "args": {"items": {"banana": 1}}}',
            '{"thought": "done", "answer": "No bananas; placed nothing."}',
        ]
    )
    agent = _FakeAgent(llm, {"get_stock": {"apple": {"available": 3}}, "place_order": ValueError("unknown item")})
    out = asyncio.run(agent.chat("send a banana", run_id="r1"))
    assert out["answer"] == "No bananas; placed nothing."
    assert [(s["tool"], s["ok"]) for s in out["steps"]] == [("get_stock", True), ("place_order", False)]
    # the tool error went back to the model as a result, and the conversation alternates user / assistant
    assert "unknown item" in llm.calls[2][-1]["content"]
    assert [m["role"] for m in llm.calls[2]] == ["system", "user", "assistant", "user", "assistant", "user"]
    assert agent.history[-1][0] == {"role": "user", "content": "send a banana"}
    assert '"tool": "place_order"' in agent.history[-1][3]["content"]  # earlier tool calls stay in the context
    assert json.loads(agent.history[-1][-1]["content"]) == {"answer": "No bananas; placed nothing."}


def test_agent_is_told_to_call_the_tool_when_it_claims_an_order_it_never_placed():
    llm = _FakeLLM(
        [
            '{"answer": "Order placed: AGENT-0009."}',
            '{"tool": "place_order", "args": {"items": {"apple": 1}}}',
            '{"answer": "Order placed: AGENT-0001."}',
        ]
    )
    agent = _FakeAgent(llm, {"place_order": {"type": "ack", "request_id": "AGENT-0001"}})
    out = asyncio.run(agent.chat("send an apple"))
    assert out["answer"] == "Order placed: AGENT-0001."
    assert [s["tool"] for s in out["steps"]] == ["place_order"]
    assert "AGENT-0009" in llm.calls[1][-1]["content"] and "place_order" in llm.calls[1][-1]["content"]


def test_agent_ends_on_plain_text_and_on_model_errors():
    agent = _FakeAgent(_FakeLLM(["All good, nothing to do."]), {})
    assert asyncio.run(agent.chat("hi"))["answer"] == "All good, nothing to do."
    agent = _FakeAgent(_FakeLLM([LLMError("down")]), {})
    assert "not available" in asyncio.run(agent.chat("hi"))["answer"]


def test_shelf_audit_sets_flagged_fruit_aside():
    import concurrent.futures

    from restock.agent.perception import Perception
    from restock.sim.camera import Cameras
    from restock.world import World

    class _Model:
        configured = True

        async def chat(self, messages, **kw):
            return '{"bruised": [1, 2]}'

    w = World(SimConfig())
    rt = SimpleNamespace(cfg=w.cfg, world=w, add_listener=lambda fn: None)

    def call_in_sim(fn):
        fut: concurrent.futures.Future = concurrent.futures.Future()
        fut.set_result(fn(rt))
        return fut

    srv = SimpleNamespace(rt=rt, call_in_sim=call_in_sim, hub=SimpleNamespace(loop=None, publish=lambda *a, **k: None))
    cameras = Cameras(w)
    try:
        res = asyncio.run(Perception(srv, _Model(), cameras).audit_shelves())
    finally:
        cameras.close()
    assert [c["item"] for c in res["crates"]] == list(w.items) and all(c["flagged"] == 2 for c in res["crates"])
    assert {t: sum(w.item_type[n] == t for n in w.rejected) for t in w.items} == {t: 2 for t in w.items}
    assert set(w.crate_checked) == set(w.items)  # the robots do not check these crates again right away


def test_spill_check_reports_an_answer_without_a_verdict_as_an_error():
    import concurrent.futures

    from restock.agent.perception import Perception
    from restock.sim.camera import Cameras
    from restock.world import World

    class _Model:
        configured = True

        async def chat(self, messages, **kw):
            return '{"where": "the table looks clear"}'

    w = World(SimConfig())
    rt = SimpleNamespace(cfg=w.cfg, world=w, add_listener=lambda fn: None)

    def call_in_sim(fn):
        fut: concurrent.futures.Future = concurrent.futures.Future()
        fut.set_result(fn(rt))
        return fut

    srv = SimpleNamespace(rt=rt, call_in_sim=call_in_sim, hub=SimpleNamespace(loop=None, publish=lambda *a, **k: None))
    cameras = Cameras(w)
    try:
        res = asyncio.run(Perception(srv, _Model(), cameras).check_spills())
    finally:
        cameras.close()
    assert all(s["spilled"] is None and s["agrees"] is None and "error" in s for s in res["stations"])


def test_render_thread_skips_cancelled_jobs():
    import threading

    from restock.sim.camera import Cameras
    from restock.world import World

    cameras = Cameras(World(SimConfig()))
    try:
        gate = threading.Event()
        busy = cameras.submit(lambda c: gate.wait(5))
        queued = cameras.submit(lambda c: "never")
        assert queued.cancel()  # a timed-out vision check
        gate.set()
        assert busy.result(5) is True
        assert cameras.submit(lambda c: "next").result(5) == "next"  # the render thread is still alive
    finally:
        cameras.close()
