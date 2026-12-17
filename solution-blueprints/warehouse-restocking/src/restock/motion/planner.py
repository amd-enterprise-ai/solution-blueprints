# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Motion generation.

`MotionPlanner` is the seam where a heavier planner (MoveIt 2 over ROS 2, cuRobo, OMPL)
can be plugged in later. The built-in `CartesianPlanner` is enough for this station:
the workspace is open, so straight tool paths (with a lift / transfer / descend pattern)
through damped-least-squares IK give smooth, collision-free motion.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

import numpy as np
from restock.robots.base import Robot


class PlanningError(RuntimeError):
    pass


@dataclass
class JointTrajectory:
    """Joint positions sampled at a fixed rate (optionally with the tool pose of every sample)."""

    dt: float
    q: np.ndarray  # (T, n)
    pos: np.ndarray | None = None  # (T, 3) tool position of every sample (smooth paths)
    rot: np.ndarray | None = None  # (T, 3, 3) tool orientation of every sample
    remaining: np.ndarray | None = None  # (T,) path length still to go (m)

    def index(self, t: float) -> int:
        return int(min(max(round(t / self.dt), 0), len(self.q) - 1))

    @property
    def duration(self) -> float:
        return self.dt * (len(self.q) - 1)

    def sample(self, t: float) -> np.ndarray:
        if t <= 0:
            return self.q[0]
        i = t / self.dt
        k = int(i)
        if k >= len(self.q) - 1:
            return self.q[-1]
        a = i - k
        return (1 - a) * self.q[k] + a * self.q[k + 1]


def min_jerk(s: np.ndarray) -> np.ndarray:
    return 10 * s**3 - 15 * s**4 + 6 * s**5


class MotionPlanner(ABC):
    @abstractmethod
    def plan_cartesian(
        self, robot: Robot, q_start: np.ndarray, waypoints: list[tuple[np.ndarray, np.ndarray]], speed: float
    ) -> JointTrajectory:
        """Plan through tool-point waypoints [(pos, rot), ...] starting at q_start."""


class CartesianPlanner(MotionPlanner):
    def __init__(self, dt: float = 0.01, step: float = 0.01, min_seg_time: float = 0.35, max_joint_speed: float = 2.0):
        self.dt = dt
        self.step = step  # IK sampling distance along the path (m)
        self.min_seg_time = min_seg_time
        self.max_joint_speed = max_joint_speed

    def plan_cartesian(self, robot, q_start, waypoints, speed):
        q = np.asarray(q_start, float)
        cur = robot.fk(q)
        out = [q[None]]
        p0, R0 = cur.pos, cur.mat
        for p1, R1 in waypoints:
            p1 = np.asarray(p1, float)
            dist = float(np.linalg.norm(p1 - p0))
            ang = _rot_angle(R0, R1)
            T = max(self.min_seg_time, dist / speed * 1.6, ang / 1.5)  # 1.6: peak/mean speed of min-jerk
            n_ik = max(2, int(np.ceil(max(dist / self.step, ang / 0.05))))
            s_ik = np.linspace(0, 1, n_ik + 1)[1:]
            qs = [q]
            for s in s_ik:
                p = p0 + (p1 - p0) * s
                R = _slerp_mat(R0, R1, s)
                q, err = robot.solve_ik(p, R, q)
                if err > 2e-3:
                    raise PlanningError(f"IK failed at {np.round(p, 3)} (err {err:.4f})")
                qs.append(q)
            qs = np.array(qs)
            # joint-space jump check (no flips between samples)
            if np.max(np.abs(np.diff(qs, axis=0))) > 0.5:
                raise PlanningError("IK branch jump along path")
            # retime with min-jerk on the path parameter
            peak = np.max(np.abs(np.diff(qs, axis=0))) * len(qs) * 1.9 / max(T, 1e-6)
            if peak > self.max_joint_speed:
                T *= peak / self.max_joint_speed
            n = max(2, int(np.ceil(T / self.dt)))
            u = min_jerk(np.linspace(0, 1, n + 1)[1:]) * (len(qs) - 1)
            k = np.minimum(u.astype(int), len(qs) - 2)
            a = (u - k)[:, None]
            out.append((1 - a) * qs[k] + a * qs[k + 1])
            p0, R0 = p1, np.asarray(R1, float)
        return JointTrajectory(self.dt, np.concatenate(out))


def plan_smooth(
    robot, q0, waypoints, speed: float, dt: float = 0.01, corner: float = 0.05, max_joint_speed: float = 2.0, start=None
) -> JointTrajectory:
    """One smooth motion through tool waypoints [(pos, rot), ...] without stopping at them.

    The corners of the polyline are rounded (quadratic Bezier, radius up to `corner`); the
    orientation is interpolated along each segment; the whole path is timed with ONE min-jerk
    profile over its length (start and end at rest, no stop in between). Returns the joint
    trajectory with the tool pose and the remaining path length of every sample.
    """
    q = np.asarray(q0, float)
    if start is None:
        cur = robot.fk(q)
        start = (cur.pos, cur.mat)
    pts = [np.asarray(start[0], float)] + [np.asarray(p, float) for p, _ in waypoints]
    rots = [np.asarray(start[1], float)] + [np.asarray(R, float) for _, R in waypoints]
    # drop empty segments; a zero-length segment that turns the tool is kept (a turn on the spot)
    P, Rs = [pts[0]], [rots[0]]
    for p, R in zip(pts[1:], rots[1:], strict=True):
        if np.linalg.norm(p - P[-1]) < 1e-6 and _rot_angle(Rs[-1], R) < 1e-6:
            continue
        P.append(p)
        Rs.append(R)
    seg_len = [float(np.linalg.norm(P[i + 1] - P[i])) for i in range(len(P) - 1)]
    # dense samples along the rounded polyline: (position, segment index, fraction in segment)
    samples: list[tuple[np.ndarray, int, float]] = []
    step = 0.004
    if not seg_len:
        samples = [(P[0], 0, 1.0)]
    for i, L in enumerate(seg_len):
        a, b = P[i], P[i + 1]
        if L < 1e-6:  # turn on the spot: orientation samples at the same point
            m = max(1, int(np.ceil(_rot_angle(Rs[i], Rs[i + 1]) / 0.05)))
            samples.extend((a, i, k / m) for k in range(0 if i == 0 else 1, m + 1))
            continue
        u = (b - a) / L
        r_in = 0.0
        if i > 0:
            r_in = min(corner, 0.45 * seg_len[i - 1], 0.45 * L)
        r_out = 0.0
        if i < len(seg_len) - 1:
            r_out = min(corner, 0.45 * L, 0.45 * seg_len[i + 1])
        # straight part of this segment
        s0, s1 = r_in, L - r_out
        n = max(1, int(np.ceil((s1 - s0) / step)))
        for k in range(n + (0 if r_out > 0 else 1)):
            s = s0 + (s1 - s0) * k / n
            samples.append((a + u * s, i, s / L))
        if r_out > 0:  # rounded corner into the next segment
            c = b
            u2 = (P[i + 2] - b) / seg_len[i + 1]
            p0, p2 = c - u * r_out, c + u2 * r_out
            m = max(2, int(np.ceil(2 * r_out / step)))
            for k in range(m):
                tt = k / m
                pos = (1 - tt) ** 2 * p0 + 2 * (1 - tt) * tt * c + tt**2 * p2
                # orientation: second half of the corner already belongs to the next segment
                if tt < 0.5:
                    samples.append((pos, i, (L - r_out * (1 - 2 * tt)) / L))
                else:
                    samples.append((pos, i + 1, (r_out * (2 * tt - 1)) / seg_len[i + 1]))
    if seg_len and len(samples) and np.linalg.norm(samples[-1][0] - P[-1]) > 1e-9:
        samples.append((P[-1], len(seg_len) - 1, 1.0))
    pos_s = np.array([s[0] for s in samples])
    rot_s = np.array([_slerp_mat(Rs[i], Rs[i + 1], min(max(f, 0.0), 1.0)) if seg_len else Rs[0] for _, i, f in samples])
    # path parameter: the tool's travel, plus for a turn on the spot its angle at the 2 rad/s used for T below (so
    # the turn takes time on the min-jerk profile instead of happening between two ticks)
    d_arc = np.linalg.norm(np.diff(pos_s, axis=0), axis=1) if len(pos_s) > 1 else np.zeros(0)
    for j in range(1, len(samples)):
        i = samples[j][1]
        if seg_len and seg_len[i] < 1e-6:
            d_arc[j - 1] += _rot_angle(rot_s[j - 1], rot_s[j]) * speed / 2.0
    arc = np.concatenate([[0.0], np.cumsum(d_arc)])
    # IK along the samples (each seeded with the previous solution)
    q_list: list[np.ndarray] = []
    for p, R in zip(pos_s, rot_s, strict=True):
        if not q_list and np.linalg.norm(p - pts[0]) < 1e-6 and _rot_angle(R, rots[0]) < 1e-6:
            # the start pose: keep the robot's own joints
            q_list.append(q.copy())
            continue
        q, err = robot.solve_ik(p, R, q)
        if err > 2e-3:
            raise PlanningError(f"IK failed at {np.round(p, 3)} (err {err:.4f})")
        q_list.append(q)
    qs = np.array(q_list)
    if len(qs) > 1 and np.max(np.abs(np.diff(qs, axis=0))) > 0.5:
        raise PlanningError("IK branch jump along path")
    if np.linalg.norm(qs[0] - q0) > 0.5:  # the first sample jumped to another IK branch
        raise PlanningError("IK branch jump at the start")
    L = float(arc[-1])
    ang = sum(_rot_angle(Rs[i], Rs[i + 1]) for i in range(len(Rs) - 1))
    T = max(0.3, 1.875 * L / speed, 1.875 * ang / 2.0)
    if len(qs) > 1 and L > 1e-6:
        # joint speed limit, checked where it matters: the joint speed at a sample is (path speed there) x
        # (dq/ds there), and the min-jerk path speed is 30 tau^2 (1 - tau)^2 L / T (slow near both ends).
        # (The old bound used the largest dq/ds anywhere times the PEAK path speed: far too slow when the
        # joints move fast only near the end of the path, e.g. reaching down to a far point.)
        dq_ds = np.max(np.abs(np.diff(qs, axis=0)), axis=1) / np.maximum(np.diff(arc), 1e-6)
        tau_t = np.linspace(0.0, 1.0, 2001)
        frac = (arc[:-1] + arc[1:]) / 2 / L
        tau = np.interp(frac, min_jerk(tau_t), tau_t)
        need = float(np.max(30 * tau**2 * (1 - tau) ** 2 * L * dq_ds)) / max_joint_speed
        T = max(T, need)
    elif len(qs) > 1:  # pure turn on the spot
        T = max(T, 1.875 * float(np.max(np.abs(qs[-1] - qs[0]))) / max_joint_speed)
    n = max(2, int(np.ceil(T / dt)))
    s_t = min_jerk(np.linspace(0, 1, n + 1))
    if L > 1e-6:
        target = s_t * L
        ik = np.clip(np.searchsorted(arc, target, side="right") - 1, 0, len(arc) - 2)
        a = ((target - arc[ik]) / np.maximum(arc[ik + 1] - arc[ik], 1e-12))[:, None]
    else:  # pure rotation: interpolate over the sample index
        target = s_t * (len(qs) - 1)
        ik = np.clip(target.astype(int), 0, max(len(qs) - 2, 0))
        a = (target - ik)[:, None]
    if len(qs) == 1:
        qt = np.repeat(qs, n + 1, axis=0)
        pt = np.repeat(pos_s, n + 1, axis=0)
        rt = np.repeat(rot_s, n + 1, axis=0)
    else:
        qt = (1 - a) * qs[ik] + a * qs[ik + 1]
        pt = (1 - a) * pos_s[ik] + a * pos_s[ik + 1]
        rt = np.where(a[:, :, None] < 0.5, rot_s[ik], rot_s[ik + 1])
    # The joint path is piecewise linear between IK samples (4 mm apart); where the arm turns fast
    # (a wrist rotation in a corner) that shows up as acceleration spikes. Smooth the joint samples
    # with a short moving average (keeps the start and the end exactly).
    if len(qt) > 9:
        k_w = 7
        pad = np.concatenate([np.repeat(qt[:1], k_w, 0), qt, np.repeat(qt[-1:], k_w, 0)])
        ker = np.ones(k_w) / k_w
        sm = np.stack([np.convolve(pad[:, j], ker, mode="same") for j in range(qt.shape[1])], axis=1)[k_w:-k_w]
        sm[0], sm[-1] = qt[0], qt[-1]
        qt = sm
    rem = L - s_t * L
    return JointTrajectory(dt, qt, pt, rt, rem)


def _rot_angle(R0, R1) -> float:
    c = (np.trace(np.asarray(R0).T @ np.asarray(R1)) - 1) / 2
    return float(np.arccos(np.clip(c, -1, 1)))


def _slerp_mat(R0, R1, s):
    R0, R1 = np.asarray(R0, float), np.asarray(R1, float)
    Rrel = R0.T @ R1
    ang = _rot_angle(np.eye(3), Rrel)
    if ang < 1e-9:
        return R0
    axis = np.array([Rrel[2, 1] - Rrel[1, 2], Rrel[0, 2] - Rrel[2, 0], Rrel[1, 0] - Rrel[0, 1]])
    nrm = np.linalg.norm(axis)
    if nrm < 1e-9:  # 180 degrees: pick an eigenvector
        w, v = np.linalg.eigh((Rrel + np.eye(3)) / 2)
        axis = v[:, -1]
    else:
        axis /= nrm
    K = np.array([[0, -axis[2], axis[1]], [axis[2], 0, -axis[0]], [-axis[1], axis[0], 0]])
    th = ang * s
    return R0 @ (np.eye(3) + np.sin(th) * K + (1 - np.cos(th)) * K @ K)


def tool_down(yaw: float = 0.0) -> np.ndarray:
    """Tool z pointing to the floor; yaw turns the finger axis about world z."""
    c, s = np.cos(yaw), np.sin(yaw)
    return np.array([[c, s, 0], [s, -c, 0], [0, 0, -1]], float)
