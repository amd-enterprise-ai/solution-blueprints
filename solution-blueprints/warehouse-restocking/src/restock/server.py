# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""TCP server: newline-delimited JSON (one JSON object per line) on port 5555.

Commands (client -> sim):
    {"cmd": "restock", "request_id": "PO-1", "items": {"orange": 3, "apple": 2}}   # "allow_partial": false optional
    {"cmd": "status"}
    {"cmd": "refill", "item": "apple", "count": 4}   # supplier delivery to the shelf; item and count optional
    {"cmd": "ping"}

Replies (sim -> the client that sent the command):
    ack (with will_ship / shortage) | rejected (no stock, no box) | error (bad command) | status | pong

Events (sim -> every connected client):
    accepted, rejected, started, box_called, box_arrived, item_packed, item_short, skill_retry,
    dispatched, box_exited, completed (status complete | partial, shortage), failed, item_lost,
    stock_refilled

The physics loop runs on the main thread (the MuJoCo viewer needs it). The network runs
on an asyncio thread. Commands cross over through a queue and run between control ticks,
so the simulation stays single-threaded.
"""

from __future__ import annotations

import argparse
import asyncio
import concurrent.futures
import json
import logging
import os
import queue
import threading
import time
from collections.abc import Awaitable, Callable
from typing import Any

from restock.config import load_config
from restock.orchestration import OrderRejected, RequestError
from restock.sim import SimRuntime

log = logging.getLogger("restock.server")
PROTOCOL_VERSION = 2


class EventHub:
    """Fan-out of events to all connected socket clients and in-process subscribers (thread-safe)."""

    def __init__(self) -> None:
        self.loop: asyncio.AbstractEventLoop | None = None
        self.clients: set[asyncio.StreamWriter] = set()
        self.subscribers: set[asyncio.Queue] = set()  # web UI event streams; used on the network loop only

    def publish(self, msg: dict[str, Any], socket_clients: bool = True) -> None:
        """Send to every subscriber; socket clients only get protocol messages (`socket_clients`)."""
        if self.loop is None:
            return
        line = (json.dumps(msg) + "\n").encode() if socket_clients else None
        self.loop.call_soon_threadsafe(self._broadcast, line, msg)

    def subscribe(self, maxsize: int = 1000) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize)
        self.subscribers.add(q)
        return q

    def send_to(self, writer: asyncio.StreamWriter, msg: dict[str, Any]) -> None:
        if self.loop is not None:
            self.loop.call_soon_threadsafe(self._write, writer, (json.dumps(msg) + "\n").encode())

    def _broadcast(self, line: bytes | None, msg: dict[str, Any]) -> None:
        if line is not None:
            for w in list(self.clients):
                self._write(w, line)
        for q in list(self.subscribers):
            if q.full():  # a slow browser tab: drop its oldest event
                q.get_nowait()
            q.put_nowait(msg)

    def _write(self, w: asyncio.StreamWriter, line: bytes) -> None:
        if w.is_closing():
            self.clients.discard(w)
            return
        w.write(line)


ReplyTarget = asyncio.StreamWriter | concurrent.futures.Future


class SimServer:
    def __init__(self, runtime: SimRuntime, host: str, port: int):
        self.rt, self.host, self.port = runtime, host, port
        self.hub = EventHub()
        self.inbox: queue.Queue[tuple[dict, ReplyTarget]] = queue.Queue()
        self.jobs: queue.Queue[tuple[Callable[[SimRuntime], Any], concurrent.futures.Future]] = queue.Queue()
        #: coroutines started on the network loop next to the socket server (web UI, background tasks)
        self.startup: list[Callable[[], Awaitable[None]]] = []
        self.ready = threading.Event()
        self.stop = threading.Event()
        runtime.add_listener(lambda ev: self.hub.publish({**ev, "event": True}))

    # ---------------- in-process API (any thread)
    def request(self, msg: dict) -> concurrent.futures.Future:
        """Run a protocol command (same as a socket client) and get its direct reply."""
        fut: concurrent.futures.Future = concurrent.futures.Future()
        self.inbox.put((msg, fut))
        return fut

    def call_in_sim(self, fn: Callable[[SimRuntime], Any]) -> concurrent.futures.Future:
        """Run fn(runtime) on the simulation thread between two control ticks (reads, rendering)."""
        fut: concurrent.futures.Future = concurrent.futures.Future()
        self.jobs.put((fn, fut))
        return fut

    # ---------------- network thread
    def start_network(self) -> threading.Thread:
        th = threading.Thread(target=self._net_main, name="restock-net", daemon=True)
        th.start()
        if not self.ready.wait(5):
            raise RuntimeError("server did not start")
        return th

    def _net_main(self) -> None:
        loop = asyncio.new_event_loop()
        self.hub.loop = loop
        asyncio.set_event_loop(loop)

        async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            peer = writer.get_extra_info("peername")
            log.info("client connected %s", peer)
            self.hub.clients.add(writer)
            self.hub._write(
                writer,
                (
                    json.dumps({"type": "hello", "protocol": PROTOCOL_VERSION, "items": sorted(self.rt.world.items)})
                    + "\n"
                ).encode(),
            )
            try:
                while not reader.at_eof():
                    line = await reader.readline()
                    if not line:
                        break
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        msg = json.loads(line)
                        if not isinstance(msg, dict):
                            raise ValueError("message must be a JSON object")
                    except ValueError as e:
                        self.hub._write(
                            writer, (json.dumps({"type": "error", "error": f"bad json: {e}"}) + "\n").encode()
                        )
                        continue
                    self.inbox.put((msg, writer))
            except (ConnectionError, asyncio.IncompleteReadError):
                pass  # the client went away; clean up below
            finally:
                self.hub.clients.discard(writer)
                writer.close()
                log.info("client disconnected %s", peer)

        async def main() -> None:
            srv = await asyncio.start_server(handle, self.host, self.port)
            self.port = srv.sockets[0].getsockname()[1]
            log.info("listening on %s:%d", self.host, self.port)
            for start in self.startup:
                await start()
            self.ready.set()
            async with srv:
                while not self.stop.is_set():
                    await asyncio.sleep(0.1)

        loop.run_until_complete(main())

    # ---------------- sim thread
    def handle_commands(self) -> None:
        while True:
            try:
                fn, fut = self.jobs.get_nowait()
            except queue.Empty:
                break
            try:
                fut.set_result(fn(self.rt))
            except Exception as e:
                fut.set_exception(e)
        while True:
            try:
                msg, target = self.inbox.get_nowait()
            except queue.Empty:
                return
            for h in self.rt.command_hooks:
                h(msg)
            try:
                reply = self.execute(msg)
            except OrderRejected as e:
                reply = {"type": "rejected", "cmd": msg.get("cmd"), **e.payload}
            except RequestError as e:
                reply = {"type": "error", "cmd": msg.get("cmd"), "request_id": msg.get("request_id"), "error": str(e)}
            except Exception as e:  # never kill the sim because of one bad command
                log.exception("command failed")
                reply = {"type": "error", "cmd": msg.get("cmd"), "error": f"internal: {e}"}
            for h in self.rt.reply_hooks:
                h(reply)
            if isinstance(target, concurrent.futures.Future):
                target.set_result(reply)
            else:
                self.hub.send_to(target, reply)

    def execute(self, msg: dict) -> dict:
        cmd = msg.get("cmd")
        w = self.rt.world
        if cmd == "restock":
            req = self.rt.orch.submit(msg.get("items") or {}, msg.get("request_id"), msg.get("allow_partial", True))
            ack = {"type": "ack", "cmd": cmd, "request_id": req.id, "items": req.items, "will_ship": req.will_ship}
            if req.shortage:
                ack["shortage"] = req.shortage
            return ack
        if cmd == "status":
            o = self.rt.orch
            return {
                "type": "status",
                "sim_time": round(w.time, 3),
                "busy": o.busy(),
                "current": o.current.id if o.current else None,
                "queue": [r.id for r in o.queue],
                "stock": w.stock(),
                "boxes": {
                    b.name: {"state": b.state.value, "y": round(b.y, 3), "request_id": b.request_id}
                    for b in w.conveyor.boxes
                },
            }
        if cmd == "refill":
            item, count = msg.get("item"), msg.get("count")
            if item is not None and item not in w.items:
                raise RequestError(f"unknown item {item!r}")
            if count is not None and (not isinstance(count, int) or isinstance(count, bool) or count < 0):
                raise RequestError("'count' must be a non-negative integer")
            return {"type": "ack", "cmd": cmd, "moved": w.refill(item, count), "stock": w.stock()}
        if cmd == "ping":
            return {"type": "pong", "sim_time": round(w.time, 3)}
        raise RequestError(f"unknown cmd {cmd!r}; use restock | status | refill | ping")

    def serve_forever(self, realtime: bool = True, viewer=None) -> None:
        cfg = self.rt.cfg
        wall0, sim0 = time.perf_counter(), self.rt.world.time
        try:
            while not self.stop.is_set():
                if viewer is not None and not viewer.is_running():
                    break
                self.handle_commands()
                self.rt.tick()
                if viewer is not None:
                    viewer.sync()
                if realtime and cfg.realtime_factor > 0:
                    lag = (self.rt.world.time - sim0) / cfg.realtime_factor - (time.perf_counter() - wall0)
                    if lag > 0:
                        time.sleep(lag)
                    elif lag < -1.0:  # fell behind (slow machine): do not try to catch up
                        wall0, sim0 = time.perf_counter(), self.rt.world.time
                    else:
                        time.sleep(0)
        finally:
            self.stop.set()
            self.rt.close()


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(
        description="Warehouse restocking digital twin (MuJoCo) with a JSON socket API and web UI"
    )
    ap.add_argument(
        "--config", default=os.environ.get("RESTOCK_CONFIG"), help="TOML file with overrides (see configs/default.toml)"
    )
    ap.add_argument("--host", default=None)
    ap.add_argument("--port", type=int, default=None, help="TCP port of the JSON socket API (default 5555)")
    ap.add_argument("--web-port", type=int, default=None, help="port of the web UI (default 8080)")
    ap.add_argument("--no-web", action="store_true", help="do not start the web UI")
    ap.add_argument("--viewer", action="store_true", help="open the interactive MuJoCo viewer (needs a desktop)")
    ap.add_argument("--camera", default=None, help="camera of the viewer and the web stream at start")
    ap.add_argument("--fast", action="store_true", help="do not pace to real time")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    logging.getLogger("aiohttp.access").setLevel(logging.WARNING)

    cfg = load_config(args.config)
    if args.web_port:
        cfg.web.port = args.web_port
    if args.no_web:
        cfg.web.enabled = False
    if args.camera:
        cfg.web.camera = args.camera
    rt = SimRuntime(cfg)
    rt.add_listener(lambda ev: log.info("event %s", json.dumps(ev)))
    srv = SimServer(rt, args.host or cfg.host, args.port or cfg.port)
    if cfg.web.enabled:
        from restock.web import attach_web

        attach_web(srv)
    srv.start_network()

    try:
        if args.viewer:
            import mujoco.viewer

            with mujoco.viewer.launch_passive(rt.world.model, rt.world.data) as v:
                v.cam.type = 2  # fixed camera
                v.cam.fixedcamid = rt.world.model.camera(args.camera or "overview").id
                srv.serve_forever(realtime=not args.fast, viewer=v)
        else:
            srv.serve_forever(realtime=not args.fast)
    except KeyboardInterrupt:
        pass  # Ctrl+C: normal shutdown


if __name__ == "__main__":
    main()
