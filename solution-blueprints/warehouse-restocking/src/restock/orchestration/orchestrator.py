# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

r"""Order handling: request -> stock check -> box route -> station workers -> status events.

Stations
--------
Each arm station stocks some item types (station 1: apple, orange; station 2: kiwi, pear).
An order's box is sent along the belt with a route: the stations that stock items of the order.
The box stops at each of them; the station's worker packs its items, then releases the box.
Workers run at the same time, so two arms can pack two different boxes. Boxes keep their order
on the belt, so orders finish in the order in which their boxes were sent.

Stock rules
-----------
* An order is checked against the shelf stock when it arrives. The items it can get are
  reserved for it, so orders in the queue never count the same items twice.
* If some items are missing, the order is accepted with a `shortage` list and the box ships
  with what is available (`status: "partial"`).
* If nothing is available (or `allow_partial` is false and something is missing), the order
  is rejected and no box is sent.
* If an item cannot be packed during picking (for example it slips), the robot tries another
  item of the same type. If none is left, that unit is added to the shortage.

Request lifecycle (events sent to every client):

    accepted (will_ship, shortage) -> started (box sent, route) -> box_arrived (per station)
        -> item_packed (x N) [item_short] -> box_released (per station) -> dispatched
        -> completed (status complete | partial, contents, shortage)
    rejected                      (nothing to ship; no box)
    failed                        (nothing could be packed; the empty box still drives off)
"""

from __future__ import annotations

import collections
import itertools
import logging
import time
import uuid
from collections.abc import Container, Generator
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from restock.skills import SkillContext, make_skill
from restock.skills.manipulation import Pick, _next_plans
from restock.world import BoxState

log = logging.getLogger("restock.orchestrator")

#: s (wall clock) the last station holds a box for its QA photo check before it ships without the result
BOX_QA_TIMEOUT_S = 30.0


class RequestError(ValueError):
    """The command is malformed (unknown item, bad count, ...)."""


class OrderRejected(RequestError):
    """The order is valid but cannot be shipped at all (no stock)."""

    def __init__(self, message: str, payload: dict[str, Any]):
        super().__init__(message)
        self.payload = payload


@dataclass
class Request:
    id: str
    items: dict[str, int]  # ordered
    will_ship: dict[str, int] = field(default_factory=dict)  # reserved at acceptance
    shortage: dict[str, int] = field(default_factory=dict)  # known at acceptance + found during picking
    status: str = "queued"
    packed: dict[str, int] = field(default_factory=dict)
    given_up: dict[str, int] = field(default_factory=dict)  # reserved units that could not be packed
    in_progress: dict[int, str | None] = field(default_factory=dict)  # station -> type of the unit in work
    error: str | None = None

    def outstanding(self, claimed: Container[int] = ()) -> dict[str, int]:
        """Reserved units that are still waiting on the shelf.

        A unit in progress at a station in `claimed` is not counted: its pick has claimed a fruit in
        `World.reserved` (or holds or placed it), so `World.available` already excludes it. Counting it here too
        would hide one item from new orders. Until the pick claims a fruit (while it waits for a vision check or a
        plan, or between retries) the unit still counts, so no other order can take that stock.
        """
        if self.status in ("completed", "failed", "rejected", "dispatched"):
            return {}
        out = {}
        for t, n in self.will_ship.items():
            busy = sum(1 for s, v in self.in_progress.items() if v == t and s in claimed)
            left = n - self.packed.get(t, 0) - self.given_up.get(t, 0) - busy
            if left > 0:
                out[t] = left
        return out


@dataclass
class Step:
    skill: str
    args: dict[str, Any]


def pick_sequence(items: dict[str, int]) -> list[str]:
    """Interleave item types so the box fills evenly: {o:2, a:1} -> [o, a, o]."""
    seq, left = [], dict(items)
    while any(left.values()):
        for t in list(left):
            if left[t] > 0:
                seq.append(t)
                left[t] -= 1
    return seq


def plan_restock(req: Request, station_items: list[str] | None = None) -> list[Step]:
    """The nominal skill plan of one station for an order (the worker adds retries and shortages)."""
    items = req.will_ship or req.items
    if station_items is not None:
        items = {t: n for t, n in items.items() if t in station_items}
    steps = [Step("wait_for_box", {"request_id": req.id})]
    for i, t in enumerate(pick_sequence(items)):
        steps.append(Step("pick", {"item_type": t}))
        steps.append(Step("place_in_box", {"slot_index": i}))
    steps.append(Step("move_home", {}))
    steps.append(Step("release_box", {}))
    return steps


class StationWorker:
    """Packs the items of one station into the boxes that stop there, one box at a time."""

    unit_attempts = 3  # pick + place attempts per ordered unit (each pick also retries other items)

    def __init__(self, orch: Orchestrator, ctx: SkillContext):
        self.orch, self.ctx = orch, ctx
        self.station = ctx.station
        self.current: Request | None = None
        self.pick: Pick | None = None  # the pick of the unit in work
        self._gen: Generator[None, None, Any] | None = None

    def busy(self) -> bool:
        return self._gen is not None

    def holds_unit(self) -> bool:
        """True once the pick of the unit in work has claimed a fruit (it stays true while the fruit is carried and
        placed, until the unit is done)."""
        return self.pick is not None and bool(self.pick.claims)

    def _run(self, name: str, **kw):
        return (yield from make_skill(name, **kw).run(self.ctx))

    def _prestart(self) -> None:
        """Think ahead: when a box with work for this station is on its way, plan the first pick of the
        first item type now, so the robot can start the moment the box stops (planning.pipeline)."""
        w, pcfg, planners = self.ctx.world, self.ctx.rcfg.pick, self.ctx.planners
        if planners is None or not pcfg.pipeline or pcfg.mode == "geometric":
            return
        plans = _next_plans(self.ctx)
        for b in w.conveyor.on_belt():
            if b.state == BoxState.PARKED or not b.route or b.route[0] != self.station.index or not b.request_id:
                continue
            req = self.orch.requests.get(b.request_id)
            if req is None:
                continue
            mine = {t: n for t, n in req.will_ship.items() if t in self.station.items}
            seq = pick_sequence(mine)
            if not seq or seq[0] in plans or w.crate_of(seq[0]) is None:
                continue
            plans[seq[0]] = planners.start_next(self.ctx, seq[0], set(), pcfg.hover_height, pcfg.predict_k)
            w.emit({"type": "plan_ahead", "station": self.station.name, "item": seq[0], "box_id": b.name})

    def tick(self) -> None:
        if self._gen is None:
            self._prestart()
            stray = self._my_stray()
            if stray is not None:  # tidy up first: a fruit that fell out of its crate goes back
                self._gen = self._run("return_stray", item=stray)
            else:
                box = self.ctx.world.conveyor.box_at(self.station.index)
                if box is None:
                    return
                req = self.orch.requests.get(box.request_id) if box.request_id else None
                self.current = req
                self._gen = self._serve(box, req)
        try:
            next(self._gen)
        except StopIteration:
            self._gen, self.current = None, None

    def _my_stray(self) -> str | None:
        """A stray fruit this station should put back: one of its own types, or (if the other station
        cannot reach it) any type whose crate this robot can reach; nearest to the robot first."""
        w = self.ctx.world
        strays = w.stray_items()
        if not strays:
            return None
        mine = [n for n in strays if w.item_type[n] in self.station.items]
        if not mine:  # the owner station may not reach it: fetch it if it lies on our side
            mine = [
                n for n in strays if abs(w.item_pos(n)[1] - self.station.y) < abs(w.item_pos(n)[1] + self.station.y)
            ]
            mine = [n for n in mine if w.item_type[n] in self.station.items]
        if not mine:
            return None
        base = self.ctx.robot.base_pos
        return min(mine, key=lambda n: float(np.linalg.norm(w.item_pos(n)[:2] - base[:2])))

    def _serve(self, box, req: Request | None):
        w = self.ctx.world
        mine = {t: n for t, n in (req.will_ship if req else {}).items() if t in self.station.items}
        for t in pick_sequence(mine):
            assert req is not None  # without a request there is nothing to pick
            req.in_progress[self.station.index] = t
            packed = False
            reason = "not packed"
            for _attempt in range(self.unit_attempts):
                self.pick = Pick(t)
                res = yield from self.pick.run(self.ctx)
                if not res.ok:
                    reason = res.error or "pick failed"
                    if "out of stock" in reason:
                        break
                    continue
                res = yield from self._run("place_in_box", item=res.info["item"], slot_index=len(box.contents))
                if res.ok:
                    req.packed[t] = req.packed.get(t, 0) + 1
                    w.emit(
                        {
                            "type": "item_packed",
                            "request_id": req.id,
                            "station": self.station.name,
                            "item": t,
                            "packed": dict(req.packed),
                            "remaining": {k: n - req.packed.get(k, 0) for k, n in req.will_ship.items()},
                        }
                    )
                    packed = True
                    break
                reason = res.error or "place failed"
                self.pick = None  # the fruit is dropped: the unit has no fruit until the next pick claims one
                self.ctx.robot.set_gripper(False)
                w.emit(
                    {
                        "type": "skill_retry",
                        "request_id": req.id,
                        "station": self.station.name,
                        "skill": "place_in_box",
                        "item": t,
                        "reason": reason,
                    }
                )
            if not packed:
                req.given_up[t] = req.given_up.get(t, 0) + 1
                req.shortage[t] = req.shortage.get(t, 0) + 1
                w.emit(
                    {
                        "type": "item_short",
                        "request_id": req.id,
                        "station": self.station.name,
                        "item": t,
                        "reason": reason,
                        "shortage": dict(req.shortage),
                    }
                )
            req.in_progress[self.station.index] = None
            self.pick = None
        if mine:
            yield from self._run("move_home")
        if req is not None and any(req.packed.values()) and not any(i != self.station.index for i in box.route):
            yield from self._hold_for_box_qa(box, req)
        yield from self._run("release_box")
        if req is not None:
            w.emit(
                {
                    "type": "box_released",
                    "request_id": req.id,
                    "station": self.station.name,
                    "box_id": box.name,
                    "packed": dict(req.packed),
                }
            )
            self.orch.on_station_done(req, box, self.station.index)

    def _hold_for_box_qa(self, box, req: Request) -> Generator[None, None, None]:
        """Last station: keep the packed box here until the vision model has checked it, so the result is known
        before the box ships. After `BOX_QA_TIMEOUT_S` the box ships anyway; the result follows when it is ready."""
        inspect = self.ctx.inspect_box
        if inspect is None:
            return
        fut = inspect(box, req.id, dict(req.packed))
        t0 = time.perf_counter()
        while not fut.done():
            if time.perf_counter() - t0 > BOX_QA_TIMEOUT_S:
                log.warning("box QA of %s timed out; shipping it without the result", req.id)
                return
            yield


class Orchestrator:
    """Accepts orders, sends one box per order along the belt, and runs one worker per station."""

    def __init__(self, ctx: SkillContext, max_items: int | None = None, contexts: list[SkillContext] | None = None):
        self.ctx = ctx
        w = ctx.world
        self.queue: collections.deque[Request] = collections.deque()  # accepted, box not sent yet
        self.active: list[Request] = []  # box on the belt
        self.requests: dict[str, Request] = {}
        # finished (completed / rejected) orders are kept for status queries, but only the newest
        # MAX_FINISHED of them: a long demo with many orders must not grow memory without limit
        self._finished: collections.deque[str] = collections.deque()
        self._counter = itertools.count(1)
        self.max_items = max_items or w.cfg.scene.box.capacity
        contexts = contexts or [ctx]
        self.workers = [StationWorker(self, c) for c in contexts]
        w.reserved_counts = self.reserved_counts
        w.on_shipped = self._on_shipped

    @property
    def current(self) -> Request | None:
        """The oldest order on the belt (for status displays)."""
        return self.active[0] if self.active else None

    # ---- stock reservations
    def reserved_counts(self) -> dict[str, int]:
        claimed = {wk.station.index for wk in self.workers if wk.holds_unit()}
        out: dict[str, int] = {}
        for r in self.active + list(self.queue):
            for t, n in r.outstanding(claimed).items():
                out[t] = out.get(t, 0) + n
        return out

    # ---- API used by the server
    def submit(self, items: dict[str, Any], request_id: str | None = None, allow_partial: bool = True) -> Request:
        w = self.ctx.world
        if not isinstance(items, dict) or not items:
            raise RequestError("'items' must be a non-empty object like {\"apple\": 2}")
        clean: dict[str, int] = {}
        for k, v in items.items():
            if k not in w.items:
                raise RequestError(f"unknown item {k!r}; known: {sorted(w.items)}")
            if not isinstance(v, int) or isinstance(v, bool) or v < 0:
                raise RequestError(f"count for {k!r} must be a non-negative integer")
            if v:
                clean[k] = v
        if not clean:
            raise RequestError("order is empty")
        if sum(clean.values()) > self.max_items:
            raise RequestError(f"too many items for one box (max {self.max_items})")
        if not isinstance(allow_partial, bool):
            raise RequestError("'allow_partial' must be true or false")
        rid = request_id or f"req-{next(self._counter):04d}-{uuid.uuid4().hex[:6]}"
        if rid in self.requests:
            raise RequestError(f"duplicate request_id {rid!r}")

        will_ship = {t: min(n, w.free_stock(t)) for t, n in clean.items()}
        shortage = {t: n - will_ship[t] for t, n in clean.items() if n > will_ship[t]}
        will_ship = {t: n for t, n in will_ship.items() if n}
        req = Request(rid, clean, will_ship=will_ship, shortage=shortage)
        req.in_progress = {i: None for i in range(len(w.stations))}
        self.requests[rid] = req
        if not will_ship or (shortage and not allow_partial):
            req.status = "rejected"
            self._finished.append(rid)
            self._prune_finished()
            reason = "out_of_stock" if not will_ship else "insufficient_stock"
            payload = {"request_id": rid, "reason": reason, "items": clean, "shortage": shortage, "stock": w.stock()}
            w.emit({"type": "rejected", **payload})
            raise OrderRejected(f"{reason}: missing {shortage}", payload)
        self.queue.append(req)
        ev = {
            "type": "accepted",
            "request_id": rid,
            "items": clean,
            "will_ship": will_ship,
            "queue_position": len(self.queue),
        }
        if shortage:
            ev["shortage"] = shortage
        w.emit(ev)
        return req

    #: finished orders kept in `requests` (oldest dropped first); queued and active orders are never dropped
    MAX_FINISHED = 500

    def _prune_finished(self) -> None:
        while len(self._finished) > self.MAX_FINISHED:
            rid = self._finished.popleft()
            req = self.requests.get(rid)
            if req is not None and req.status in ("completed", "rejected", "failed"):
                del self.requests[rid]

    def busy(self) -> bool:
        return bool(self.queue) or bool(self.active)

    # ---- called once per control tick
    def tick(self) -> None:
        w = self.ctx.world
        if self.queue:
            req = self.queue[0]
            route = sorted({w.station_of[t] for t in req.will_ship})
            if w.conveyor.send_box(req.id, route) is not None:
                self.queue.popleft()
                req.status = "running"
                self.active.append(req)
                w.emit({"type": "started", "request_id": req.id, "stations": [w.stations[i].name for i in route]})
        for wk in self.workers:
            wk.tick()

    def on_station_done(self, req: Request, box, station: int) -> None:
        w = self.ctx.world
        # more stations to visit (the conveyor may already have dropped this station from the route)
        if any(i != station for i in box.route):
            return
        req.status = "dispatched"
        if not sum(req.packed.values()):
            # nothing could be packed: the empty box drives off, no delivery
            box.request_id = None
            self.active.remove(req)
            req.error = "no item could be packed"
            req.status = "failed"
            self._finished.append(req.id)
            self._prune_finished()
            w.emit(
                {
                    "type": "failed",
                    "request_id": req.id,
                    "error": req.error,
                    "shortage": dict(req.items),
                    "stock": w.stock(),
                }
            )
            return
        w.emit({"type": "dispatched", "request_id": req.id, "box_id": box.name, "packed": dict(req.packed)})
        # "completed" is sent from _on_shipped when the box leaves the screen

    def _on_shipped(self, request_id: str, box_id: str, contents: dict[str, int]) -> None:
        w = self.ctx.world
        req = self.requests.get(request_id)
        ordered = req.items if req else contents
        shortage = {t: n - contents.get(t, 0) for t, n in ordered.items() if contents.get(t, 0) < n}
        status = "partial" if shortage else "complete"
        if req:
            req.status = "completed"
            req.shortage = shortage  # from what shipped: a fruit can fall out after it was packed
            if req in self.active:
                self.active.remove(req)
            self._finished.append(request_id)
            self._prune_finished()
        ev = {
            "type": "completed",
            "request_id": request_id,
            "status": status,
            "box_id": box_id,
            "ordered": ordered,
            "contents": contents,
        }
        if shortage:
            ev["shortage"] = shortage
        ev["stock"] = w.stock()
        w.emit(ev)
