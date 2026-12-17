# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Pick-and-place skills for a fixed arm with a parallel gripper."""

from __future__ import annotations

import logging
from collections.abc import Generator
from typing import Any

import numpy as np
from restock.config import PickConfig
from restock.grasping.geometry import (
    GEO_MAX_WORST_VERT,
    GEO_MIN_EASE,
    MAX_GRASP_OFFSET,
    MAX_GRIP_HALF_WIDTH,
    TRANSIT_Z,
    WALL_TOUCH,
    finger_geometry,
    footprint_radius,
    free_spots,
    grasp_ease,
    grasp_frame,
    hover_q,
    is_covered,
    nearest_symmetric,
    open_for,
    pad_clearances,
    rank_grasps,
    wall_clearance,
    width_across,
)
from restock.grasping.grasp_model import candidate_cloud, candidate_features, model_for
from restock.motion import JointTrajectory, PlanningError, plan_smooth, tool_down
from restock.skills.base import Skill, SkillContext, SkillGen, SkillResult, make_skill, register_skill
from restock.world import Box, BoxState

log = logging.getLogger("restock.skills")


def follow(ctx: SkillContext, traj: JointTrajectory, settle: float = 0.15) -> SkillGen:
    """Stream a joint trajectory to the arm actuators, one sample per control tick, with velocity
    feedforward (the arm is ON the path, not 0.2 s behind it)."""
    robot = ctx.robot
    dt = ctx.control_dt
    t = 0.0
    while t < traj.duration:
        t += dt
        q = traj.sample(t)
        qd = (traj.sample(t + dt) - traj.sample(t - dt)) / (2 * dt)
        robot.set_arm_target(q, qd)
        yield
    robot.set_arm_target(traj.q[-1])
    yield from ctx.wait(settle)
    return SkillResult(True)


def unwind_wrist(q0: np.ndarray) -> np.ndarray:
    """The last wrist joint turns endlessly (+/- 2 pi); the gripper is symmetric under a half turn.
    Bring wrist 3 back to (-pi/2, pi/2] so repeated grasps do not wind it up to a joint limit."""
    q = np.array(q0, float)
    q[5] = (q[5] + np.pi / 2) % np.pi - np.pi / 2
    return q


def move_tool(ctx: SkillContext, waypoints, speed: float | None = None, settle: float = 0.1) -> SkillGen:
    w, robot = ctx.world, ctx.robot
    speed = speed or ctx.rcfg.speed
    try:
        # plan from the last command, not the measured pose, so plans chain smoothly
        q0 = w.data.ctrl[robot.aids].copy() if hasattr(robot, "aids") else robot.arm_qpos
        traj = ctx.planner.plan_cartesian(robot, q0, waypoints, speed)
    except PlanningError as e:
        return SkillResult(False, error=f"planning: {e}")
    return (yield from follow(ctx, traj, settle))


def set_gripper(ctx: SkillContext, closed: bool, timeout: float = 0.8) -> SkillGen:
    r = ctx.robot
    r.set_gripper(closed)
    t, last = 0.0, -1.0
    while t < timeout:
        yield
        t += ctx.control_dt
        o = r.gripper_opening()
        if t > 0.2 and abs(o - last) < 1e-4:  # stopped (open, closed, or on an object)
            break
        last = o
    return SkillResult(True, {"opening": r.gripper_opening()})


def move_joints(ctx: SkillContext, q_goal: np.ndarray, speed: float = 1.2, settle: float = 0.1) -> SkillGen:
    """Joint-space move with a min-jerk profile (used to go home and to unwind the wrist)."""
    from restock.motion.planner import min_jerk

    robot = ctx.robot
    q0 = ctx.world.data.ctrl[robot.aids].copy() if hasattr(robot, "aids") else robot.arm_qpos
    q_goal = np.asarray(q_goal, float)
    T = max(0.4, float(np.max(np.abs(q_goal - q0))) / speed * 1.9)
    n = max(2, int(np.ceil(T / ctx.control_dt)))
    s = min_jerk(np.linspace(0, 1, n + 1))[:, None]
    return (yield from follow(ctx, JointTrajectory(ctx.control_dt, q0 + (q_goal - q0) * s), settle))


@register_skill("move_home")
class MoveHome(Skill):
    """Go up, then to the home posture in joint space: this also unwinds the endless wrist joint,
    so it never drifts to its limit after many turns."""

    def run(self, ctx: SkillContext) -> SkillGen:
        cur = ctx.robot.ee_pose()
        if cur.pos[2] < TRANSIT_Z - 0.01:
            # If the straight lift is not reachable (seen: tool close to the robot base after a carry), the
            # arm does not stay where it is: the joint move below brings it home anyway. (Before, the skill
            # returned early; the next grasp then started from that pose: "no contact after closing".)
            yield from move_tool(ctx, [(np.array([cur.pos[0], cur.pos[1], TRANSIT_Z]), cur.mat)], settle=0.0)
        return (yield from move_joints(ctx, ctx.station.home_q))


@register_skill("pick")
class Pick(Skill):
    """Pick one item of a type from the stock trays. Retries with another item on failure.

    Tuned by the station's `PickConfig` (`ctx.rcfg.pick`), or by `cfg` when the planners run it in a copy
    of the scene. `off_shelf`: the fruit does not have to be in its crate (fetching a stray fruit)."""

    def __init__(self, item_type: str, cfg: PickConfig | None = None, off_shelf: bool = False):
        self.item_type = item_type
        self.off_shelf = off_shelf
        self._cfg = cfg
        self.used_quick = False  # the last pick was a direct (unplanned) grasp
        self.last_wait_s = 0.0  # s the robot waited at the hover pose for the background plan (statistics)
        self.last_predictions: list = []
        #: fruit this pick claimed in `World.reserved`; a failed attempt releases only these, never the claims the
        #: other station made while this pick was yielding
        self.claims: set[str] = set()

    def _claim(self, w, name: str) -> None:
        if name not in w.reserved:
            w.reserved.add(name)
            self.claims.add(name)

    def _reclaim(self, w, old: str, new: str) -> None:
        """The gripper closed on `new` instead of `old` (a neighbour of the same type)."""
        w.reserved.discard(old)
        self.claims.discard(old)
        self._claim(w, new)

    def _release(self, w) -> None:
        w.reserved -= self.claims
        self.claims.clear()

    @property
    def cfg(self) -> PickConfig:
        if self._cfg is None:
            raise RuntimeError("Pick has no config: run() it, or pass cfg=")
        return self._cfg

    def run(self, ctx: SkillContext) -> SkillGen:
        """Pick one fruit (crates):

        1. assume the scene is static; plan the pick in a copy of the full scene (its future) and keep
           the best grasp that succeeds there;
        2. replay it, with a quick check every tick: if the target fruit moves more than a small
           threshold before the gripper closes, go back home, let things settle, plan again;
        3. short assessment: if no grasp of the best few succeeds, do not search on; move a fruit
           instead and plan again. Moves, best first: grab it high and slide it 5-8 cm toward free
           space ("grab"; it does not roll back), or push it at least 10 cm ("side"; shorter pushes
           roll back because of the fruit's off-centre centre of mass). Each move is chosen by its
           own future: the fruit stays in the crate and the grasp after it succeeds.
        Flat trays (and `predict_k = 0`) use the closed-loop pick without a plan.
        """
        if self._cfg is None:
            self._cfg = ctx.rcfg.pick
        w = ctx.world
        rcfg = ctx.rcfg
        planners = ctx.planners
        yield from _check_crate(ctx, self.item_type)
        if self.cfg.predict_k > 0 and w.crate_of(self.item_type) is not None and planners is not None:
            last_err = "no grasp"
            if self.cfg.mode in ("hybrid", "geometric"):
                # Fast path: an easy fruit (plenty of room for both pads, clear of the walls) is grasped
                # directly with the closed-loop pick, without computing any future. After a failure the
                # failed grasp is remembered (bounded memory) and the NEXT direct grasp is tried, from
                # where the arm is; only if no direct grasp passes the rule (or `quick_attempts` fail),
                # the planned pick below takes over.
                for _q in range(self.cfg.quick_attempts):
                    quick = self._quick_candidate(ctx)
                    if quick is None:
                        break
                    name, yaw, ease = quick
                    self._claim(w, name)
                    p_before = w.item_pos(name).copy()
                    res = yield from self._pick_one(ctx, name, yaw)
                    if self.cfg.learn_quick and ctx.quick_model is not None:
                        ctx.quick_model.update(self.item_type, ease, res.ok)
                    w.emit({"type": "pick_quick", "station": ctx.station.name, "item": self.item_type, "ok": res.ok,
                            "ease_mm": round(ease * 1000, 1), "error": res.error})  # fmt: skip
                    if res.ok:
                        self.used_quick = True
                        _next_plans(ctx).pop(self.item_type, None)  # a plan made ahead is stale now
                        return res
                    self._release(w)
                    yield from ctx.wait(self.cfg.settle_s)  # let the crate settle
                    # remember it where it lies NOW (it may have dropped back); forgotten once it moves
                    _failed(ctx).append(
                        (name, float(yaw), w.item_pos(name).copy() if name not in w.removed else p_before)
                    )
                # learned model (only for fruit types that have one): it may allow grasps the rule rejects
                shaking = (sh := getattr(w, "shakers", {}).get(self.item_type)) is not None and sh.active(w.data.time)
                if self.cfg.use_model and not shaking and model_for(self.item_type) is not None:
                    for _m in range(self.cfg.model_attempts):
                        cand = yield from _in_background(
                            ctx, "model", lambda view, fctx, typ=self.item_type: _model_candidate(view, fctx, typ)
                        )
                        if cand is None:
                            break
                        name, yaw, prob = cand
                        if _recently_failed(ctx, name, yaw):
                            break
                        self._claim(w, name)
                        p_before = w.item_pos(name).copy()
                        res = yield from self._pick_one(ctx, name, yaw)
                        w.emit({"type": "pick_model", "station": ctx.station.name, "item": self.item_type, "ok": res.ok,
                                "p": round(float(prob), 4), "error": res.error})  # fmt: skip
                        if res.ok:
                            _next_plans(ctx).pop(self.item_type, None)
                            return res
                        self._release(w)
                        yield from ctx.wait(self.cfg.settle_s)
                        _failed(ctx).append(
                            (name, float(yaw), w.item_pos(name).copy() if name not in w.removed else p_before)
                        )
            pre = yield from self._take_planned(ctx)
            for _round in range(self.cfg.max_rounds):
                cands = w.available(self.item_type)
                if not cands:
                    return SkillResult(False, error=_none_left(w, self.item_type))
                ranked = rank_grasps(w, cands, ctx.robot.ee_pose().pos[:2])
                plan = None
                if pre is not None and pre.best is not None and pre.fruit in cands:
                    # planned while the previous fruit was carried away: go to ITS hover pose and check
                    yield from self._go_hover(ctx, pre.fruit, pre.yaw, q_target=pre.q)
                    dev = pre.deviation(w)
                    used = dev < self.cfg.pipeline_tol
                    w.emit({"type": "pick_pipelined", "station": ctx.station.name, "item": self.item_type, "used": used,
                            "deviation_mm": round(dev * 1000, 2) if np.isfinite(dev) else None,
                            "plan_s": round(pre.plan_s, 2), "waited_s": round(self.last_wait_s, 2)})  # fmt: skip
                    if used:
                        plan = pre.best
                    pre = None
                if plan is None and ranked:
                    # move to the hover pose above the best candidate first (free space, no physics needed),
                    # then compute the futures of the short descend -> close -> lift from there. The futures
                    # run in the background on a frozen copy of the scene: the main loop (viewer, belt, server,
                    # the other station) keeps running while the robot holds still above the fruit.
                    yield from self._go_hover(ctx, *ranked[0])
                    best, preds = yield from _in_background(
                        ctx,
                        "grasp",
                        lambda view, fctx, ranked=ranked: planners.choose_grasp(view, fctx, ranked, self.cfg.predict_k),
                    )
                    self.last_predictions = preds
                    plan = best if best.ok else None
                if plan is not None:
                    self._claim(w, plan.fruit)
                    res = yield from self._replay(ctx, plan)
                    if res.ok:
                        if (
                            self.cfg.pipeline and self.cfg.mode != "geometric"
                        ):  # plan the next pick while this fruit is carried away
                            fut = planners.start_next(
                                ctx, self.item_type, {res.info["item"]}, self.cfg.hover_height, self.cfg.predict_k
                            )
                            _next_plans(ctx)[self.item_type] = fut
                        return res
                    self._release(w)
                    last_err = res.error or "replay failed"
                    w.emit({"type": "replan", "station": ctx.station.name, "item": plan.fruit, "reason": last_err})
                    yield from ctx.wait(self.cfg.settle_s)  # assume the fruit settles, then plan again
                    continue
                # no good grasp: move fruit first
                fruits = list(dict.fromkeys(fr for fr, _ in ranked))[:4] if ranked else cands[:4]
                push = yield from _in_background(
                    ctx, "push", lambda view, fctx, fruits=fruits: planners.choose_push(view, fctx, fruits, 8)
                )
                if push is None:
                    yield from ctx.wait(self.cfg.settle_s)
                    continue
                fr, spot, _ease, mode = push
                w.emit(
                    {
                        "type": "push",
                        "station": ctx.station.name,
                        "item": fr,
                        "mode": mode,
                        "to": [round(float(v), 3) for v in spot],
                    }
                )
                if mode == "grab":
                    yield from MoveFruit(fr, spot).run(ctx)
                else:
                    yield from Push(fr, spot, mode=mode).run(ctx)
                yield from ctx.wait(self.cfg.settle_s)
            return SkillResult(False, error=last_err)
        tried: set[str] = set()
        last_err = "no stock"
        for _attempt in range(rcfg.max_retries + 1):
            cands = [n for n in w.available(self.item_type) if n not in tried]
            if not cands:
                return SkillResult(False, error=_none_left(w, self.item_type) if not tried else last_err)
            ranked = rank_grasps(w, cands, ctx.robot.ee_pose().pos[:2])
            name, yaw = ranked[0] if ranked else (cands[0], 0.0)
            tried.add(name)
            self._claim(w, name)
            res = yield from self._pick_one(ctx, name, yaw)
            if res.ok:
                return res
            self._release(w)  # the chosen fruit, or a neighbour it closed on
            last_err = res.error or "pick failed"
            w.emit(
                {"type": "skill_retry", "station": ctx.station.name, "skill": "pick", "item": name, "reason": last_err}
            )
        return SkillResult(False, error=last_err)

    def _geometric_candidate(self, ctx: SkillContext):
        """(fruit, yaw, ease) of the best grasp by exact geometry (no simulation step), or None.

        A grasp passes if at least one pad meets the fruit on its SIDE (vertical part of the surface normal
        at the contact <= `geo_max_vert`): then the fruit is held when lifted. If both pads stop on the
        neighbours and meet only the top dome, the fruit slips out (measured on 144 computed grasps: the
        rule passed 113 with 0 failures; the per-fruit mm limits passed 100, the fixed 3 mm rule 56)."""
        w = ctx.world
        best = None
        for name in w.available(self.item_type):
            if is_covered(w, name):
                continue
            for y in np.radians(np.arange(-75, 91, 15)):
                if width_across(w, name, y) > MAX_GRIP_HALF_WIDTH:
                    continue
                if _recently_failed(ctx, name, float(y)):  # this exact grasp just slipped: not again
                    continue
                ease = grasp_ease(w, name, y)
                if ease < GEO_MIN_EASE.get(self.item_type, -1.0) or wall_clearance(w, name, y) < -WALL_TOUCH:
                    continue
                g = finger_geometry(w, name, y)
                if g["best_contact_vert"] > self.cfg.geo_max_vert:
                    continue
                if g["worst_contact_vert"] > GEO_MAX_WORST_VERT.get(self.item_type, 1.0):
                    continue
                key = (g["best_contact_vert"] > 0.15, g["worst_contact_vert"], -ease)
                if best is None or key < best[0]:
                    best = (key, name, float(y), ease)
        return None if best is None else best[1:]

    def _quick_candidate(self, ctx: SkillContext):
        """(fruit, yaw, ease) of the easiest grasp if it is easy enough for the fast path, else None.

        Never while the crate shakes: measured, the 3 mm rule had 0 failures in 154 grasps in a still
        crate but 7 in 72 (10 %) in a shaking one (slips, a neighbour knocked out, off-centre)."""
        w = ctx.world
        f = w.crate_of(self.item_type)
        shaker = getattr(w, "shakers", {}).get(self.item_type)
        if f is not None and shaker is not None and shaker.active(w.data.time):
            return None
        if self.cfg.mode == "geometric":
            return self._geometric_candidate(ctx)
        limit = self.cfg.quick_ease
        if self.cfg.learn_quick and ctx.quick_model is not None:
            limit = ctx.quick_model.limit_m(self.item_type)  # per fruit type, learned from the planner's futures
        ranked = rank_grasps(w, w.available(self.item_type), ctx.robot.ee_pose().pos[:2], per_fruit=1)
        for name, yaw in ranked[:3]:
            if _recently_failed(ctx, name, yaw):
                continue
            ease = grasp_ease(w, name, yaw)
            if ease >= limit:
                return name, yaw, ease
        return None

    def _take_planned(self, ctx: SkillContext) -> Generator[None, None, Any]:
        """The plan made in the background for this type. If it is not ready yet, wait for it one control tick at a
        time: the simulation, the other station and the servers keep running meanwhile."""
        import time as _time

        fut = _next_plans(ctx).pop(self.item_type, None)
        self.last_wait_s = 0.0
        if fut is None or not self.cfg.pipeline:
            return None
        t0 = _time.time()
        while not fut.done():
            yield
        try:
            pre = fut.result()
        except Exception:
            log.exception("background plan of the next %s pick failed; planning it now", self.item_type)
            return None
        self.last_wait_s = _time.time() - t0
        return pre

    def _go_hover(self, ctx: SkillContext, name: str, yaw: float, q_target=None) -> SkillGen:
        """Move (in free space) to the hover pose: tool pointing down, `hover_height` above the crate
        floor over the fruit, then wait until the arm is still. Futures start from this state, so they
        only simulate the short part that touches fruit (descend, close, lift).

        The arm always ends in the same joint posture for a given hover pose (`hover_q`, solved from the
        home posture), so a pick planned ahead of time (in the background, see `NextPick`) starts from
        exactly the state it was planned from."""
        w, r = ctx.world, ctx.robot
        p = w.item_pos(name)
        R, up = grasp_frame(w, name, yaw)
        open_for(ctx, name, yaw)  # pre-open while moving: the futures start with the right opening
        q_now = w.data.ctrl[r.aids].copy()
        if abs(q_now[5]) > np.pi:  # wrist wound up: unwind it first (the gripper is symmetric)
            yield from move_joints(ctx, unwind_wrist(q_now), settle=0.0)
        if q_target is None:
            q_target = hover_q(ctx, name, yaw, self.cfg.hover_height)
        cur = r.ee_pose()
        f = w.crate_of(w.item_type[name])
        z = (f.origin()[2] if f is not None else 0.0) + self.cfg.hover_height
        hover = np.array([p[0], p[1], z])
        q_cur = w.data.ctrl[r.aids].copy()
        if q_target is not None and np.max(np.abs(q_cur - q_target)) < 1e-4:
            return SkillResult(True)
        # The gripper is the same after a half turn about its axis: plan both orientations and keep the
        # one that ends nearest the target posture (then the faster one). Otherwise the pick could first
        # have to unwind the wrist by half a turn (measured: 5 s extra).
        flip = R @ np.diag([-1.0, -1.0, 1.0])
        best = None
        for Rg in (R, flip):
            for zt in (TRANSIT_Z, z):
                try:
                    tr = plan_smooth(
                        r, q_cur,
                        [
                            (np.array([cur.pos[0], cur.pos[1], max(cur.pos[2], zt)]), cur.mat),
                            (np.array([p[0], p[1], max(z, zt)]), Rg),
                            (hover, Rg),
                        ],
                        ctx.rcfg.speed, dt=ctx.control_dt, start=(cur.pos, cur.mat),
                    )  # fmt: skip
                except PlanningError:
                    continue
                gap = float(np.max(np.abs(tr.q[-1] - q_target))) if q_target is not None else 0.0
                key = (gap > 0.3, abs(tr.q[-1][5]) > np.pi, tr.duration)
                if best is None or key < best[0]:
                    best = (key, tr)
                break
        if best is not None and not best[0][0]:
            yield from follow(ctx, best[1], settle=0.0)
            if q_target is not None and np.max(np.abs(w.data.ctrl[r.aids] - q_target)) > 1e-4:
                yield from move_joints(ctx, q_target, settle=0.0)  # tiny correction to the exact posture
        elif q_target is not None:
            # No smooth Cartesian path to that posture (seen: from above the mango crate to the pear crate,
            # where the straight path passes a point the arm cannot reach): go up, then move all joints
            # together to the hover posture (free space).
            q_up, e_up = r.solve_ik(
                np.array([cur.pos[0], cur.pos[1], max(cur.pos[2], TRANSIT_Z)]), cur.mat, q_cur, iters=60
            )
            if e_up < 2e-3:
                yield from move_joints(ctx, q_up, settle=0.0)
            yield from move_joints(ctx, q_target, settle=0.0)
        elif best is not None:
            yield from follow(ctx, best[1], settle=0.0)
        else:
            return SkillResult(False, error="planning: hover")
        # wait until the arm is still (the futures assume a resting start)
        for _ in range(60):
            if np.max(np.abs(w.data.qvel[r.dadr])) < 1e-3:
                break
            yield
        return SkillResult(True)

    def _pick_one(self, ctx: SkillContext, name: str, yaw: float = 0.0) -> SkillGen:
        """One smooth pick: a single blended motion to the grasp pose, with closed-loop tracking of the
        fruit on the way down, a check before the lift, and an in-place regrasp if the fruit moved.

        1. plan ONE smooth path (rise, transfer, turn, descend) with rounded corners and one min-jerk
           profile, so the arm does not stop above the fruit;
        2. while it runs, re-read the fruit position every control tick and shift the last part of the
           path by the fruit's drift (smoothly, with a low-pass filter), so the pads stay centred;
        3. close; check before lifting that the fruit is between the pads and centred;
        4. if not: open, re-centre on the fruit where it is now, close again (up to two times);
        5. lift along the approach direction.
        """
        w, r = ctx.world, ctx.robot
        rcfg = ctx.rcfg
        p = w.item_pos(name)
        R, up = grasp_frame(w, name, yaw)
        above = p + up * rcfg.approach_height
        open_for(ctx, name, yaw)  # only as wide as this grasp needs
        q_now = w.data.ctrl[r.aids].copy() if hasattr(r, "aids") else r.arm_qpos
        if abs(q_now[5]) > np.pi:  # wrist wound up: unwind it first (the gripper is symmetric)
            yield from move_tool(ctx, [(np.array([*r.ee_pose().pos[:2], TRANSIT_Z]), r.ee_pose().mat)], settle=0.0)
            yield from move_joints(ctx, unwind_wrist(w.data.ctrl[r.aids]), settle=0.0)
            q_now = w.data.ctrl[r.aids].copy()
        cur = r.fk(q_now)
        R = nearest_symmetric(R, cur.mat, up)
        grasp = p - up * 0.004
        traj, err = None, "planning"
        # Path variants, tried in order: (1) direct; (2) turn on the spot above the fruit (a wrist
        # singularity on the way); (3) lower transit height (far fruit the arm cannot reach at 0.30 m)
        lows = [TRANSIT_Z, TRANSIT_Z, max(above[2] + 0.01, 0.20)]
        for variant, zt in enumerate(lows):
            pv = [
                (np.array([cur.pos[0], cur.pos[1], max(cur.pos[2], zt)]), cur.mat),
                (np.array([above[0], above[1], max(above[2], zt)]), R),
                (above, R),
                (grasp, R),
            ]
            if variant == 1:
                pv.insert(1, (np.array([above[0], above[1], max(above[2], zt)]), cur.mat))
            try:
                traj = plan_smooth(r, q_now, pv, rcfg.speed, dt=ctx.control_dt, start=(cur.pos, cur.mat))
                break
            except PlanningError as e:
                err = f"planning: {e}"
        if traj is None:
            return SkillResult(False, error=err)
        if name in w.removed or (not self.off_shelf and name not in w.items_in_tray(w.item_type[name])):
            return SkillResult(False, error="item no longer on the shelf")
        yield from self._track(ctx, traj, name, p, R)
        if name in w.removed or (not self.off_shelf and name not in w.items_in_tray(w.item_type[name])):
            return SkillResult(False, error="item no longer on the shelf")
        # close while tracking (servo), check, regrasp in place
        for attempt in range(3):
            yield from self._servo_close(ctx, name, R)
            held = self._held(ctx, name)
            if held is not None and held != name:
                self._reclaim(w, name, held)
                name = held
            if held is not None and self._grasp_offset(ctx, name) <= MAX_GRASP_OFFSET * 0.75:
                break
            if attempt == 2:
                break
            # regrasp: open (only as wide as needed), re-centre on where the fruit is now, close again
            open_for(ctx, name, yaw)
            yield from ctx.wait(0.4)
            pn = w.item_pos(name)
            tool = r.ee_pose()
            R, up = grasp_frame(w, name, yaw)
            R = nearest_symmetric(R, tool.mat, up)
            target = pn - up * 0.004
            yield from move_tool(
                ctx, [(tool.pos + up * 0.012, tool.mat), (target + up * 0.012, R), (target, R)], speed=0.08, settle=0.05
            )
        held = self._held(ctx, name)
        if held is None:
            yield from set_gripper(ctx, False)
            yield from move_tool(ctx, [(w.item_pos(name) + up * rcfg.approach_height, R)])
            return SkillResult(False, error="no contact after closing")
        z0 = w.item_pos(name)[2]
        tool = r.ee_pose()
        yield from self._lift(ctx, name, R, up, rcfg.approach_height)
        lifted = w.item_pos(name)[2] - z0 > rcfg.approach_height * 0.5 and r.touching(w.item_body[name])
        if not lifted:
            yield from set_gripper(ctx, False)
            return SkillResult(False, error="item slipped during lift")
        off = self._grasp_offset(ctx, name)
        if off > MAX_GRASP_OFFSET:
            yield from self._put_back(ctx, name, tool.pos, up, R)
            return SkillResult(False, error=f"off-centre grasp ({off * 1000:.0f} mm), put back")
        return SkillResult(True, {"item": name})

    def _replay(self, ctx: SkillContext, plan) -> SkillGen:
        """Execute a planned pick: write the recorded controls tick by tick, and check every tick that
        the target fruit is where the plan expects it. If it is not (the plan was made in a small scene,
        or something moved), stop before closing, go back home and report "replan"."""
        w = ctx.world
        tape, track = plan.extra["tape"], plan.extra["fruit_track"]
        bid = w.item_body[plan.fruit]
        r = ctx.robot
        mine = np.concatenate([r.aids, [r.grip_aid]])  # only this station's actuators
        err = 0.0
        open_cmd = float(min(c[r.grip_aid] for c in tape))  # the gripper opens only partly: "closing" = above that
        for k, ctrl in enumerate(tape):
            closing = ctrl[r.grip_aid] > open_cmd + 1.0
            dev = float(np.linalg.norm(w.data.xpos[bid] - track[k - 1])) if k > 0 else 0.0
            if not closing:
                err = max(err, dev)
                if dev > self.cfg.replay_tolerance:  # quick check failed: abort before touching the fruit
                    self.replay_error = err
                    yield from make_skill("move_home").run(ctx)
                    return SkillResult(False, error=f"replan: fruit {dev * 1000:.1f} mm off the plan")
            w.data.ctrl[mine] = ctrl[mine]
            yield
        self.replay_error = err
        res = plan.extra["result"]
        name = res.info.get("item", plan.fruit) if res.ok else plan.fruit
        if name != plan.fruit:  # the plan closed on a neighbour of the same type
            self._reclaim(w, plan.fruit, name)
        if not ctx.robot.touching(w.item_body[name]):
            return SkillResult(False, error="item not held after replay")
        return SkillResult(True, {"item": name, "replay_error": err})

    @staticmethod
    def _crate_motion(ctx: SkillContext, name: str):
        """(frame, crate origin now) for the crate of `name`, or (None, 0)."""
        f = ctx.world.crate_of(ctx.world.item_type[name])
        return (f, f.origin().copy()) if f is not None else (None, np.zeros(3))

    def _servo_close(
        self, ctx: SkillContext, name: str, R, timeout: float = 0.9, gain: float = 0.35
    ) -> Generator[None, None, None]:
        """Close the gripper while moving WITH the crate and centring on the fruit.

        Feedforward: the tool target moves by the crate's known displacement every tick (with joint
        velocity feedforward, so there is no servo lag). Feedback: a fraction of the remaining error
        between the fruit centre and the pad centre line (tool x and y) is added, at most 3 mm per tick.
        While the pads close, the first pad to touch pushes the fruit; the hand moves with it, so both
        pads meet the fruit symmetric about its centre. The height relative to the crate stays fixed.
        """
        w, r = ctx.world, ctx.robot
        bid = w.item_body[name]
        dt = ctx.control_dt
        f, c_prev = self._crate_motion(ctx, name)
        r.set_gripper(True)
        q = w.data.ctrl[r.aids].copy()
        target = r.fk(q).pos.copy()
        t, last = 0.0, -1.0
        while t < timeout:
            if f is not None:  # feedforward: carry the target with the crate
                c_now = f.origin()
                target += c_now - c_prev
                c_prev = c_now.copy()
            tool = r.ee_pose()
            rel = tool.mat.T @ (w.data.xpos[bid] - tool.pos)
            step = gain * np.array([rel[0], rel[1], 0.0])
            n = np.linalg.norm(step)
            if n > 0.003:  # at most 3 mm per tick (0.3 m/s): smooth
                step *= 0.003 / n
            target = target + tool.mat @ step
            q_t, e = r.solve_ik(target, R, q, iters=8)
            if e < 2e-3:
                r.set_arm_target(q_t, (q_t - q) / dt)
                q = q_t
            yield
            t += dt
            o = r.gripper_opening()
            if t > 0.25 and abs(o - last) < 1e-4:  # pads stopped: closed on the fruit (or on nothing)
                break
            last = o
        yield from self._ride(ctx, name, R, 0.1)

    def _ride(self, ctx: SkillContext, name: str, R, seconds: float) -> Generator[None, None, None]:
        """Hold the tool still RELATIVE TO THE CRATE for `seconds` (moving with the shake)."""
        w, r = ctx.world, ctx.robot
        dt = ctx.control_dt
        f, c_prev = self._crate_motion(ctx, name)
        q = w.data.ctrl[r.aids].copy()
        target = r.fk(q).pos.copy()
        for _ in range(max(1, int(round(seconds / dt)))):
            if f is not None:
                c_now = f.origin()
                target += c_now - c_prev
                c_prev = c_now.copy()
                q_t, e = r.solve_ik(target, R, q, iters=8)
                if e < 2e-3:
                    r.set_arm_target(q_t, (q_t - q) / dt)
                    q = q_t
            yield

    def _lift(self, ctx: SkillContext, name: str, R, up, height: float, speed: float = 0.25) -> SkillGen:
        """Lift along `up` by `height` with a min-jerk profile, starting WITH the crate's motion and
        fading it out as the fruit leaves the crate (no jerk between crate motion and free lift)."""
        from restock.motion.planner import min_jerk

        w, r = ctx.world, ctx.robot
        dt = ctx.control_dt
        f, c_prev = self._crate_motion(ctx, name)
        q = w.data.ctrl[r.aids].copy()
        start = r.fk(q).pos.copy()
        T = max(0.5, 1.875 * height / speed)
        n = int(np.ceil(T / dt))
        carry = np.zeros(3)
        for k in range(1, n + 1):
            s = min_jerk(np.array([k / n]))[0]
            if f is not None:
                c_now = f.origin()
                carry += (c_now - c_prev) * (1.0 - s)  # follow the crate less and less while lifting
                c_prev = c_now.copy()
            target = start + up * height * s + carry
            q_t, e = r.solve_ik(target, R, q, iters=8)
            if e < 2e-3:
                r.set_arm_target(q_t, (q_t - q) / dt)
                q = q_t
            yield
        r.set_arm_target(q)
        yield from ctx.wait(0.15)
        return SkillResult(True)

    def _track(self, ctx: SkillContext, traj, name: str, p_plan, R) -> Generator[None, None, None]:
        """Follow `traj`, moving WITH the crate in the last part (the final 0.15 m of path).

        Feedforward, not reaction: the crate's motion is known (`World.shakers`), so the tool target
        is shifted by the crate displacement at the current time, blended in smoothly. On top, a slow
        correction follows the fruit's position relative to the crate (it rolls inside the crate).
        Joint velocity feedforward cancels the 0.2 s servo lag, so the hand is where the crate is,
        not where it was."""
        w, r = ctx.world, ctx.robot
        bid = w.item_body[name]
        f = w.crate_of(w.item_type[name])
        dt = ctx.control_dt
        c0 = f.origin() if f is not None else np.zeros(3)
        rel0 = f.to_local(p_plan) if f is not None else p_plan
        corr = np.zeros(3)
        q_prev = traj.q[0]
        prev_target = None
        t = 0.0
        while t < traj.duration:
            t += dt
            i = traj.index(t)
            q = traj.sample(t)
            qd = (traj.sample(t + dt) - traj.sample(t - dt)) / (2 * dt)
            rem = traj.remaining[i] if traj.remaining is not None else 1.0
            if rem < 0.15:
                blend = min(1.0, (0.15 - rem) / 0.05)  # fade the shift in over the first 5 cm
                shift = np.zeros(3)
                if f is not None:
                    move = f.origin() - c0  # crate displacement now (known motion)
                    rel = f.to_local(w.data.xpos[bid]) - rel0  # fruit roll inside the crate
                    corr += 0.1 * (f.R @ np.array([rel[0], rel[1], 0.0]) - corr)
                    shift = blend * (np.array([move[0], move[1], 0.0]) + corr)
                else:
                    drift = w.data.xpos[bid] - p_plan
                    corr += 0.1 * (np.array([drift[0], drift[1], 0.0]) - corr)
                    shift = blend * corr
                target = traj.pos[i] + shift
                q_t, err = r.solve_ik(target, traj.rot[i], q_prev, iters=8)
                if err < 2e-3:
                    if prev_target is not None:
                        qd = (q_t - prev_target) / dt
                    q = q_t
                    prev_target = q_t
            r.set_arm_target(q, qd)
            q_prev = q
            yield
        yield from ctx.wait(0.1)

    def _put_back(self, ctx: SkillContext, name: str, grasp, up, R) -> Generator[None, None, None]:
        """Set a badly held fruit down again. In a crate: move it inward (always above the crate floor,
        so a slip lands in the crate) and release it low in the middle, away from the low front lip;
        it rolls back to the front by itself. On a flat tray: back where it was."""
        w = ctx.world
        f = w.crate_of(w.item_type[name])
        r_item = w.items[w.item_type[name]].radius
        if f is None:
            yield from move_tool(ctx, [(grasp + up * 0.01, R)], speed=0.2, settle=0.05)
        else:
            tool = ctx.robot.ee_pose().pos
            fruit = w.item_pos(name)
            off = tool - fruit  # keep the current hold: move the fruit, not the tool point
            lt = f.to_local(fruit)
            mid_high = f.to_world([0.0, -f.hy + 0.16, max(lt[2], 0.08)]) + off
            mid_low = f.to_world([0.0, -f.hy + 0.16, f.floor(0.0) + r_item + 0.012]) + off
            yield from move_tool(ctx, [(mid_high, R), (mid_low, R)], speed=0.2, settle=0.05)
        yield from set_gripper(ctx, False)
        yield from ctx.wait(0.3)
        tool = ctx.robot.ee_pose().pos
        yield from move_tool(ctx, [(tool + up * ctx.rcfg.approach_height, R)], settle=0.0)

    @staticmethod
    def _grasp_offset(ctx: SkillContext, name: str) -> float:
        """Distance (m) of the held fruit centre from the pad centre line, across the pads."""
        w, r = ctx.world, ctx.robot
        d = w.data
        site = r.site if hasattr(r, "site") else None
        if site is None:
            return 0.0
        rt = d.site_xmat[site].reshape(3, 3)
        rel = rt.T @ (d.xpos[w.item_body[name]] - d.site_xpos[site])
        return float(abs(rel[0]))

    def _held(self, ctx: SkillContext, chosen: str) -> str | None:
        """The fruit of the ordered type that touches both pads (prefer the chosen one)."""
        w, r = ctx.world, ctx.robot
        if r.touching(w.item_body[chosen]):
            return chosen
        for n in w.available(self.item_type):
            if r.touching(w.item_body[n]):
                return n
        return None


@register_skill("push")
class Push(Skill):
    """Push a fruit to free space with the closed gripper (non-prehensile), so that it becomes easy
    to grasp. The tool goes down behind the fruit, slides through it toward the target point, and
    lifts out again. The motion is one smooth path."""

    def __init__(
        self, item: str, target_xy, height: float = 0.5, mode: str = "side", hold: float = 0.0, lift_speed: float = 0.0
    ):
        """mode "side": the closed pads push the fruit from behind (needs room behind it).
        mode "roll": the closed pads press lightly on TOP of the fruit and drag it, so it rolls under
        them; the hand stays above the crate walls (for a fruit in a corner or against a wall)."""
        self.item, self.target_xy, self.height, self.mode = item, np.asarray(target_xy, float), height, mode
        #: s, longest wait with the pads against the fruit after the push, until the fruit is still
        #: (its centre of mass may be high after rolling: without the pads it rolls back)
        self.hold = hold
        #: m/s, lift speed after the hold (0 = the normal path speed)
        self.lift_speed = lift_speed

    def run(self, ctx: SkillContext) -> SkillGen:
        if self.mode == "roll":
            return (yield from self._roll(ctx))
        return (yield from self._side(ctx))

    def _transit_path(self, ctx, cur, points, R):
        """Plan via the transit height, falling back to a lower transit for far corners."""
        r = ctx.robot
        last = None
        for zt in (TRANSIT_Z, max(points[0][2] + 0.06, 0.20)):
            wps = [
                (np.array([cur.pos[0], cur.pos[1], max(cur.pos[2], zt)]), cur.mat),
                (np.array([points[0][0], points[0][1], zt]), R),
            ]
            wps += [(p, R) for p in points]
            try:
                return plan_smooth(
                    r, ctx.world.data.ctrl[r.aids].copy(), wps, ctx.rcfg.speed * 0.6, dt=ctx.control_dt, corner=0.02
                )
            except PlanningError as e:
                last = e
        raise last

    def _roll(self, ctx: SkillContext) -> SkillGen:
        from restock.world.scene import item_semi_axes

        w, r = ctx.world, ctx.robot
        p = w.item_pos(self.item)
        top = p[2] + float(item_semi_axes(w.items[w.item_type[self.item]])[2])
        d = self.target_xy - p[:2]
        dist = float(np.linalg.norm(d))
        if dist < 0.005:
            return SkillResult(True, {"item": self.item, "moved": 0.0})
        u = d / dist
        yaw = float(np.arctan2(u[1], u[0]))
        R, up = grasp_frame(w, self.item, yaw)
        R = nearest_symmetric(R, r.ee_pose().mat, up)
        r.set_gripper(True)
        yield from ctx.wait(0.4)
        # closed pads reach about 18 mm below the tool point: press 4 mm into the fruit's top, on the
        # wall side of the top (1 cm behind the centre), then drag; the fruit rolls under the pads
        z = top + 0.018 - 0.004
        start = np.array([p[0] - u[0] * 0.010, p[1] - u[1] * 0.010, z])
        end = np.array([p[0] + u[0] * (dist - 0.010), p[1] + u[1] * (dist - 0.010), z])
        cur = r.ee_pose()
        try:
            traj = self._transit_path(ctx, cur, [start + up * 0.05, start, end, end + up * 0.08], R)
        except PlanningError as e:
            r.set_gripper(False)
            return SkillResult(False, error=f"planning: {e}")
        yield from follow(ctx, traj, settle=0.2)
        r.set_gripper(False)
        moved = float(np.linalg.norm(w.item_pos(self.item)[:2] - p[:2]))
        return SkillResult(True, {"item": self.item, "moved": moved})

    def _side(self, ctx: SkillContext) -> SkillGen:
        w, r = ctx.world, ctx.robot
        p = w.item_pos(self.item)
        rad = footprint_radius(w, self.item)
        d = self.target_xy - p[:2]
        dist = float(np.linalg.norm(d))
        if dist < 0.005:
            return SkillResult(True, {"item": self.item, "moved": 0.0})
        u = d / dist
        # The closed gripper is the paddle: its long side (the finger axis, about 2 x 22 mm pads plus the
        # linkage) lies ACROSS the push direction, so it fits in the gap between the fruit and a wall.
        # tool_down(yaw) puts the finger axis at (sin yaw, -cos yaw): yaw = atan2(u) makes it perpendicular to u.
        yaw = float(np.arctan2(u[1], u[0]))
        R, up = grasp_frame(w, self.item, yaw)
        R = nearest_symmetric(R, r.ee_pose().mat, up)
        z = p[2] - rad * (1 - self.height) + 0.004  # contact below the fruit's equator: it slides, it does not jump
        back = rad + self.paddle_gap
        start = np.array([p[0] - u[0] * back, p[1] - u[1] * back, z])
        end = np.array([self.target_xy[0] - u[0] * (rad + 0.006), self.target_xy[1] - u[1] * (rad + 0.006), z])
        r.set_gripper(True)
        yield from ctx.wait(0.4)
        cur = r.ee_pose()
        pts = [start + up * 0.06, start, end] if self.hold > 0 else [start + up * 0.06, start, end, end + up * 0.08]
        try:
            traj = self._transit_path(ctx, cur, pts, R)
        except PlanningError as e:
            r.set_gripper(False)
            return SkillResult(False, error=f"planning: {e}")
        yield from follow(ctx, traj, settle=0.2 if self.hold <= 0 else 0.0)
        if self.hold > 0:
            # keep the pads against the fruit until it is still, then lift
            bid = w.item_body[self.item]
            dadr = w.model.jnt_dofadr[w.model.body_jntadr[bid]]
            t_end = w.time + self.hold
            still = 0
            while w.time < t_end:
                v = w.data.qvel[dadr : dadr + 6]
                still = still + 1 if (np.linalg.norm(v[:3]) < 0.005 and np.linalg.norm(v[3:]) < 0.1) else 0
                if still >= 10:
                    break
                yield
            tool = r.ee_pose()
            yield from move_tool(
                ctx, [(tool.pos + up * 0.08, tool.mat)], speed=self.lift_speed or ctx.rcfg.speed * 0.6, settle=0.0
            )
        r.set_gripper(False)
        moved = float(np.linalg.norm(w.item_pos(self.item)[:2] - p[:2]))
        return SkillResult(True, {"item": self.item, "moved": moved})

    #: m between the fruit surface and the paddle centre at the start of the push (the closed pads
    #: are about 16 mm thick together): the paddle needs this much room behind the fruit
    paddle_gap = 0.012


#: s (wall clock) a pick waits for the vision check of its crate before it goes on without it
CRATE_CHECK_TIMEOUT_S = 30.0


def _check_crate(ctx, typ: str) -> Generator[None, None, None]:
    """Before picking: let the vision model look at the crate and leave the fruit it calls bruised (once per
    `quality_recheck_s` of simulated time; a refill resets it). The robot holds still meanwhile. Without a model,
    or when the check fails or takes too long, the pick goes on without it."""
    w = ctx.world
    inspect = getattr(ctx, "inspect_crate", None)
    if inspect is None or w.crate_of(typ) is None:
        return
    last = w.crate_checked.get(typ)
    if last is not None and w.time - last < w.cfg.perception.quality_recheck_s:
        return
    import time as _time

    w.crate_checked[typ] = w.time
    fut = inspect(typ)
    t0 = _time.perf_counter()
    while not fut.done():
        if _time.perf_counter() - t0 > CRATE_CHECK_TIMEOUT_S:
            fut.cancel()
            log.warning("vision check of the %s crate timed out; picking without it", typ)
            return
        yield
    try:
        flagged = fut.result()
    except Exception:
        log.exception("vision check of the %s crate failed; picking without it", typ)
        return
    on_shelf = set(w.items_in_tray(typ))
    w.rejected |= {n for n in flagged if n in on_shelf}


def _none_left(w, typ: str) -> str:
    if any(w.item_type[n] == typ for n in w.rejected if n not in w.removed):
        return f"no good {typ} left: the rest is bruised"
    return f"out of stock: {typ}"


def _in_background(ctx, what: str, job) -> Generator[None, None, Any]:
    """Run a planner `job(view, fctx)` in a background thread on a frozen copy of the scene, and yield one
    control tick at a time until it is done (the main loop keeps stepping, drawing and serving).

    The copy is taken here, on the main thread, before anything moves on: the futures start from exactly
    this state, as before. The robot holds its pose while it waits (its commands do not change), so the
    replay starts from the same arm state; the fruit is at rest, and the quick check during the replay
    catches anything that moved meanwhile."""
    planners = ctx.planners
    if planners is None:
        raise RuntimeError("no planners in the skill context")
    w = ctx.world
    f = w.crate_of(ctx.station.items[0]) if getattr(ctx.station, "items", None) else None
    shaking = any(sh.active(w.data.time) for sh in getattr(w, "shakers", {}).values()) if f is not None else False
    if shaking:
        # a shaking crate moves with time: a plan computed while the clock runs on would start at another
        # phase of the shake. Keep the old exact behaviour here (blocking, rare: only while a crate shakes).
        return job(w, ctx)
    view, fctx = planners.snapshot(ctx)
    t0 = w.time
    import time as _time

    wall0 = _time.perf_counter()
    fut = planners.submit(job, view, fctx)
    while not fut.done():
        yield
    w.emit({"type": "planned", "station": ctx.station.name, "what": what, "sim_wait_s": round(w.time - t0, 2),
            "compute_s": round(_time.perf_counter() - wall0, 2)})  # fmt: skip
    return fut.result()


#: failed quick grasps remembered per station (fixed size: oldest entries are dropped, no memory growth)
FAILED_MEMORY = 32
#: m: a remembered failure is forgotten once that fruit has moved more than this (a new situation)
FAILED_FORGET_MOVE = 0.01


def _failed(ctx):
    """Bounded memory of failed quick grasps of this station: deque of (fruit, yaw, fruit position)."""
    import collections

    st = ctx.station
    if not hasattr(st, "_failed_quick"):
        st._failed_quick = collections.deque(maxlen=FAILED_MEMORY)
    return st._failed_quick


def _recently_failed(ctx, name: str, yaw: float) -> bool:
    """True if this fruit was grasped at (about) this yaw and slipped, and has not moved since."""
    w = ctx.world
    p = w.item_pos(name)
    for n, y, q in _failed(ctx):
        if n != name or float(np.linalg.norm(p - q)) > FAILED_FORGET_MOVE:
            continue
        d = abs((yaw - y + np.pi / 2) % np.pi - np.pi / 2)  # the pads are symmetric under a half turn
        if d < np.radians(20):
            return True
    return False


#: candidates scored by the learned model per decision (the best by free room; the rest are hopeless)
MODEL_TOP_K = 48


def _model_candidate(w, ctx, typ: str):
    """(fruit, yaw, P) of the grasp the learned model trusts most, if P >= its threshold; else None. Runs on a
    frozen copy of the scene in a background thread (see `_in_background`); no simulation step."""
    model = model_for(typ)
    if model is None:
        return None
    cands = []
    for name in w.available(typ):
        if is_covered(w, name):
            continue
        for y in np.radians(np.arange(-75, 91, 15)):
            y = float(y)
            if width_across(w, name, y) > MAX_GRIP_HALF_WIDTH or wall_clearance(w, name, y) < -WALL_TOUCH:
                continue
            if _recently_failed(ctx, name, y):
                continue
            cands.append((grasp_ease(w, name, y), name, y))
    if not cands:
        return None
    cands.sort(reverse=True)
    cands = cands[:MODEL_TOP_K]
    clouds = np.stack([candidate_cloud(w, n, y) for _e, n, y in cands])
    feats = np.stack([candidate_features(w, n, y) for _e, n, y in cands])
    p = model.prob(clouds, feats)
    i = int(np.argmax(p))
    if p[i] < model.threshold:
        return None
    return cands[i][1], cands[i][2], float(p[i])


def _next_plans(ctx) -> dict:
    """Background plans of this station, by fruit type (one at a time)."""
    st = ctx.station
    if not hasattr(st, "_next_plans"):
        st._next_plans = {}
    return st._next_plans


class MoveFruit(Skill):
    """Grab a fruit HIGH and move it a few cm (sliding it on the floor), put it down, open, go up.

    For a fruit that cannot be picked where it is (at a wall, in a corner): the flared walls leave more
    room higher up, and the pads only need to hold the fruit well enough to slide it, not to carry it.
    Unlike a push, the fruit does not roll, so its off-centre centre of mass does not roll it back.
    """

    def __init__(self, item: str, target_xy, dz: float = 0.014):
        self.item, self.target_xy, self.dz = item, np.asarray(target_xy, float), dz

    def run(self, ctx: SkillContext) -> SkillGen:
        w, r = ctx.world, ctx.robot
        name = self.item
        yaw = best_move_yaw(w, name, self.dz)
        if yaw is None:
            return SkillResult(False, error="no grab angle clears the walls")
        p = w.item_pos(name)
        R, up = grasp_frame(w, name, yaw)
        R = nearest_symmetric(R, r.ee_pose().mat, up)
        g = p + up * (self.dz - 0.004)
        open_for(ctx, name, yaw)
        res = yield from move_tool(ctx, [(np.array([g[0], g[1], max(g[2] + 0.10, TRANSIT_Z)]), R), (g + up * 0.06, R), (g, R)],
                                   speed=ctx.rcfg.speed, settle=0.05)  # fmt: skip
        if res is not None and not res.ok:
            return res
        yield from set_gripper(ctx, True, timeout=0.6)
        if Pick(w.item_type[name])._held(ctx, name) != name:
            yield from set_gripper(ctx, False, timeout=0.4)
            tool = r.ee_pose()
            yield from move_tool(ctx, [(tool.pos + up * 0.08, tool.mat)], settle=0.0)
            return SkillResult(False, error="grab for move failed")
        tool = r.ee_pose()
        d = self.target_xy - w.item_pos(name)[:2]
        b = tool.pos + np.r_[d, 0.0]
        yield from move_tool(ctx, [(b, tool.mat)], speed=0.06, settle=0.1)
        yield from set_gripper(ctx, False, timeout=0.5)
        tool = r.ee_pose()
        yield from move_tool(ctx, [(tool.pos + up * 0.08, tool.mat)], speed=0.15, settle=0.0)
        return SkillResult(True, {"item": name, "moved": float(np.linalg.norm(w.item_pos(name)[:2] - p[:2]))})


class _Raised:
    """The world seen from a point `dz` above the fruit centre (for the wall check of a high grab)."""

    def __init__(self, w, dz):
        self._w, self._dz = w, dz

    def item_pos(self, n):
        return self._w.item_pos(n) + np.array([0.0, 0.0, self._dz])

    def __getattr__(self, k):
        return getattr(self._w, k)


def best_move_yaw(w, name: str, dz: float, min_clear: float = 0.0) -> float | None:
    """Grab angle for `MoveFruit`: fits the fruit width, clears the walls at the raised grab point and
    leaves the most room for the pads (other fruit). None if no angle clears the walls."""
    best = None
    for y in np.radians(np.arange(-90, 91, 15)):
        if width_across(w, name, y) > MAX_GRIP_HALF_WIDTH:
            continue
        wall = wall_clearance(_Raised(w, dz), name, y)
        if wall < min_clear:
            continue
        score = min(wall, min(pad_clearances(w, name, y)) + 0.01)
        if best is None or score > best[0]:
            best = (score, float(y))
    return None if best is None else best[1]


@register_skill("return_stray")
class ReturnStray(Skill):
    """Put a fruit that fell out of its crate (on the table, the belt, another crate) back into it.

    1. grasp it where it lies (closed-loop pick, at the yaw with the most room for the pads);
    2. carry it over the free spot in its crate with the most room (or the lowest point of the pile);
    3. lower it until it is about 1 cm above the floor / pile, open, go up.
    If the robot cannot reach it, or the grasp fails twice, the fruit is written off as lost.
    """

    attempts = 2

    def __init__(self, item: str):
        self.item = item

    def run(self, ctx: SkillContext) -> SkillGen:
        w, r = ctx.world, ctx.robot
        name = self.item
        typ = w.item_type[name]
        w.reserved.add(name)
        if not can_reach(r, w.item_pos(name)):
            w.write_off(name, "fell out of reach")
            return SkillResult(False, error="stray out of reach")
        w.emit({"type": "stray_return", "station": ctx.station.name, "item": typ, "name": name})
        err = "grasp failed"
        for _ in range(self.attempts):
            yaw = stray_yaw(w, name)
            pick = Pick(typ, cfg=ctx.rcfg.pick, off_shelf=True)  # a stray fruit is not in its crate
            res = yield from pick._pick_one(ctx, name, yaw)
            if res.ok and r.touching(w.item_body[name]):
                break
            err = res.error or err
            r.set_gripper(False)
        else:
            yield from make_skill("move_home").run(ctx)
            w.write_off(name, f"could not grasp the stray fruit: {err}")
            return SkillResult(False, error=err)
        spot = drop_spot(w, name)
        if spot is None or not can_reach(r, spot):
            spot = None
        if spot is None:  # nowhere to put it: hold it over its crate's lowest point anyway
            f = w.crate_of(typ)
            spot = f.to_world([0.0, 0.0, 0.05]) if f is not None else w.item_pos(name)
        tool = r.ee_pose()
        rel = w.item_pos(name) - tool.pos  # fruit centre relative to the tool point (keeps the grasp)
        target = spot - rel
        res = yield from move_tool(
            ctx,
            [(np.array([tool.pos[0], tool.pos[1], TRANSIT_Z]), tool.mat), (np.array([target[0], target[1], TRANSIT_Z]), tool.mat),
             (target, tool.mat)],
        )  # fmt: skip
        if res is not None and not res.ok:
            yield from set_gripper(ctx, False)
            w.reserved.discard(name)
            return res
        yield from set_gripper(ctx, False)
        yield from ctx.wait(0.4)
        tool = r.ee_pose()
        yield from move_tool(ctx, [(np.array([tool.pos[0], tool.pos[1], TRANSIT_Z]), tool.mat)], settle=0.0)
        w.reserved.discard(name)
        yield from ctx.wait(0.5)
        back = name in w.items_in_tray(typ)
        if back:
            w._stray_since.pop(name, None)
        w.emit(
            {
                "type": "stray_returned" if back else "stray_missed",
                "station": ctx.station.name,
                "item": typ,
                "name": name,
            }
        )
        return SkillResult(back, {"item": name}, None if back else "missed the crate")


def can_reach(robot, pos, height: float = 0.0) -> bool:
    """True if the tool can point straight down at `pos` (+ height)."""
    q0 = robot.d.ctrl[robot.aids].copy() if hasattr(robot, "aids") else robot.arm_qpos
    for yaw in (0.0, np.pi / 2):
        _q, e = robot.solve_ik(np.asarray(pos, float) + [0, 0, height], tool_down(yaw), q0, iters=80)
        if e < 2e-3:
            return True
    return False


def stray_yaw(w, name: str) -> float:
    """Grasp yaw for a stray fruit: narrow enough between the pads, most room for the pads."""
    best = None
    for y in np.radians(np.arange(-90, 91, 15)):
        if width_across(w, name, y) > MAX_GRIP_HALF_WIDTH:
            continue
        room = min(pad_clearances(w, name, y))
        if best is None or room > best[0]:
            best = (room, float(y))
    return 0.0 if best is None else best[1]


def drop_spot(w, name: str):
    """Where to put a fruit back into its crate (world point of the fruit centre, about 1 cm above the
    floor or the pile): the floor point with the most free room, else the lowest point of the pile."""
    from restock.world.scene import item_semi_axes

    typ = w.item_type[name]
    f = w.crate_of(typ)
    if f is None:
        return None
    a = item_semi_axes(w.items[typ])
    spots = free_spots(w, typ, margin=0.004)
    if spots:
        return f.to_world([*f.to_local(np.r_[spots[0], 0.0])[:2], float(a[2]) + 0.01])
    top = w._on_pile_point(typ, name)
    return None if top is None else np.asarray(top) + [0, 0, 0.008]


def _carry_joint_space(ctx: SkillContext, lift, R_lift, target, R) -> SkillGen:
    """Carry a held fruit when the straight Cartesian path fails: straight up (keeping the grasp
    orientation), then in joint space to the transit pose above the target, then straight down."""
    w, r = ctx.world, ctx.robot
    up = yield from move_tool(ctx, [(lift, R_lift)], settle=0.0)
    if up is not None and not up.ok:
        return up
    above = np.array([target[0], target[1], TRANSIT_Z])
    q_now = w.data.ctrl[r.aids].copy()
    best = None
    for seed in (q_now, np.asarray(ctx.station.home_q, float)):
        q, e = r.solve_ik(above, R, seed, iters=150)
        if e < 2e-3:
            q = np.array(q, float)
            if best is None or np.max(np.abs(q - q_now)) < np.max(np.abs(best - q_now)):
                best = q
    if best is None:
        return SkillResult(False, error="planning: no pose above the box")
    yield from move_joints(ctx, best, speed=1.0, settle=0.05)
    return (yield from move_tool(ctx, [(target, R)], settle=0.05))


@register_skill("place_in_box")
class PlaceInBox(Skill):
    """Carry the held item over a free spot in the box at the station and release it."""

    def __init__(self, item: str, slot_index: int):
        self.item, self.slot_index = item, slot_index

    def run(self, ctx: SkillContext) -> SkillGen:
        w, r = ctx.world, ctx.robot
        box: Box | None = w.conveyor.box_at(ctx.station.index)
        if box is None:
            return SkillResult(False, error="no box at the station")
        slots = w.drop_slots(box)
        off = slots[self.slot_index % len(slots)]
        bp = w.data.xpos[box.body]
        top = bp[2] + w.cfg.scene.box.inner[2] + w.cfg.scene.box.wall
        rel_z = top + ctx.rcfg.release_height
        target = np.array([bp[0] + off[0], bp[1] + off[1], rel_z])
        R = tool_down(0.0)
        cur = r.ee_pose()
        bid = w.item_body[self.item]
        # Carry the fruit up and over without turning the gripper (a turn while lifting can make a
        # fruit in a tilted grasp slip), then turn to the release orientation above the box.
        lift = np.array([cur.pos[0], cur.pos[1], TRANSIT_Z])
        res = yield from move_tool(
            ctx, [(lift, cur.mat), (np.array([target[0], target[1], TRANSIT_Z]), R), (target, R)]
        )
        if not res.ok:
            # The straight path can pass a point the arm cannot reach (seen: an orange from the outer edge
            # of its crate; the path passes close to the robot base). Never open the gripper here: lift
            # straight up, then move all joints together to the pose above the box (free space).
            res = yield from _carry_joint_space(ctx, lift, cur.mat, target, R)
            if not res.ok:
                # abandon the transfer: drop the fruit and its claim, so the stray and lost-item sweeps see it
                yield from set_gripper(ctx, False)
                w.reserved.discard(self.item)
                return res
        if not r.touching(bid):
            w.reserved.discard(self.item)
            # The fruit fell. If it fell into this box anyway, it counts (it is the ordered type).
            yield from ctx.wait(0.6)
            if self.item in w.box_contents(box):
                box.contents.append(self.item)
                return SkillResult(True, {"item": self.item, "box": box.name, "dropped": True})
            return SkillResult(False, error="item lost during transfer")
        yield from set_gripper(ctx, False)
        yield from ctx.wait(0.5)
        w.reserved.discard(self.item)
        inside = self.item in w.box_contents(box)
        yield from move_tool(ctx, [(np.array([target[0], target[1], TRANSIT_Z]), R)], settle=0.0)
        if not inside:
            return SkillResult(False, error="item missed the box")
        box.contents.append(self.item)
        return SkillResult(True, {"item": self.item, "box": box.name})


@register_skill("wait_for_box")
class WaitForBox(Skill):
    """Wait until a box (optionally: the box of a given request) stops at this station."""

    def __init__(self, request_id: str | None = None, timeout: float = 120.0):
        self.request_id, self.timeout = request_id, timeout

    def run(self, ctx: SkillContext) -> SkillGen:
        w = ctx.world
        t = 0.0
        while True:
            box = w.conveyor.box_at(ctx.station.index)
            if box is not None and (self.request_id is None or box.request_id == self.request_id):
                return SkillResult(True, {"box": box.name})
            yield
            t += ctx.control_dt
            if t > self.timeout:
                return SkillResult(False, error="box did not arrive")


@register_skill("release_box")
class ReleaseBox(Skill):
    """This station is done with the box in front of it: the box drives on."""

    def run(self, ctx: SkillContext) -> SkillGen:
        w = ctx.world
        box = w.conveyor.box_at(ctx.station.index)
        if box is None:
            return SkillResult(False, error="no box at the station")
        w.conveyor.release(box)
        yield
        return SkillResult(True, {"box": box.name, "state": BoxState.MOVING.value})
