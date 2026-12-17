# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Predictive grasp planning: try candidate grasps in a copy of the physics state first.

The simulator can predict the future exactly: the copy uses the same model, the same state and the
same controller as the real run, so a grasp that works in the prediction also works for real
(MuJoCo is deterministic). Before each pick:

  1. candidates = (fruit, finger yaw), ranked by free finger space (`grasp_ease`);
  2. for the best K candidates, the descend -> close -> lift sequence is run in a copy of the
     world state (in parallel threads; MuJoCo releases the GIL);
  3. a candidate passes if, in the prediction, the fruit is lifted, held centred between the pads,
     no other fruit is pushed out of its crate and the gripper does not touch a wall;
  4. the robot executes the first passing candidate. If none passes, the candidate with the best
     predicted outcome is used (the caller then retries).

The prediction only covers the station's own robot and the fruit; other robots keep their current
commands, which is exact because their motion does not touch this crate.
"""

from __future__ import annotations

import copy
import json
import threading
from concurrent.futures import Executor
from dataclasses import dataclass, field, replace
from typing import cast

import mujoco
import numpy as np
from restock.grasping.geometry import (
    footprint_radius,
    free_spots,
    grasp_ease,
    grasp_features,
    rank_grasps,
    wall_clearance,
)
from restock.skills.base import SkillContext
from restock.skills.manipulation import MoveFruit, Pick, Push


@dataclass
class Prediction:
    fruit: str
    yaw: float
    ok: bool
    reason: str = ""
    lift: float = 0.0  # m the fruit rose with the gripper
    offset: float = 1.0  # m fruit centre off the pad centre line
    disturbed: float = 0.0  # m the largest displacement of another fruit
    score: float = -1e9
    sim_ms: float = 0.0
    extra: dict = field(default_factory=dict)


class GraspPredictor:
    """Runs the pick skill's own motion (descend, close, lift) in a copy of the world state."""

    #: s, longest future worth computing. A clean grasp from the hover pose takes 3-4 s, one with a regrasp
    #: in place 8-10 s; failed ones with put-back loops run 20 s and more.
    max_future_s = 12.0

    def __init__(
        self,
        world,
        ctx,
        max_offset: float = 0.008,
        max_disturb: float = 0.03,
        small: bool = False,
        pool: Executor | None = None,
    ):
        self.w, self.ctx, self.pool = world, ctx, pool
        self.max_offset, self.max_disturb = max_offset, max_disturb
        self.small = small
        self._models: dict = {}

    def _small_model(self, typ: str):
        """Only this station's robot, the crate of `typ` and its fruit collide; the rest of the scene
        floats without contacts. About 2.5x faster to simulate; close to (not bit-equal with) the full
        scene, so the real pick checks the plan on the way and replans when the fruit deviates."""
        w = self.w
        if not self.small or not hasattr(w, "model") or not hasattr(w, "items_in_tray"):
            return None
        if typ not in self._models:
            m2 = copy.deepcopy(w.model)
            keep = {0}
            in_crate = set(w.items_in_tray(typ))
            for b in range(m2.nbody):
                n = m2.body(b).name
                if n.startswith(self.ctx.robot.prefix) or n == f"crate_{typ}" or n in in_crate:
                    keep.add(b)
            for g in range(m2.ngeom):
                if m2.geom_bodyid[g] not in keep:
                    m2.geom_contype[g] = 0
                    m2.geom_conaffinity[g] = 0
            for b in range(m2.nbody):
                if b not in keep:
                    m2.body_gravcomp[b] = 1.0
            self._models[typ] = m2
        return self._models[typ]

    # -- one rollout ----------------------------------------------------------------------
    def _rollout(self, fruit: str, yaw: float, q_start: np.ndarray) -> Prediction:
        """Run the real pick skill (`Pick._pick_one`: smooth approach, tracking, close, check,
        regrasp, lift) against a copy of the physics state, with the same control rate."""
        w, ctx = self.w, self.ctx
        pcfg = ctx.rcfg.pick
        typ = w.item_type[fruit]
        sim = _ForkedWorld(w, model=self._small_model(typ))
        fctx = cast(SkillContext, _ForkedContext(ctx, sim))  # duck-types SkillContext
        bid = w.item_body[fruit]
        others = {
            n: sim.data.xpos[b].copy()
            for n, b in w.item_body.items()
            if n != fruit and n not in w.removed and w.item_type[n] == typ
        }
        robot = fctx.robot  # a private copy bound to the forked state
        feats = None
        ease0 = None
        if pcfg.learn_from_futures:
            sh = w.shakers.get(typ) if hasattr(w, "shakers") else getattr(getattr(w, "w", None), "shakers", {}).get(typ)
            if sh is None or not sh.active(sim.data.time):
                ease0 = grasp_ease(sim, fruit, yaw)
        if pcfg.grasp_log:
            feats = grasp_features(sim, fruit, yaw)
        # The fork is an exact copy of the current state (arm, gripper, fruit, crate, time): the run below
        # is the real future of this pick, step for step, if the real pick starts in the same tick.
        pick = Pick(typ, cfg=replace(pcfg, predict_k=0))  # the future itself plans nothing
        res = None
        # record the commands of every control tick: the real pick replays them exactly
        tape: list[np.ndarray] = []
        states: list[np.ndarray] = []
        try:
            gen = pick._pick_one(fctx, fruit, yaw)
            while True:
                next(gen)
                tape.append(sim.data.ctrl.copy())
                sim.step(ctx.control_every)
                states.append(sim.data.xpos[bid].copy())
                if sim.t > self.max_future_s:  # a good grasp is short; long ones are regrasp / put-back loops
                    return Prediction(fruit, yaw, False, "too long", extra={"sim_s": sim.t})
        except StopIteration as e:
            res = e.value
        except Exception as e:  # planning failure etc.
            return Prediction(fruit, yaw, False, f"error: {e}")
        d = sim.data
        held = res.info.get("item", fruit) if res is not None and res.ok else fruit
        hb = w.item_body[held]
        rt = d.site_xmat[robot.site].reshape(3, 3)
        offset = float(abs((rt.T @ (d.xpos[hb] - d.site_xpos[robot.site]))[0]))
        disturbed = max(
            (float(np.linalg.norm(d.xpos[w.item_body[n]][:2] - q[:2])) for n, q in others.items() if n != held),
            default=0.0,
        )
        out_of_crate = sum(1 for n in others if d.xpos[w.item_body[n]][2] < -0.3)
        # the gripper may touch the crate wall (the crate is fixed); only fruit loss / a failed grasp count
        wall_hit = sim.wall_hit and not pcfg.allow_wall_contact
        ok = bool(res is not None and res.ok and out_of_crate == 0 and not wall_hit)
        reason = (
            ""
            if ok
            else (
                res.error if res is not None and not res.ok else ("neighbour fell" if out_of_crate else "wall contact")
            )
        )
        score = (10.0 if ok else 0.0) - offset * 100 - disturbed * 10
        if pcfg.grasp_log:  # dataset for a learned grasp-success model: features before, outcome of the future
            _log_grasp(pcfg.grasp_log, feats, ok, reason, offset, disturbed)
        if pcfg.learn_from_futures and ease0 is not None and ctx.quick_model is not None:
            ctx.quick_model.update(typ, ease0, ok)  # the planner teaches the quick grasp (still crates only)
        return Prediction(
            fruit,
            yaw,
            ok,
            reason or "",
            0.0,
            offset,
            disturbed,
            score,
            extra={
                "held": held,
                "sim_s": sim.t,
                "tape": tape,
                "fruit_track": states,
                "result": res,
                "t0": float(w.data.time),
            },
        )

    # -- choose -----------------------------------------------------------------------------
    def choose(self, cands: list[tuple[str, float]], k: int = 8, batch: int = 4) -> tuple[Prediction, list[Prediction]]:
        """Simulate the candidates in rank order, `batch` at a time in parallel, and stop at the first
        batch that contains a passing candidate. Returns that candidate (or the best by score)."""
        w, ctx = self.w, self.ctx
        q_start = w.data.ctrl[ctx.robot.aids].copy()
        preds: list[Prediction] = []
        for i in range(0, min(k, len(cands)), batch):
            chunk = cands[i : min(i + batch, k)]
            res = list(_map(self.pool, lambda c: self._rollout(c[0], c[1], q_start), chunk))
            preds += res
            for p in res:
                if p.ok:
                    return p, preds
        return max(preds, key=lambda p: p.score), preds


def _touching(m, d, robot, bid) -> bool:
    for i in range(d.ncon):
        c = d.contact[i]
        b1, b2 = m.geom_bodyid[c.geom1], m.geom_bodyid[c.geom2]
        if (b1 == bid and b2 in robot.pad_bodies) or (b2 == bid and b1 in robot.pad_bodies):
            return True
    return False


def _gripper_hits(m, d, robot, prefix: str) -> bool:
    gp = robot.prefix + "g_"
    for i in range(d.ncon):
        c = d.contact[i]
        n1, n2 = m.body(m.geom_bodyid[c.geom1]).name, m.body(m.geom_bodyid[c.geom2]).name
        if (n1.startswith(gp) and n2.startswith(prefix)) or (n2.startswith(gp) and n1.startswith(prefix)):
            return True
    return False


_LOG_LOCK = threading.Lock()


def _map(pool: Executor | None, fn, items):
    """`pool.map`, or in this thread without a pool."""
    return pool.map(fn, items) if pool is not None else map(fn, items)


def _log_grasp(path: str, feats, ok, reason, offset, disturbed) -> None:
    if feats is None:
        return
    row = dict(feats, ok=bool(ok), reason=reason or "", offset=float(offset), disturbed=float(disturbed))
    with _LOG_LOCK, open(path, "a") as fo:
        fo.write(json.dumps(row) + "\n")


class _ForkedWorld:
    """A copy of the physics state with the API the pick skill uses (positions, contacts, crates)."""

    def __init__(self, src, model=None):
        self.w = getattr(src, "w", src)  # the real World (crate frames, shakers, item tables)
        self.model = model if model is not None else src.model
        self.data = mujoco.MjData(self.model)
        mujoco.mj_copyData(self.data, self.model, src.data)
        self.removed = set(src.removed)
        self.reserved = set(src.reserved)
        self.rejected = set(getattr(src, "rejected", ()))
        self.item_body, self.item_type, self.items = src.item_body, src.item_type, src.items
        self.handles = self.w.handles
        self.wall_hit = False
        self.t = 0.0
        self._robots_prefix = None

    def step(self, n: int) -> None:
        m, d = self.model, self.data
        for _ in range(n):
            self.w.drive_crates(d)  # the crate shake is a known motion: the fork reproduces it
            mujoco.mj_step(m, d)
        self.t += n * m.opt.timestep
        if not self.wall_hit and self._robots_prefix:
            self.wall_hit = _gripper_hits_prefix(m, d, self._robots_prefix, "crate_")

    # world API used by the skill
    def item_pos(self, name):
        return self.data.xpos[self.item_body[name]].copy()

    def crate_of(self, typ):
        f = self.w.crate_of(typ)
        return None if f is None else f.at(self.data)

    def items_in_tray(self, typ):
        f = self.crate_of(typ)
        out = []
        for n in self.handles.item_bodies[typ]:
            if n in self.removed:
                continue
            q = f.to_local(self.item_pos(n)) if f is not None else None
            if q is None or (
                abs(q[0]) < f.side_x(f.side) + 0.01 and abs(q[1]) < f.hy + 0.01 and -0.01 < q[2] < f.wall + 0.08
            ):
                out.append(n)
        return out

    def available(self, typ):
        return [n for n in self.items_in_tray(typ) if n not in self.reserved and n not in self.rejected]

    def box_contents(self, box):
        return []

    def emit(self, ev):
        pass

    @property
    def time(self):
        return float(self.data.time)


class _ForkedContext:
    """SkillContext for a forked world: the same robot, planner and control rate."""

    def __init__(self, ctx, sim: _ForkedWorld):
        self.world, self.planner, self.control_dt, self.control_every = (
            sim,
            ctx.planner,
            ctx.control_dt,
            ctx.control_every,
        )
        self.station = ctx.station
        self.planners, self.quick_model = ctx.planners, ctx.quick_model
        self.inspect_crate = None  # no vision checks inside a planner's copy of the scene
        sim._robots_prefix = ctx.robot.prefix + "g_"
        # private robot: same model and ids, but reads / writes the forked state
        self.robot = copy.copy(ctx.robot)
        self.robot.d = sim.data

    @property
    def rcfg(self):
        return self.station.cfg.robot

    def wait(self, seconds: float):
        for _ in range(max(1, int(round(seconds / self.control_dt)))):
            yield


def _gripper_hits_prefix(m, d, gp: str, prefix: str) -> bool:
    for i in range(d.ncon):
        c = d.contact[i]
        n1, n2 = m.body(m.geom_bodyid[c.geom1]).name, m.body(m.geom_bodyid[c.geom2]).name
        if (n1.startswith(gp) and n2.startswith(prefix)) or (n2.startswith(gp) and n1.startswith(prefix)):
            return True
    return False


def push_targets(w, fruit: str) -> list[np.ndarray]:
    """Where to push `fruit` (world xy), best first.

    A fruit at a wall or in a corner is pushed AWAY from the walls toward the crate centre (in a corner
    diagonally), far enough that every gripper angle is clear of the walls; a fruit in a crowd is pushed
    to the nearest free spot (or nudged 3 cm, which spreads its neighbours)."""
    typ = w.item_type[fruit]
    f = w.crate_of(typ)
    p = w.item_pos(fruit)[:2]
    out: list[np.ndarray] = []
    if f is not None:
        q = f.to_local(w.item_pos(fruit))
        rad = footprint_radius(w, fruit)
        # gripper clearance needs about HAND_REACH (0.104 m) + margin from the walls on every side
        keep = min(0.11 + rad * 0.0, f.hx - 0.01), min(0.11, f.hy - 0.01)
        tx = float(np.clip(q[0], -f.hx + keep[0], f.hx - keep[0]))
        ty = float(np.clip(q[1], -f.hy + keep[1], f.hy - keep[1]))
        if abs(tx - q[0]) > 0.005 or abs(ty - q[1]) > 0.005:  # at a wall: push inward
            out.append(f.to_world([tx, ty, q[2]])[:2])
            out.append(f.to_world([0.0, 0.0, q[2]])[:2])  # or all the way to the centre
            out.append(
                f.to_world(
                    [tx if abs(tx - q[0]) > 0.005 else q[0] * 0.5, ty if abs(ty - q[1]) > 0.005 else q[1] * 0.5, q[2]]
                )[:2]
            )
    spots = free_spots(w, typ)
    spots.sort(key=lambda s: float(np.linalg.norm(s - p)))
    out += spots[:3]
    if not out:  # full crate: nudge 3 cm in 4 directions (spreads the neighbours)
        out = [p + 0.03 * np.array([np.cos(a), np.sin(a)]) for a in np.radians([0, 90, 180, 270])]
    return out


def _inside(w, fruit: str, xy) -> np.ndarray:
    """Clip a push target (world xy) so the fruit stays one footprint away from the crate walls."""
    f = w.crate_of(w.item_type[fruit])
    if f is None:
        return np.asarray(xy, float)
    q = f.to_local(np.r_[xy, f.origin()[2]])
    m = footprint_radius(w, fruit) + 0.01
    q[0] = np.clip(q[0], -f.hx + m, f.hx - m)
    q[1] = np.clip(q[1], -f.hy + m, f.hy - m)
    return f.to_world(q)[:2]


def _at_wall(w, fruit: str) -> bool:
    """True if no side grasp of `fruit` clears the crate walls (a fruit against a wall or in a corner)."""
    return max(wall_clearance(w, fruit, y) for y in np.radians(np.arange(-75, 91, 15))) < 0


class PushPredictor:
    """Choose a push (fruit, free spot) by computing its future: the push must leave the fruit in the
    crate, the gripper must not touch the crate, and afterwards a grasp of that fruit must succeed in
    ITS computed future (push + grasp computed back to back in the same fork)."""

    def __init__(self, world, ctx, pool: Executor | None = None):
        self.w, self.ctx, self.pool = world, ctx, pool

    def _rollout(self, fruit: str, target_xy, q_start, mode: str = "side") -> tuple[bool, float, str]:
        w, ctx = self.w, self.ctx
        sim = _ForkedWorld(w)
        fctx = cast(SkillContext, _ForkedContext(ctx, sim))  # duck-types SkillContext
        try:
            gen = (
                MoveFruit(fruit, target_xy).run(fctx) if mode == "grab" else Push(fruit, target_xy, mode=mode).run(fctx)
            )
            while True:
                next(gen)
                sim.step(ctx.control_every)
        except StopIteration as e:
            if e.value is not None and not e.value.ok:
                return False, -1.0, e.value.error or "move failed"
        except Exception as e:
            return False, -1.0, f"error: {e}"
        for _ in range(150):  # let it settle: a rolled fruit may roll back (judge where it ends up)
            sim.step(ctx.control_every)
        typ = w.item_type[fruit]
        if fruit not in sim.items_in_tray(typ) or (sim.wall_hit and not ctx.rcfg.pick.allow_wall_contact):
            return False, -1.0, "left crate" if fruit not in sim.items_in_tray(typ) else "wall"
        ranked = rank_grasps(sim, [fruit], sim.item_pos(fruit)[:2], per_fruit=4)
        if not ranked:
            return False, -1.0, "no grasp"
        ease = max(grasp_ease(sim, fruit, y) for _, y in ranked)
        # the grasp after the push must succeed in its own computed future (sequentially in this thread)
        # like the real pick: first the hover pose above the best candidate (free space), then the grasp
        try:
            gen = Pick(typ, cfg=fctx.rcfg.pick)._go_hover(fctx, *ranked[0])
            while True:
                next(gen)
                sim.step(ctx.control_every)
        except StopIteration:
            pass
        except Exception as e:
            return False, ease, f"hover: {e}"
        sub = GraspPredictor(_WorldView(sim, w), fctx)
        for fr, y in ranked[:4]:
            p = sub._rollout(fr, y, sim.data.ctrl[ctx.robot.aids].copy())
            if p.ok:
                return True, ease + 1.0, ""
        return False, ease, "grasp after push fails"

    def choose(self, fruits: list[str], k: int = 12):
        """Try pushing each of the `fruits` to the nearest free spots (or, in a full crate, a short
        push toward the crate centre that spreads its neighbours); return the push whose future
        (push, then grasp) succeeds, preferring the one with the most free finger space."""
        w, ctx = self.w, self.ctx
        q_start = w.data.ctrl[ctx.robot.aids].copy()
        jobs = []
        for fr in fruits:
            p = w.item_pos(fr)[:2]
            for s in push_targets(w, fr)[:2]:
                d = s - p
                # grab and slide 5-8 cm toward the target (it does not roll back)
                n = float(np.linalg.norm(d))
                if n < 1e-6:
                    continue
                u = d / n
                jobs.append((fr, p + u * float(np.clip(n, 0.05, 0.08)), "grab"))
                # push at least 10 cm (past the roll-back point), but keep it inside the crate
                jobs.append((fr, _inside(w, fr, p + u * max(n, 0.10)), "side"))
        jobs.sort(key=lambda j: j[2] != "grab")  # grab moves first
        jobs = jobs[:k]
        if not jobs:
            return None
        res = list(_map(self.pool, lambda j: self._rollout(j[0], j[1], q_start, j[2]), jobs))
        self.last = list(zip(jobs, res, strict=True))
        best = max(zip(res, jobs, strict=True), key=lambda x: x[0][1])
        (ok, ease, _), (fr, s, mode) = best
        return (fr, s, ease, mode) if ok else None


class _WorldView:
    """A forked world presented as a world to a nested GraspPredictor (it forks the fork)."""

    def __init__(self, sim: _ForkedWorld, w):
        self._sim, self._w = sim, w
        self.model, self.data = w.model, sim.data
        self.item_body, self.item_type, self.items = w.item_body, w.item_type, w.items
        self.removed, self.reserved = sim.removed, sim.reserved
        self.handles = w.handles

    def __getattr__(self, name):
        if hasattr(self._sim, name):
            return getattr(self._sim, name)
        return getattr(self._w, name)

    def drive_crates(self, d):
        self._w.drive_crates(d)


def fork_scene(ctx) -> tuple[_WorldView, SkillContext]:
    """A frozen copy of the scene for a planner job: (world view, skill context of the copy)."""
    snap = _ForkedWorld(ctx.world)
    return _WorldView(snap, ctx.world), cast(SkillContext, _ForkedContext(ctx, snap))
