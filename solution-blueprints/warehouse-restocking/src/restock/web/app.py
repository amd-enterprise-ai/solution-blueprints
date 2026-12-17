# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Web UI and HTTP API, served on the network thread's event loop next to the TCP socket server.

GET  /                      single-page UI (React build in frontend/dist, or $RESTOCK_UI_DIR)
GET  /health                liveness / readiness
GET  /api/state             stock, stations, orders, boxes, cameras, agent and automation status
POST /api/order             {"items": {"apple": 2}, "allow_partial": true, "request_id": "PO-1"}
POST /api/order/random      a random order from the available stock
POST /api/refill            {"item": "apple", "count": 4} (both optional)
POST /api/view              {"camera": "demo", "panel": false}
POST /api/auto              {"enabled": true, "interval_s": 30}
POST /api/agent/chat        {"message": "..."}  (steps arrive as agent_step events)
POST /api/agent/reset       forget the conversation
POST /api/inspect/shelves   vision shelf audit
POST /api/inspect/spills    vision spill check
GET  /api/images/{id}       the camera image a vision check used
GET  /events                server-sent events: every simulation event, vision result and agent step
GET  /stream.mjpg           live camera stream
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import random
from pathlib import Path
from typing import Any

from aiohttp import web
from restock.agent import Agent, LLMClient, Perception
from restock.agent.agent import order_rows
from restock.sim.camera import Cameras
from restock.web.stream import FrameStreamer

log = logging.getLogger("restock.web")
TITLE = os.environ.get("APP_TITLE") or "Warehouse Restocking"
UI_DIR = Path(os.environ.get("RESTOCK_UI_DIR") or Path(__file__).resolve().parents[3] / "frontend" / "dist")
NO_UI = """<!doctype html><title>Warehouse Restocking</title><body style="font-family:sans-serif;padding:2em">
<h1>The web UI is not built</h1><p>Build it once with <code>cd frontend &amp;&amp; npm ci &amp;&amp; npm run build</code>,
or set RESTOCK_UI_DIR. The API (<a href="/api/state">/api/state</a>) and the stream
(<a href="/stream.mjpg">/stream.mjpg</a>) work without it.</p></body>"""


def _json(data: Any, status: int = 200) -> web.Response:
    return web.json_response(data, status=status, dumps=lambda o: json.dumps(o, default=str))


def _error(msg: str, status: int = 400) -> web.Response:
    return _json({"type": "error", "error": msg}, status)


async def _body(request: web.Request) -> dict:
    if not request.can_read_body:
        return {}
    try:
        data = await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise web.HTTPBadRequest(text=json.dumps({"error": "body is not valid JSON"}), content_type="application/json")
    if not isinstance(data, dict):
        raise web.HTTPBadRequest(
            text=json.dumps({"error": "body must be a JSON object"}), content_type="application/json"
        )
    return data


def random_order(stock: dict[str, dict[str, int]], capacity: int, rng: random.Random) -> dict[str, int]:
    """1-3 product types with stock, 1-3 units each, within the box capacity."""
    avail = [t for t, s in stock.items() if s.get("available", 0) > 0]
    if not avail:
        return {}
    order: dict[str, int] = {}
    for t in rng.sample(avail, k=min(len(avail), rng.randint(1, 3))):
        n = min(rng.randint(1, 3), stock[t]["available"], capacity - sum(order.values()))
        if n > 0:
            order[t] = n
    return order


class WebApp:
    def __init__(self, srv, streamer: FrameStreamer, llm: LLMClient, perception: Perception, agent: Agent):
        self.srv, self.rt = srv, srv.rt
        self.streamer, self.llm, self.perception, self.agent = streamer, llm, perception, agent
        self.auto = {"enabled": False, "interval_s": 30.0}
        self._auto_wake = asyncio.Event()
        self._rng = random.Random()
        self._order_seq = 0
        self.app = web.Application(client_max_size=1 << 20)
        r = self.app.router
        r.add_get("/", self.index)
        r.add_get("/health", self.health)
        r.add_get("/api/state", self.state)
        r.add_post("/api/order", self.order)
        r.add_post("/api/order/random", self.order_random)
        r.add_post("/api/refill", self.refill)
        r.add_post("/api/view", self.view)
        r.add_post("/api/auto", self.set_auto)
        r.add_post("/api/agent/chat", self.agent_chat)
        r.add_post("/api/agent/reset", self.agent_reset)
        r.add_post("/api/inspect/shelves", self.inspect_shelves)
        r.add_post("/api/inspect/spills", self.inspect_spills)
        r.add_get("/api/images/{image_id}", self.image)
        r.add_get("/events", self.events)
        r.add_get("/stream.mjpg", self.stream)
        if (UI_DIR / "assets").is_dir():
            r.add_static("/assets", UI_DIR / "assets")

    async def start(self) -> None:
        cfg = self.rt.cfg
        runner = web.AppRunner(self.app, access_log=None)
        await runner.setup()
        await web.TCPSite(runner, self.srv.host, cfg.web.port).start()
        log.info("web UI on http://%s:%d", self.srv.host, cfg.web.port)
        loop = asyncio.get_running_loop()
        self._tasks = [loop.create_task(self._auto_loop()), loop.create_task(self.perception.run_periodic())]
        if self.llm.configured:
            loop.create_task(self._probe_llm())

    async def _probe_llm(self) -> None:
        """Log when the model endpoint becomes ready (an AIM can take minutes to load the model)."""
        while not self.srv.stop.is_set():
            st = await self.llm.status()
            if st.get("ready"):
                log.info("model endpoint ready: %s", st.get("model"))
                return
            await asyncio.sleep(15)

    async def _sim(self, fn):
        return await asyncio.wrap_future(self.srv.call_in_sim(fn))

    async def _cmd(self, msg: dict) -> dict:
        return await asyncio.wrap_future(self.srv.request(msg))

    # ---------------- pages
    async def index(self, request: web.Request) -> web.StreamResponse:
        if not (UI_DIR / "index.html").is_file():
            return web.Response(text=NO_UI, content_type="text/html")
        return web.FileResponse(UI_DIR / "index.html")

    async def health(self, request: web.Request) -> web.Response:
        return _json({"status": "ok", "sim_running": not self.srv.stop.is_set()})

    # ---------------- state
    def _snapshot(self, rt) -> dict:
        w = rt.world
        return {
            "sim_time": round(w.time, 3),
            "items": list(w.items),
            "box_capacity": rt.cfg.scene.box.capacity,
            "stock": w.stock(),
            "stations": [
                {"name": s.name, "items": list(s.items), "state": self.streamer.overlay.stations.get(s.name, "idle")}
                for s in w.stations
            ],
            "orders": order_rows(rt, self.perception, 25),
            "queue": [r.id for r in rt.orch.queue],
            "boxes": [
                {"name": b.name, "state": b.state.value, "request_id": b.request_id}
                for b in w.conveyor.boxes
                if b.state.value != "parked"
            ],
        }

    async def state(self, request: web.Request) -> web.Response:
        snap = await self._sim(self._snapshot)
        snap.update(
            title=TITLE,
            cameras=self.streamer.cameras.names,
            camera=self.streamer.camera,
            panel=self.streamer.panel,
            auto=self.auto,
            agent={**(await self.llm.status()), "busy": self.agent.busy},
            perception={"enabled": self.perception.enabled, "box_qa": self.perception.cfg.box_qa},
            vision=list(self.perception.results)[-10:],
        )
        return _json(snap)

    # ---------------- orders and stock
    def _next_id(self, prefix: str) -> str:
        self._order_seq += 1
        return f"{prefix}-{self._order_seq:04d}"

    async def order(self, request: web.Request) -> web.Response:
        body = await _body(request)
        msg = {"cmd": "restock", "items": body.get("items"), "allow_partial": body.get("allow_partial", True)}
        msg["request_id"] = str(body.get("request_id") or self._next_id("WEB"))
        reply = await self._cmd(msg)
        return _json(reply, 400 if reply.get("type") == "error" else 200)

    async def _random(self, prefix: str) -> dict:
        stock = (await self._cmd({"cmd": "status"}))["stock"]
        items = random_order(stock, self.rt.cfg.scene.box.capacity, self._rng)
        if not items:
            return {"type": "error", "error": "no stock available; refill the shelves"}
        return await self._cmd({"cmd": "restock", "items": items, "request_id": self._next_id(prefix)})

    async def order_random(self, request: web.Request) -> web.Response:
        reply = await self._random("RND")
        return _json(reply, 400 if reply.get("type") == "error" else 200)

    async def refill(self, request: web.Request) -> web.Response:
        body = await _body(request)
        msg: dict[str, Any] = {"cmd": "refill"}
        if body.get("item"):
            msg["item"] = body["item"]
        if body.get("count") not in (None, ""):
            msg["count"] = body["count"]
        reply = await self._cmd(msg)
        return _json(reply, 400 if reply.get("type") == "error" else 200)

    async def view(self, request: web.Request) -> web.Response:
        body = await _body(request)
        try:
            self.streamer.set_view(body.get("camera"), body.get("panel"))
        except ValueError as e:
            return _error(str(e))
        return _json({"camera": self.streamer.camera, "panel": self.streamer.panel})

    # ---------------- automatic orders
    async def set_auto(self, request: web.Request) -> web.Response:
        body = await _body(request)
        if "enabled" in body:
            self.auto["enabled"] = bool(body["enabled"])
        if body.get("interval_s") is not None:
            try:
                self.auto["interval_s"] = min(max(float(body["interval_s"]), 5.0), 3600.0)
            except (TypeError, ValueError):
                return _error("'interval_s' must be a number")
        self._auto_wake.set()
        self.srv.hub.publish({"type": "auto_orders", **self.auto}, socket_clients=False)
        return _json(self.auto)

    async def _auto_loop(self) -> None:
        while not self.srv.stop.is_set():
            if not self.auto["enabled"]:
                self._auto_wake.clear()
                await self._auto_wake.wait()
                continue
            try:
                status = await self._cmd({"cmd": "status"})
                if len(status["queue"]) < 2:  # do not pile up orders faster than the robots pack them
                    await self._random("AUTO")
            except Exception:
                log.exception("automatic order failed")
            self._auto_wake.clear()
            try:
                await asyncio.wait_for(self._auto_wake.wait(), timeout=self.auto["interval_s"])
            except TimeoutError:
                pass  # the interval passed: send the next order

    # ---------------- agent and vision
    async def agent_chat(self, request: web.Request) -> web.Response:
        body = await _body(request)
        message = str(body.get("message") or "").strip()
        if not message:
            return _error("'message' is required")
        if len(message) > 2000:
            return _error("'message' is too long (max 2000 characters)")
        if not self.llm.configured:
            return _error("no model endpoint configured (set LLM_BASE_URL)", 503)
        if self.agent.busy:
            return _error("the agent is busy with another request", 409)
        return _json(await self.agent.chat(message))

    async def agent_reset(self, request: web.Request) -> web.Response:
        self.agent.reset()
        return _json({"ok": True})

    async def _inspect(self, fn) -> web.Response:
        if not self.perception.enabled:
            return _error("no model endpoint configured (set LLM_BASE_URL)", 503)
        return _json(await fn())

    async def inspect_shelves(self, request: web.Request) -> web.Response:
        return await self._inspect(self.perception.audit_shelves)

    async def inspect_spills(self, request: web.Request) -> web.Response:
        return await self._inspect(self.perception.check_spills)

    async def image(self, request: web.Request) -> web.Response:
        jpeg = self.perception.images.get(request.match_info["image_id"])
        if jpeg is None:
            raise web.HTTPNotFound()
        return web.Response(body=jpeg, content_type="image/jpeg", headers={"Cache-Control": "max-age=3600"})

    # ---------------- streams
    async def events(self, request: web.Request) -> web.StreamResponse:
        resp = web.StreamResponse(headers={"Content-Type": "text/event-stream", "Cache-Control": "no-cache"})
        await resp.prepare(request)
        q = self.srv.hub.subscribe()
        try:
            while True:
                try:
                    msg = await asyncio.wait_for(q.get(), timeout=15)
                    await resp.write(f"data: {json.dumps(msg, default=str)}\n\n".encode())
                except TimeoutError:
                    await resp.write(b": keep-alive\n\n")
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        finally:
            self.srv.hub.subscribers.discard(q)
        return resp

    async def stream(self, request: web.Request) -> web.StreamResponse:
        resp = web.StreamResponse(
            headers={"Content-Type": "multipart/x-mixed-replace; boundary=frame", "Cache-Control": "no-cache"}
        )
        await resp.prepare(request)
        try:
            async for jpeg in self.streamer.frames():
                await resp.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(jpeg))
                await resp.write(jpeg + b"\r\n")
        except (ConnectionResetError, asyncio.CancelledError):
            pass  # the browser closed the stream
        return resp


def attach_web(srv) -> WebApp:
    """Create the cameras, stream, model client, vision checks, agent and web app, started with the server."""
    rt = srv.rt
    cameras = Cameras(rt.world)
    rt.close_hooks.append(cameras.close)
    streamer = FrameStreamer(rt, cameras)
    llm = LLMClient(rt.cfg.agent.base_url, rt.cfg.agent.model, timeout_s=rt.cfg.agent.timeout_s)
    perception = Perception(srv, llm, cameras)
    if llm.configured and rt.cfg.perception.quality_check and rt.cfg.scene.bruised_per_crate > 0:
        for ctx in rt.contexts:
            ctx.inspect_crate = perception.check_crate
    if llm.configured and rt.cfg.perception.box_qa:
        for ctx in rt.contexts:
            ctx.inspect_box = perception.check_box
    agent = Agent(srv, llm, perception)
    app = WebApp(srv, streamer, llm, perception, agent)
    srv.startup.append(app.start)
    return app
