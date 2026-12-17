# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Grasp geometry of the parallel gripper: finger reach and clearances, grasp frames and rankings.

Pure functions of the world state (any object with the `World` query API, also a forked copy). Used by the
skills, the planners and the grasp models, so it depends on neither of them.
"""

from __future__ import annotations

import numpy as np
from restock.motion import tool_down

TRANSIT_Z = 0.30  # tool height for transfers (clears tray rims, crates and the box walls)


FINGER_REACH = 0.047  # m, pad centre from the tool axis (2F-85 open)
FINGER_HALF_DEPTH = 0.010  # m, pad bottom below the fruit centre at grasp (4 mm tool offset + 4 mm pad + margin)
PAD_TOP = 0.033  # m, pad top above the tool point
FINGER_PAD_HALF = 0.011  # m, half width of a pad across the finger axis
MAX_GRASP_OFFSET = 0.012  # m, held fruit centre off the pad centre line: above this it is put back


# Collision outline of the open 2F-85 in the tool frame (measured from the model): the pads reach
# 12 mm below the tool point; the finger linkage (followers, couplers) spans +/- 0.104 m along the
# finger axis, +/- 0.041 m across it, and starts 0.033 m above the tool point.
HAND_REACH = 0.104
HAND_HALF_WIDTH = 0.041
HAND_BOTTOM = 0.033


def _axes(yaw: float):
    # the pads sit on the tool's y axis; tool_down(yaw) maps tool y to (sin yaw, -cos yaw)
    return np.array([np.sin(yaw), -np.cos(yaw), 0.0]), np.array([np.cos(yaw), np.sin(yaw), 0.0])


def nearest_symmetric(R_goal: np.ndarray, R_now: np.ndarray, up: np.ndarray) -> np.ndarray:
    """The parallel gripper is symmetric under a half turn about its approach axis: of the two
    equivalent grasp orientations, return the one closer to the current tool orientation (no
    needless half turn of the wrist)."""
    c, s = -1.0, 0.0  # rotation by pi about the tool z axis
    flip = R_goal @ np.array([[c, -s, 0], [s, c, 0], [0, 0, 1.0]])

    def ang(a, b):
        return np.arccos(np.clip((np.trace(a.T @ b) - 1) / 2, -1, 1))

    return flip if ang(flip, R_now) < ang(R_goal, R_now) else R_goal


def item_axes_world(w, name: str) -> tuple[np.ndarray, np.ndarray]:
    """Semi-axes (sorted long -> short in the horizontal plane) and the world directions of the
    item's body ellipsoid: returns (semi-axes a[3], R[3x3] columns = body axes in world)."""
    from restock.world.scene import item_semi_axes

    a = item_semi_axes(w.items[w.item_type[name]])
    R = w.data.xmat[w.item_body[name]].reshape(3, 3).copy() if hasattr(w, "data") else np.eye(3)
    return a, R


def width_across(w, name: str, yaw: float) -> float:
    """Half width (m) of the fruit between the pads for a grasp at `yaw`: the support distance of the
    ellipsoid along the finger axis (the pads close along it)."""
    a, R = item_axes_world(w, name)
    ax, _ac = _axes(yaw)
    v = R.T @ ax  # finger axis in the body frame
    return float(np.sqrt(np.sum((a * v) ** 2)))


def footprint_radius(w, name: str) -> float:
    """Largest horizontal half extent of the fruit (for clearance checks against neighbours)."""
    a, R = item_axes_world(w, name)
    best = 0.0
    for th in np.linspace(0, np.pi, 12, endpoint=False):
        v = R.T @ np.array([np.cos(th), np.sin(th), 0.0])
        best = max(best, float(np.sqrt(np.sum((a * v) ** 2))))
    return best


MAX_GRIP_HALF_WIDTH = 0.038  # m: the 2F-85 opens to 85 mm; keep ~4 mm per side for the approach

#: open the gripper only as far as needed: pad centre = fruit half width across the pads + half the pad
#: thickness (4 mm) + this margin. The fully open 2F-85 puts the pads 46.6 mm from the axis; a kiwi
#: (29 mm half width) needs 40 mm, so the finger needs 7 mm less room between the fruit and a wall.
PARTIAL_OPEN = True
GRIP_MARGIN = 0.007
#: m: grasps whose wall clearance (with its 4 mm safety margin) is down to -WALL_TOUCH are planned:
#: the pads may touch the fixed crate wall lightly (measured: 0.1-1 mm deep, all picks held)
WALL_TOUCH = 0.002


def grip_reach(w, name: str, yaw: float) -> float:
    """Distance (m) of each pad centre from the tool axis when the gripper approaches `name` at `yaw`."""
    if not PARTIAL_OPEN:
        return FINGER_REACH
    return float(min(FINGER_REACH, width_across(w, name, yaw) + 0.004 + GRIP_MARGIN))


def open_for(ctx, name: str, yaw: float) -> None:
    """Command the gripper open to the width this grasp needs (fully open if PARTIAL_OPEN is off)."""
    r = ctx.robot
    if PARTIAL_OPEN and hasattr(r, "open_gripper_to"):
        r.open_gripper_to(2 * grip_reach(ctx.world, name, yaw))
    else:
        r.set_gripper(False)


def grasp_frame(w, name: str, yaw: float) -> tuple[np.ndarray, np.ndarray]:
    """Tool orientation and approach direction (unit, pointing up out of the shelf).

    On a flat tray the tool points straight down. In a tilted crate the tool is perpendicular to
    the crate floor (yaw is then measured in the crate frame), so the grasp is the same as on a
    flat tray: both pads at the same height above the floor, closing at the fruit's widest part.
    """
    f = w.crate_of(w.item_type[name])
    if f is None:
        return tool_down(yaw), np.array([0.0, 0.0, 1.0])
    return f.R @ tool_down(yaw), f.R[:, 2].copy()


def wall_clearance(w, name: str, yaw: float) -> float:
    """Smallest distance (m) between the gripper and a crate wall for a grasp of `name` at `yaw`
    (negative = collision). Checks the pads (bottom to top) and the finger linkage above them.
    Everything is computed in the crate frame, where the grasp is perpendicular to the floor."""
    f = w.crate_of(w.item_type[name])
    if f is None:
        return 1.0  # flat tray: the low rim does not block the gripper
    c = f.to_local(w.item_pos(name))
    ax, ac = _axes(yaw)
    reach = grip_reach(w, name, yaw)
    probes = []
    for s in (-1, 1):
        for dz in (-FINGER_HALF_DEPTH, PAD_TOP):  # pad bottom and top (relative to the fruit centre)
            for k in (-1, 1):
                probes.append(c + s * reach * ax + k * FINGER_PAD_HALF * ac + [0, 0, dz])
        for along in (reach, HAND_REACH):  # linkage
            for k in (-1, 1):
                probes.append(c + s * along * ax + k * HAND_HALF_WIDTH * ac + [0, 0, HAND_BOTTOM])
    worst = 1.0
    if f.flare_y > 0:  # horizontal crate: four low walls with rounded corners, all leaning outward
        for lq in probes:
            if lq[2] < f.side + 0.004:
                worst = min(worst, f.inner_clearance(lq[0], lq[1], lq[2]))
        return float(worst) - 0.004
    for lq in probes:
        floor = f.floor(lq[0])
        if lq[2] < f.side + 0.004:  # side walls (flared: the crate is wider higher up)
            worst = min(worst, f.side_x(lq[2] - floor) - abs(lq[0]))
        if lq[1] > 0 and lq[2] < f.wall + 0.004:  # back wall
            worst = min(worst, f.hy - lq[1])
        if lq[1] < 0 and lq[2] < f.lip_top(lq[0]) + 0.004:  # front lip
            worst = min(worst, f.hy + lq[1])
        if lq[2] < floor - 0.002:  # pad below the V floor (sides of the trough rise)
            worst = min(worst, lq[2] - floor)
    return float(worst) - 0.004


def pad_clearances(w, name: str, yaw: float) -> list[float]:
    """Clearance (m) between each pad and the nearest other fruit (negative = the pad has to push it)."""
    f = w.crate_of(w.item_type[name])
    loc = (lambda v: f.to_local(v)) if f is not None else (lambda v: np.asarray(v, float))
    p = loc(w.item_pos(name))
    ax, ac = _axes(yaw)
    reach = grip_reach(w, name, yaw)
    out = []
    for s in (-1, 1):
        pad = p[:2] + s * reach * ax[:2]
        worst = 1.0
        for other, bid in w.item_body.items():
            if other == name or other in w.removed:
                continue
            q = w.data.xpos[bid]
            if (
                abs(q[0] - w.data.xpos[w.item_body[name]][0]) > 0.15
                or abs(q[1] - w.data.xpos[w.item_body[name]][1]) > 0.15
            ):
                continue
            q = loc(q)
            ro = footprint_radius(w, other)
            # distance from the other fruit centre to the pad rectangle (22 mm wide, 8 mm thick)
            dv = q[:2] - pad
            u = max(0.0, abs(float(dv @ ac[:2])) - FINGER_PAD_HALF)
            v = max(0.0, abs(float(dv @ ax[:2])) - 0.004)
            dz = max(0.0, (p[2] - FINGER_HALF_DEPTH) - q[2])
            worst = min(worst, float(np.sqrt(u * u + v * v + dz * dz)) - ro)
        out.append(worst)
    return out


def neighbour_clearance(w, name: str, yaw: float) -> float:
    return min(pad_clearances(w, name, yaw))


def is_covered(w, name: str) -> bool:
    """True if another fruit lies on top of `name` (it cannot be lifted out from above)."""
    p = w.item_pos(name)
    r = w.items[w.item_type[name]].radius
    for other, bid in w.item_body.items():
        if other == name or other in w.removed:
            continue
        q = w.data.xpos[bid]
        ro = w.items[w.item_type[other]].radius
        if q[2] > p[2] + 0.3 * r and np.hypot(q[0] - p[0], q[1] - p[1]) < 0.8 * (r + ro):
            return True
    return False


def height_in_shelf(w, name: str) -> float:
    """Height of the fruit centre above the shelf floor under it (crate frame for tilted crates)."""
    p = w.item_pos(name)
    f = w.crate_of(w.item_type[name])
    if f is None:
        return float(p[2])
    q = f.to_local(p)
    return float(q[2] - f.floor(q[0]))


def grasp_ease(w, name: str, yaw: float) -> float:
    """How easy a grasp is, in metres of free space: the smaller of the two pad clearances, with the
    whole pad volume checked against neighbours (negative = a pad must push a neighbour) and the
    gripper checked against the crate walls. Higher is easier."""
    return min(min(pad_clearances(w, name, yaw)), wall_clearance(w, name, yaw))


#: geometric mode: extra free-room minimum per fruit type (none needed so far; see GEO_MAX_WORST_VERT)
GEO_MIN_EASE: dict[str, float] = {}
#: geometric mode: per fruit type, the WORSE pad must also meet the fruit on its side (vertical part of the
#: surface normal at most this). Pear: 2428 labelled grasps (6 crates emptied, computed futures): with one
#: pad on the side but the other on the narrow top, pears tilted 25-60 deg slip (64-70 % success); with both
#: pads on the side 1211 of 1215 held (99.7 %, every crate 98.4-100 %). That allows 50 % of the candidates;
#: the old "free room >= 3 mm" rule allowed 18 %. Kiwi: 1949 labelled grasps (3 still crates + 1 shaking crate
#: at rest): the rule alone held 1390 of 1405 (98.9 %); the 15 slips had the worse pad at 0.36-0.96 on the
#: top. With the limit 0.35, 948 of 948 held (0 failures in every crate), 49 % of the candidates allowed.
GEO_MAX_WORST_VERT = {"pear": 0.4, "kiwi": 0.35}

#: m, height of a pad (the 2F-85 pad boxes are 2 x 9.4 mm high)
PAD_HEIGHT = 0.0188


def _ellipsoid_tops(
    xy: np.ndarray, centres: np.ndarray, mats: np.ndarray, axes: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """Highest z of each ellipsoid above each point (vertical lines through `xy`, shape (P, 2)), or -inf
    where the line misses it. Returns (P, E) heights and (P, E) vertical parts of the surface normal."""
    P, E = len(xy), len(centres)
    if E == 0:
        return np.full((P, 0), -np.inf), np.zeros((P, 0))
    # M = R diag(1/a^2) R^T for every ellipsoid
    Minv = np.einsum("eij,ej,ekj->eik", mats, 1.0 / axes**2, mats)
    dx = xy[:, None, 0] - centres[None, :, 0]
    dy = xy[:, None, 1] - centres[None, :, 1]
    a = Minv[None, :, 2, 2]
    b = 2 * (Minv[None, :, 2, 0] * dx + Minv[None, :, 2, 1] * dy)
    c = Minv[None, :, 0, 0] * dx * dx + 2 * Minv[None, :, 0, 1] * dx * dy + Minv[None, :, 1, 1] * dy * dy - 1.0
    disc = b * b - 4 * a * c
    hit = disc >= 0
    t = np.where(hit, (-b + np.sqrt(np.maximum(disc, 0))) / (2 * a), -np.inf)
    z = centres[None, :, 2] + t
    # surface normal at the top point: grad = 2 M d
    dv = np.stack([dx, dy, np.where(hit, t, 0.0)], axis=-1)
    g = np.einsum("eij,pej->pei", Minv, dv)
    vert = np.abs(g[..., 2]) / np.maximum(np.linalg.norm(g, axis=-1), 1e-12)
    return z, np.where(hit, vert, 0.0)


def finger_geometry(w, name: str, yaw: float) -> dict:
    """Exact, static grasp geometry from the simulation state (no simulation step).

    For each pad (at the opening this grasp uses): the highest obstacle under its footprint (other fruit
    as their collision ellipsoids, the crate floor and flared walls), so the lowest point the pad bottom
    can reach; then where the closing pad meets the target: the height of the contact above the target's
    centre and the vertical part of the target's surface normal there (0 = the pad presses on the side,
    the fruit is held; near 1 = the pad presses on the top dome, the fruit slips out when lifted).
    """
    from restock.world.scene import item_semi_axes

    typ = w.item_type[name]
    f = w.crate_of(typ)
    d = w.data
    p = w.item_pos(name)
    ax, ac = _axes(yaw)
    reach = grip_reach(w, name, yaw)
    # target ellipsoid: half width along the closing direction and the vertical half extent
    Rt = d.xmat[w.item_body[name]].reshape(3, 3)
    at = item_semi_axes(w.items[typ])
    M = Rt @ np.diag(1.0 / at**2) @ Rt.T
    # neighbours near the target
    names: list[str] = []
    c_list: list[np.ndarray] = []
    r_list: list[np.ndarray] = []
    a_list: list[np.ndarray] = []
    for k, bid in w.item_body.items():
        if k == name or k in w.removed:
            continue
        q = d.xpos[bid]
        if abs(q[0] - p[0]) > 0.16 or abs(q[1] - p[1]) > 0.16:
            continue
        names.append(k)
        c_list.append(q.copy())
        r_list.append(d.xmat[bid].reshape(3, 3).copy())
        a_list.append(item_semi_axes(w.items[w.item_type[k]]))
    cs, Rs, As = (np.array(v).reshape(-1, *s) for v, s in ((c_list, (3,)), (r_list, (3, 3)), (a_list, (3,))))
    floor = f.origin()[2] if f is not None else p[2] - at[2]
    nominal = p[2] - FINGER_HALF_DEPTH  # pad bottom at the planned grasp height
    out = {}
    for s, lab in ((-1, "a"), (1, "b")):
        pc = p[:2] + s * reach * ax[:2]
        pts = np.array(
            [pc + u * FINGER_PAD_HALF * ac[:2] + v * 0.004 * ax[:2] for u in (-1, -0.5, 0, 0.5, 1) for v in (-1, 0, 1)]
        )
        z, vert = _ellipsoid_tops(pts, cs, Rs, As)
        top = floor
        kind, slope = "floor", 1.0
        if z.size:
            i, j = np.unravel_index(int(np.argmax(z)), z.shape)
            if z[i, j] > top:
                top, kind, slope = float(z[i, j]), "fruit", float(vert[i, j])
        if f is not None:  # flared walls: the pad bottom stops where the wall reaches it
            fl = f.to_local
            for pt in pts:
                lq = fl(np.r_[pt, floor])
                if f.inner_clearance(lq[0], lq[1], 0.0) < 0:
                    lo, hi = 0.0, f.side
                    if f.inner_clearance(lq[0], lq[1], hi) < 0:
                        h = hi
                    else:
                        for _ in range(20):
                            mid = (lo + hi) / 2
                            lo, hi = (mid, hi) if f.inner_clearance(lq[0], lq[1], mid) < 0 else (lo, mid)
                        h = hi
                    if floor + h > top:
                        top, kind, slope = floor + h, "wall", 0.0
        bottom = max(nominal, top)
        # contact with the target: the pad spans [bottom, bottom + PAD_HEIGHT]; it meets the target where the
        # target is widest along the closing direction within that span (nearest the equator)
        h_c = float(np.clip(0.0, bottom - p[2], bottom + PAD_HEIGHT - p[2]))
        # the target's surface point at height h_c on the pad's side, and its normal
        dirv = np.r_[s * ax[:2], 0.0]
        # solve for r >= 0: (r dirv + h_c e_z)^T M (r dirv + h_c e_z) = 1
        e = np.array([0.0, 0.0, h_c])
        A_ = dirv @ M @ dirv
        B_ = 2 * dirv @ M @ e
        C_ = e @ M @ e - 1.0
        disc = B_ * B_ - 4 * A_ * C_
        if disc < 0:  # the pad span is above the fruit: no side contact at all
            v_c = 1.0
        else:
            rr = (-B_ + np.sqrt(disc)) / (2 * A_)
            g = M @ (rr * dirv + e)
            v_c = float(abs(g[2]) / max(np.linalg.norm(g), 1e-12))
        out[lab] = {"block_mm": (top - nominal) * 1000.0, "block_kind": kind, "block_slope": slope,
                    "contact_mm": h_c * 1000.0, "contact_vert": v_c}  # fmt: skip
    a, b = out["a"], out["b"]
    lo_, hi_ = sorted((a, b), key=lambda o: o["contact_vert"])
    return {
        "best_contact_vert": lo_["contact_vert"],  # the better pad: 0 = on the side
        "worst_contact_vert": hi_["contact_vert"],
        "best_contact_mm": lo_["contact_mm"],
        "worst_contact_mm": hi_["contact_mm"],
        "best_block_mm": lo_["block_mm"],  # how far above the planned depth that pad stops (0 = full depth)
        "worst_block_mm": hi_["block_mm"],
        "best_block_slope": lo_["block_slope"],
        "worst_block_slope": hi_["block_slope"],
        "worst_block_kind": hi_["block_kind"],
    }


def grasp_features(w, name: str, yaw: float) -> dict:
    """Numbers that describe one grasp candidate (for a learned grasp-success model): the free room for
    each pad, the wall clearance, the fruit width between the pads, how crowded the fruit is, and how it
    lies. All from the current state, no simulation."""
    typ = w.item_type[name]
    f = w.crate_of(typ)
    p = w.item_pos(name)
    q = f.to_local(p) if f is not None else p
    pads = sorted(pad_clearances(w, name, yaw))
    R = w.data.xmat[w.item_body[name]].reshape(3, 3)
    long_ax = R[:, int(np.argmax(item_semi_axes_of(w, name)))]
    ax, _ac = _axes(yaw)
    others = [w.item_pos(k) for k in w.item_body if k != name and k not in w.removed and w.item_type[k] == typ]
    dist = sorted(float(np.linalg.norm(o[:2] - p[:2])) for o in others) or [1.0]
    return {
        "typ": typ,
        "pad_min": pads[0],
        "pad_max": pads[-1],
        "wall": wall_clearance(w, name, yaw),
        "half_width": width_across(w, name, yaw),
        "covered": float(is_covered(w, name)),
        "z": float(q[2]),
        "edge": float(min(f.hx - abs(q[0]), f.hy - abs(q[1]))) if f is not None else 1.0,
        "n_near_8cm": float(sum(d < 0.08 for d in dist)),
        "nearest": dist[0],
        "long_up": float(abs(long_ax[2])),  # 0 = lying flat, 1 = standing on its end
        "long_vs_pads": float(abs(long_ax[:2] @ ax[:2])),  # 1 = the long axis points between the pads
        "shaking": float(any(sh.active(w.data.time) for sh in getattr(getattr(w, "w", w), "shakers", {}).values())),
        "yaw": float(yaw),
        **finger_geometry(w, name, yaw),
    }


def item_semi_axes_of(w, name: str) -> np.ndarray:
    from restock.world.scene import item_semi_axes

    return item_semi_axes(w.items[w.item_type[name]])


def rank_grasps(w, cands: list[str], tool_xy, per_fruit: int = 2) -> list[tuple[str, float]]:
    """All (fruit, yaw) grasp candidates, easiest first.

    Hard rules: the gripper clears the crate walls and the fruit is not covered by another fruit.
    Order: most free space for the tighter pad (`grasp_ease`, in 5 mm steps), then a short move.
    Each fruit contributes its `per_fruit` best yaws (so the predictor can also try a second angle).
    """
    yaws = np.radians(np.arange(-75, 91, 15))  # the pads are symmetric: -90..90 covers all directions
    scored = []
    for n in cands:
        if is_covered(w, n):
            continue
        opts = []
        for y in yaws:
            half = width_across(w, n, y)
            if half > MAX_GRIP_HALF_WIDTH:  # too wide between the pads (an elongated fruit along the fingers)
                continue
            wall = wall_clearance(w, n, y)
            if wall < -WALL_TOUCH:  # a light touch of the (fixed) crate wall is allowed; the future checks it
                continue
            # a wide fruit leaves less room: count the extra width against the free space
            r0 = w.items[w.item_type[n]].radius
            opts.append((min(min(pad_clearances(w, n, y)), wall) - max(0.0, half - r0), y))
        opts.sort(reverse=True)
        p = w.item_pos(n)
        dist = -float(np.linalg.norm(p[:2] - tool_xy))
        for ease, y in opts[:per_fruit]:
            scored.append((round(ease / 0.005), dist, ease, n, float(y)))
    scored.sort(reverse=True)
    return [(n, y) for *_, n, y in scored]


def best_grasp(w, cands: list[str], tool_xy) -> tuple[str, float] | None:
    """The easiest grasp without prediction (see `rank_grasps`)."""
    ranked = rank_grasps(w, cands, tool_xy)
    return ranked[0] if ranked else (cands[0], 0.0)


def hover_q(ctx, name: str, yaw: float, hover_height: float) -> np.ndarray | None:
    """Joint posture of the hover pose above `name` (tool down at `yaw`, `hover_height` above the crate
    floor). Solved from the station's home posture, so it is the same every time (the pipelined planner
    and the real arm agree on it). Of the two equivalent gripper orientations (half turn), the one
    nearer the home posture; the last wrist joint is kept inside (-pi, pi]."""
    w, r = ctx.world, ctx.robot
    p = w.item_pos(name)
    R, _up = grasp_frame(w, name, yaw)
    f = w.crate_of(w.item_type[name])
    hover = np.array([p[0], p[1], (f.origin()[2] if f is not None else 0.0) + hover_height])
    seed = np.asarray(ctx.station.home_q, float)
    best = None
    for Rg in (R, R @ np.diag([-1.0, -1.0, 1.0])):
        q, e = r.solve_ik(hover, Rg, seed, iters=150)
        if e > 1e-3:
            continue
        q = np.array(q, float)
        q[5] = (q[5] + np.pi) % (2 * np.pi) - np.pi
        key = float(np.linalg.norm(q - seed))
        if best is None or key < best[0]:
            best = (key, q)
    return None if best is None else best[1]


def free_spots(w, typ: str, n: int = 24, margin: float = 0.012) -> list[np.ndarray]:
    """Points on the crate floor (world xy) with the most free space around them: far from all fruit
    and from the walls. Best first. A full crate has none: then a push only helps if it separates
    fruits, which `PushPredictor` checks by computing the future of push + grasp."""
    f = w.crate_of(typ)
    if f is None:
        return []
    r = (
        max(footprint_radius(w, k) for k in w.item_body if w.item_type[k] == typ and k not in w.removed)
        if any(w.item_type[k] == typ and k not in w.removed for k in w.item_body)
        else w.items[typ].radius
    )
    pts = [w.item_pos(k) for k in w.item_body if k not in w.removed]
    cands = []
    for x in np.linspace(-f.hx + r + 0.03, f.hx - r - 0.03, 9):
        for y in np.linspace(-f.hy + r + 0.03, f.hy - r - 0.03, 13):
            q = f.to_world([x, y, r])
            clear = min((float(np.linalg.norm(q[:2] - p[:2])) for p in pts), default=1.0) - 2 * r
            wall = min(f.hx - abs(x), f.hy - abs(y)) - r
            cands.append((min(clear, wall), q[:2]))
    cands.sort(key=lambda c: -c[0])
    return [q for c, q in cands[:n] if c > margin]
