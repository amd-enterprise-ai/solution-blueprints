# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Headless runtime: world + orchestrator + control loop (no networking)."""

from __future__ import annotations

import collections
import time

from restock.config import SimConfig
from restock.grasping.quick_model import QuickGraspModel
from restock.motion import CartesianPlanner
from restock.orchestration import Orchestrator
from restock.planning import Planners
from restock.skills import SkillContext
from restock.world import World


class SimRuntime:
    def __init__(self, cfg: SimConfig | None = None, on_event=None):
        self.cfg = cfg or SimConfig()
        self.events: collections.deque[dict] = collections.deque(maxlen=1000)
        self._listeners = [on_event] if on_event else []
        self.world = World(self.cfg, emit=self._emit)
        dt = self.cfg.timestep * self.cfg.control_every
        # one set of planner threads and one learned quick-grasp model per runtime, shared by its stations
        self.planners = Planners(self.cfg.planning_threads)
        self.quick_model = QuickGraspModel()
        self.contexts = [
            SkillContext(
                self.world,
                CartesianPlanner(dt=dt),
                dt,
                self.cfg.control_every,
                station=s,
                planners=self.planners,
                quick_model=self.quick_model,
            )
            for s in self.world.stations
        ]
        self.ctx = self.contexts[0]
        self.orch = Orchestrator(self.ctx, contexts=self.contexts)
        self.frame_hooks: list = []  # called after every control tick (web stream)
        self.command_hooks: list = []  # called with every command the server receives
        self.reply_hooks: list = []  # called with every direct reply the server sends
        self.close_hooks: list = [self.planners.shutdown]  # called when the simulation loop ends

    def _emit(self, ev: dict) -> None:
        self.events.append(ev)
        for fn in self._listeners:
            fn(ev)

    def close(self) -> None:
        """Free the planner threads and render resources (also called when the server loop ends)."""
        for fn in self.close_hooks:
            fn()
        self.close_hooks.clear()

    def add_listener(self, fn) -> None:
        self._listeners.append(fn)

    def tick(self) -> None:
        self.orch.tick()
        self.world.step_physics(self.cfg.control_every)
        for h in self.frame_hooks:
            h(self)

    def run_until(self, cond, timeout: float, realtime: bool = False) -> bool:
        """Advance simulated time until cond() is true or `timeout` sim-seconds pass."""
        t_end = self.world.time + timeout
        dt = self.ctx.control_dt
        wall0, sim0 = time.perf_counter(), self.world.time
        while self.world.time < t_end:
            if cond():
                return True
            self.tick()
            if realtime:
                lag = (self.world.time - sim0) / max(self.cfg.realtime_factor, 1e-6) - (time.perf_counter() - wall0)
                if lag > 0:
                    time.sleep(min(lag, dt))
        return cond()
