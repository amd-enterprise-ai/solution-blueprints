# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""The planners of one runtime, with the threads they run on.

The skills do not import the planners (the planners run the skills in copies of the scene). The runtime
creates one `Planners` and hands it to every station's `SkillContext`; it owns the thread pools and the
reduced-scene cache, sizes the pools to the CPUs the process may use (a container's CPU limit, not the
host's cores), and is shut down with the runtime.
"""

from __future__ import annotations

import os
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

from restock.planning.grasp_predictor import GraspPredictor, Prediction, PushPredictor, fork_scene
from restock.planning.pipeline import PlannedPick, plan_next


def available_cpus() -> int:
    """CPUs this process may use: the cgroup CPU limit (containers), else its CPU affinity, else all cores."""
    try:
        quota, period = Path("/sys/fs/cgroup/cpu.max").read_text().split()
        if quota != "max":
            return max(1, int(int(quota) / int(period)))
    except (OSError, ValueError):
        pass  # no cgroup v2 CPU limit (not in a container, or cgroup v1): use the affinity below
    if hasattr(os, "sched_getaffinity"):
        return max(1, len(os.sched_getaffinity(0)))
    return os.cpu_count() or 1


class Planners:
    """Grasp and push futures, the background plan of the next pick, and the threads they run on."""

    def __init__(self, workers: int = 0):
        # the simulation thread needs a core of its own; futures release the GIL while MuJoCo steps
        n = workers if workers > 0 else max(2, available_cpus() - 1)
        self.workers = n
        # separate pools: jobs on the planning pools wait for futures on the rollout pool (no shared pool,
        # so they can never block each other)
        self._rollouts = ThreadPoolExecutor(max_workers=n, thread_name_prefix="grasp-future")
        self._planning = ThreadPoolExecutor(max_workers=2, thread_name_prefix="fallback-plan")
        self._next_pick = ThreadPoolExecutor(max_workers=min(4, n), thread_name_prefix="next-pick")
        self.small_models: dict = {}  # (robot prefix, item type) -> reduced scene model (planning.pipeline)

    # ---- used by the skills
    def snapshot(self, ctx):
        """A frozen copy of the scene for a planner job: (world view, skill context of the copy)."""
        return fork_scene(ctx)

    def submit(self, job, *args) -> Future:
        """Run a planner job in the background (see `skills.manipulation._in_background`)."""
        return self._planning.submit(job, *args)

    def choose_grasp(self, world, ctx, ranked: list[tuple[str, float]], k: int) -> tuple[Prediction, list[Prediction]]:
        return GraspPredictor(world, ctx, pool=self._rollouts).choose(ranked, k=k)

    def choose_push(self, world, ctx, fruits: list[str], k: int):
        return PushPredictor(world, ctx, pool=self._rollouts).choose(fruits, k=k)

    def start_next(self, ctx, typ: str, taken: set[str], hover_height: float, k: int) -> Future[PlannedPick | None]:
        """Copy the scene now (the simulation thread) and plan the next pick of `typ` in the background."""
        return plan_next(self, ctx, typ, taken, hover_height, k, self._next_pick, self._rollouts)

    def shutdown(self) -> None:
        for pool in (self._next_pick, self._planning, self._rollouts):
            pool.shutdown(wait=False, cancel_futures=True)
