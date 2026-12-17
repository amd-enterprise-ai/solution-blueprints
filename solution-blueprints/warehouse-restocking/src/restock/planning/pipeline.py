# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Pipelined pick planning: plan the NEXT pick while the robot still carries the current fruit to the box.

Timeline of one station (before: plan -> pick -> carry -> plan -> pick ...; now the planning is hidden):

    robot:    [ pick N ][ carry N to the box, release, go back ][ pick N+1 (replay) ][ carry N+1 ] ...
    planner:            [ plan N+1 in a copy of the scene      ]                    [ plan N+2  ] ...

As soon as fruit N is lifted, a copy of the physics state is made (fruit N taken out of it). In a
background thread the copy is stepped until the crate is still, the arm is put at the hover pose
above the best candidate, and the futures of the next grasps are computed there (`GraspPredictor`).
When the real arm arrives at that hover pose, the crate is compared with the planned start state: if
every fruit of the type lies within `tol` of its planned position, the recorded grasp is replayed at
once (with the usual quick check during the replay); otherwise the pick is planned again from here.
"""

from __future__ import annotations

import time
from concurrent.futures import Executor, Future
from dataclasses import dataclass, field

import mujoco
import numpy as np
from restock.grasping.geometry import hover_q, open_for, rank_grasps
from restock.planning.grasp_predictor import GraspPredictor, Prediction, _ForkedContext, _ForkedWorld

_PARK = np.array([30.0, 30.0, -0.75])  # far away, on the floor plane: fruit taken out of the copy


@dataclass
class PlannedPick:
    typ: str
    fruit: str  # the hover pose is above this fruit
    yaw: float
    q: np.ndarray  # joint posture of the hover pose (the planned start state)
    positions: dict[str, np.ndarray]  # every fruit of the type in the crate at the planned start
    best: Prediction | None  # a grasp whose future succeeds (None: no good grasp found)
    preds: list = field(default_factory=list)
    plan_s: float = 0.0  # computing time (s) in the background

    def deviation(self, w, near: float = 0.12) -> float:
        """Largest distance (m) between a fruit near the planned grasp and its planned position. Only the
        target fruit and fruit within `near` of it matter for the grasp (inf if one of them is gone)."""
        if self.best is None or self.best.fruit not in self.positions:
            return float("inf")
        c = self.positions[self.best.fruit]
        now = set(w.items_in_tray(self.typ))
        dev = 0.0
        for n, p in self.positions.items():
            if np.linalg.norm(p[:2] - c[:2]) > near:
                continue
            if n not in now:
                return float("inf")
            dev = max(dev, float(np.linalg.norm(w.item_pos(n) - p)))
        return dev


def _small_model(cache: dict, ctx, typ: str):
    """The scene with contacts only for this station's robot, the crate of `typ` and its fruit (the rest
    floats without contacts): about 2.6x faster to simulate. Close to (not bit-equal with) the full
    scene; the deviation check before the replay and the quick check during it cover the difference."""
    key = (ctx.robot.prefix, typ)
    if key not in cache:
        cache[key] = GraspPredictor(ctx.world, ctx, small=True)._small_model(typ)
    return cache[key]


def plan_next(
    planners, ctx, typ: str, taken: set[str], hover_height: float, k: int, pool: Executor, rollouts: Executor
) -> Future:
    """Copy the scene now (the simulation thread) and plan the next pick of `typ` on `pool`."""
    w = ctx.world
    fork = _ForkedWorld(w, model=_small_model(planners.small_models, ctx, typ))
    d = fork.data
    for i, n in enumerate(sorted(taken)):  # the fruit in the gripper (and others taken) leave the copy
        adr = w.item_qadr[n]
        dadr = w.model.jnt_dofadr[w.model.body_jntadr[w.item_body[n]]]
        d.qpos[adr : adr + 3] = _PARK + [0.2 * i, 0, 0]
        d.qpos[adr + 3 : adr + 7] = [1, 0, 0, 0]
        d.qvel[dadr : dadr + 6] = 0
    fork.removed |= set(taken)
    fork.reserved = set()
    fctx = _ForkedContext(ctx, fork)
    return pool.submit(_plan, fork, fctx, typ, hover_height, k, rollouts)


def _still(fork: _ForkedWorld, typ: str, v: float = 2e-3) -> bool:
    m, d = fork.model, fork.data
    for n in fork.items_in_tray(typ):
        a = m.jnt_dofadr[m.body_jntadr[fork.item_body[n]]]
        if np.linalg.norm(d.qvel[a : a + 3]) > v:
            return False
    return True


def _plan(fork: _ForkedWorld, fctx, typ: str, hover_height: float, k: int, rollouts: Executor) -> PlannedPick | None:
    t0 = time.time()
    r = fctx.robot
    m, d = fork.model, fork.data
    every = fctx.control_every
    # 1. the crate settles after the lift (at most 1.5 s)
    for _ in range(int(1.5 / (every * m.opt.timestep))):
        fork.step(every)
        if _still(fork, typ):
            break
    # 2. the next candidates, and the hover posture above the best one
    ranked = rank_grasps(fork, fork.available(typ), r.ee_pose().pos[:2])
    if not ranked:
        return PlannedPick(typ, "", 0.0, np.zeros(6), {}, None, [], time.time() - t0)
    fruit, yaw = ranked[0]
    q = hover_q(fctx, fruit, yaw, hover_height)
    if q is None:
        return None
    # 3. the arm at the hover pose, at rest, gripper open to this grasp's width (as the real arm will be)
    d.qpos[r.qadr], d.qvel[r.dadr], d.ctrl[r.aids] = q, 0.0, q
    open_for(fctx, fruit, yaw)
    mujoco.mj_forward(m, d)
    for _ in range(int(0.8 / (every * m.opt.timestep))):
        fork.step(every)
    positions = {n: fork.item_pos(n) for n in fork.items_in_tray(typ)}
    # 4. the futures of the best grasps from there
    gp = GraspPredictor(fork, fctx, pool=rollouts)
    gp._models[typ] = m  # the fork already is the small scene
    best, preds = gp.choose(ranked, k=k)
    return PlannedPick(typ, fruit, yaw, q, positions, best if best.ok else None, preds, time.time() - t0)
