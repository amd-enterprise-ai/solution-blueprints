# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Simulation runtime: physics stepping, conveyor, boxes and stock bookkeeping.

Inventory model: the shelves (trays) are the stock. Items in a box that leaves the screen are
delivered to the store and removed from the scene. Removed items go to a hidden supply pool;
`refill` puts pool items back onto free shelf slots (a new delivery from the supplier).
MuJoCo cannot delete bodies at run time, so "removed" means: hidden (geom group 5), no
collisions, gravity compensated and parked below the floor.
"""

from __future__ import annotations

import enum
import logging
import secrets
from collections.abc import Callable
from dataclasses import dataclass, field, replace

import mujoco
import numpy as np
from restock.config import SimConfig
from restock.robots import Robot, get_robot_class
from restock.world.scene import BRUISE_PATCHES, TRAY_THICKNESS, build_model, item_semi_axes

log = logging.getLogger("restock.world")

START_MODES = ("full", "random", "low")
POOL_POS = (0.0, 0.0, -5.0)  # removed items wait here, hidden and without collisions
HIDDEN_GROUP = 5  # geom group that the viewer and the renderer do not draw
LOST_Z = -0.3  # an item below this height fell off the table


class BoxState(enum.StrEnum):
    PARKED = "parked"  # waiting off screen
    MOVING = "moving"  # on the belt, driving to its next stop (or to the exit)
    AT_STATION = "at_station"  # stopped in front of a robot


@dataclass
class Box:
    name: str
    body: int
    qadr: int
    dadr: int
    state: BoxState = BoxState.PARKED
    y: float = 0.0
    v: float = 0.0
    request_id: str | None = None
    route: list[int] = field(default_factory=list)  # station indices still to visit, in belt order
    station: int | None = None  # station the box is stopped at
    released: bool = False  # the station is done with it (the box drives on)
    contents: list[str] = field(default_factory=list)

    @property
    def target_y(self) -> float | None:
        return None if not self.route else self._stop_y[self.route[0]]

    _stop_y: tuple[float, ...] = ()


class Conveyor:
    """Moves boxes kinematically along the belt (world +y).

    A box is sent with a route (the stations it must stop at). It stops at each of them until that
    station releases it, then drives on, and leaves the screen after the last stop. Boxes keep a
    minimum gap: a box behind a stopped box waits.
    """

    def __init__(self, world: World):
        self.w = world
        self.cfg = world.cfg.scene.conveyor
        self.stop_y = tuple(s.y for s in world.cfg.scene.stations)
        m = world.model
        self.boxes: list[Box] = []
        for b, j in zip(world.handles.box_bodies, world.handles.box_joints, strict=True):
            jid = m.joint(j).id
            bx = Box(b, m.body(b).id, m.jnt_qposadr[jid], m.jnt_dofadr[jid])
            bx._stop_y = self.stop_y
            self.boxes.append(bx)
        for i, bx in enumerate(self.boxes):
            bx.y = self.park_y(i)
            self._apply(bx)

    def park_y(self, i: int = 0) -> float:
        return self.cfg.start_y - 0.6 - 0.6 * i

    # -- queries
    def box_at(self, station: int) -> Box | None:
        for b in self.boxes:
            if b.state == BoxState.AT_STATION and b.station == station and not b.released:
                return b
        return None

    @property
    def station_box(self) -> Box | None:
        """Box at the first station (single-station helper)."""
        return self.box_at(0)

    def box_for(self, request_id: str) -> Box | None:
        for b in self.boxes:
            if b.request_id == request_id and b.state != BoxState.PARKED:
                return b
        return None

    def on_belt(self) -> list[Box]:
        return sorted((b for b in self.boxes if b.state != BoxState.PARKED), key=lambda b: -b.y)

    # -- commands
    def send_box(self, request_id: str, route: list[int]) -> Box | None:
        """Put an empty box on the belt for a request; it stops at the stations in `route`."""
        if any(b.state != BoxState.PARKED and b.y < self.cfg.start_y + self.cfg.min_gap for b in self.boxes):
            return None  # the entry is still occupied
        for b in self.boxes:
            if b.state == BoxState.PARKED:
                b.y, b.v = self.cfg.start_y, 0.0
                b.state, b.station, b.released = BoxState.MOVING, None, False
                b.request_id, b.contents = request_id, []
                b.route = sorted(route, key=lambda i: self.stop_y[i])
                self.w.emit(
                    {
                        "type": "box_called",
                        "box_id": b.name,
                        "request_id": request_id,
                        "route": [self.w.stations[i].name for i in b.route],
                    }
                )
                return b
        return None

    def release(self, box: Box) -> None:
        """The station at which the box waits is done with it."""
        box.released = True

    # -- per physics step
    def pre_step(self, dt: float) -> None:
        belt = self.on_belt()  # downstream first
        ahead: Box | None = None
        for b in belt:
            if b.state == BoxState.AT_STATION and b.released:
                b.route.pop(0)
                b.state, b.station, b.released = BoxState.MOVING, None, False
            if b.state == BoxState.MOVING:
                self._advance(b, dt, ahead)
            ahead = b
        for b in self.boxes:
            self._apply(b)

    def _advance(self, b: Box, dt: float, ahead: Box | None) -> None:
        c = self.cfg
        goal = b.target_y if b.target_y is not None else c.exit_y + 1.0
        if ahead is not None:
            goal = min(goal, ahead.y - c.min_gap)
        remaining = goal - b.y
        stop_dist = b.v * b.v / (2 * c.accel)
        if remaining <= stop_dist + 1e-4:
            b.v = max(0.0, b.v - c.accel * dt)
            if remaining <= 1e-4:
                b.v = 0.0
        else:
            b.v = min(c.speed, b.v + c.accel * dt)
        b.y = min(b.y + b.v * dt, max(goal, b.y))
        if b.target_y is not None and abs(b.y - b.target_y) < 1e-4 and b.v <= 1e-6:
            b.y, b.v, b.state, b.station = b.target_y, 0.0, BoxState.AT_STATION, b.route[0]
            self.w.emit(
                {
                    "type": "box_arrived",
                    "box_id": b.name,
                    "request_id": b.request_id,
                    "station": self.w.stations[b.station].name,
                }
            )
        elif b.target_y is None and b.y >= c.exit_y:
            self.w.on_box_exited(b)

    def _apply(self, b: Box) -> None:
        d = self.w.data
        d.qpos[b.qadr] = b.y
        d.qvel[b.dadr] = b.v

    def pre_step_data(self, d, dt: float) -> None:
        """For predictions in a copy of the state: hold every box where it is (a station only
        predicts its own grasp, which never touches a moving box)."""
        for b in self.boxes:
            d.qpos[b.qadr] = d.qpos[b.qadr]
            d.qvel[b.dadr] = 0.0


@dataclass
class Shake:
    """A smooth, known crate motion (two sines with a raised-cosine envelope)."""

    t0: float
    duration: float
    amp: np.ndarray
    freq: np.ndarray

    def at(self, t: float) -> tuple[np.ndarray, np.ndarray]:
        s = t - self.t0
        if s <= 0 or s >= self.duration:
            return np.zeros(2), np.zeros(2)
        ramp = 0.6
        env = 1.0
        denv = 0.0
        if s < ramp:
            env, denv = 0.5 - 0.5 * np.cos(np.pi * s / ramp), 0.5 * np.pi / ramp * np.sin(np.pi * s / ramp)
        elif s > self.duration - ramp:
            u = self.duration - s
            env, denv = 0.5 - 0.5 * np.cos(np.pi * u / ramp), -0.5 * np.pi / ramp * np.sin(np.pi * u / ramp)
        ph = np.array([0.0, np.pi / 3])
        w = 2 * np.pi * self.freq
        base = self.amp * np.sin(w * s + ph)
        dbase = self.amp * w * np.cos(w * s + ph)
        return env * base, env * dbase + denv * base

    def active(self, t: float) -> bool:
        return 0 < t - self.t0 < self.duration


def resolve_seed(seed: int | None, start: str) -> int | None:
    """The seed of the start: -1 draws a new one; a random start without a seed uses 0 (reproducible)."""
    if seed == -1:
        return secrets.randbelow(2**31)
    if seed is None and start != "full":
        return 0
    return seed


def start_fill(tray, n: int, start: str, rng: np.random.Generator | None) -> int:
    """Items of a tray that start on the shelf (of `n`)."""
    if tray.fill is not None:
        return max(0, min(n, tray.fill))
    if start == "full" or rng is None:
        return n
    if start == "low":
        return int(rng.integers(round(n * 0.05), round(n * 0.3) + 1))
    return int(rng.integers(0, n + 1))


@dataclass
class Station:
    """One arm station: the robot, the item types on its shelves and the stop on the belt."""

    index: int
    name: str
    y: float
    robot: Robot
    items: list[str]
    home_q: np.ndarray
    cfg: object  # StationConfig


class World:
    """Owns model + data, the robot, the conveyor and the stock bookkeeping."""

    def __init__(self, cfg: SimConfig | None = None, emit=None):
        self.cfg = cfg or SimConfig()
        if self.cfg.scene.start not in START_MODES:
            raise ValueError(f"scene.start must be one of {START_MODES}, not {self.cfg.scene.start!r}")
        self.seed = resolve_seed(self.cfg.scene.seed, self.cfg.scene.start)
        if self.seed != self.cfg.scene.seed:  # build the layout from the seed actually used
            self.cfg = replace(self.cfg, scene=replace(self.cfg.scene, seed=self.seed))
        self.model, self.handles = build_model(self.cfg.scene)
        self.model.opt.timestep = self.cfg.timestep
        self.data = mujoco.MjData(self.model)
        self._emit = emit or (lambda ev: None)
        self.stations: list[Station] = []
        for i, (s, prefix) in enumerate(zip(self.cfg.scene.stations, self.handles.robot_prefixes, strict=True)):
            robot = get_robot_class(s.robot.kind)(prefix)
            robot.bind(self.model, self.data)
            from restock.robots.ur5e_2f85 import HOME_Q

            self.stations.append(Station(i, s.name, s.y, robot, s.items(), HOME_Q.copy(), s))
        self.station_of = self.cfg.scene.station_of()
        self.items = {it.name: it for it in self.cfg.scene.items}
        m = self.model
        self.item_body: dict[str, int] = {}
        self.item_type: dict[str, str] = {}
        self.item_qadr: dict[str, int] = {}
        self._stray_since: dict[str, float] = {}  # fruit outside its crate -> time it came to rest
        for typ, names in self.handles.item_bodies.items():
            for n in names:
                bid = m.body(n).id
                self.item_body[n] = bid
                self.item_type[n] = typ
                self.item_qadr[n] = m.jnt_qposadr[m.body_jntadr[bid]]
        self.reserved: set[str] = set()  # items a running skill has claimed
        self.removed: set[str] = set()  # delivered or lost items, hidden in the supply pool
        self.bruised: set[str] = set()  # ground truth: fruit with dark patches (World.set_bruised)
        self.rejected: set[str] = set()  # fruit the vision check called bruised: left in the crate, not sold
        self.crate_checked: dict[str, float] = {}  # item type -> sim time of the last vision check of its crate
        self.shipped_total: dict[str, int] = {k: 0 for k in self.items}
        self.lost_total: dict[str, int] = {k: 0 for k in self.items}
        # Set by the orchestrator: items promised to accepted orders but not yet picked (per type).
        self.reserved_counts: Callable[[], dict[str, int]] = lambda: {}
        # Set by the orchestrator: called when a box with a request leaves the screen.
        self.on_shipped: Callable[[str, str, dict[str, int]], None] | None = None
        self._item_geoms = {
            n: list(range(m.body_geomadr[b], m.body_geomadr[b] + m.body_geomnum[b])) for n, b in self.item_body.items()
        }
        self._geom_defaults = {
            g: (int(m.geom_group[g]), int(m.geom_contype[g]), int(m.geom_conaffinity[g]))
            for gs in self._item_geoms.values()
            for g in gs
        }
        self.conveyor = Conveyor(self)
        # crate shakers: each crate sits on two slide joints; `shake(...)` moves it kinematically
        self._crate_q: dict[str, tuple[int, int, int, int]] = {}
        for typ, fr in self.handles.crate_frames.items():
            jx, jy = m.joint(f"crate_{typ}_x").id, m.joint(f"crate_{typ}_y").id
            self._crate_q[typ] = (m.jnt_qposadr[jx], m.jnt_qposadr[jy], m.jnt_dofadr[jx], m.jnt_dofadr[jy])
            fr._d, fr._qx, fr._qy = self.data, m.jnt_qposadr[jx], m.jnt_qposadr[jy]
        self.shakers: dict[str, Shake] = {}
        self._next_lost_check = float("inf")  # enabled after the initial settle
        for st in self.stations:
            if hasattr(st.robot, "reset_to"):
                st.robot.reset_to(st.home_q)
        # initial shelf fill: the rest starts in the supply pool. Without a seed the last items go (a fixed
        # layout); with one, a random subset, so the gaps fall anywhere in the crate.
        rng = np.random.default_rng(self.seed) if self.seed is not None else None
        for _si, t in self.cfg.scene.world_trays():
            names = list(self.handles.item_bodies[t.item])
            keep = start_fill(t, len(names), self.cfg.scene.start, rng)
            if keep < len(names):
                gone = names[keep:] if rng is None else rng.choice(names, len(names) - keep, replace=False).tolist()
                for n in gone:
                    self._remove(n)
        if self.seed is not None:
            log.info("scene start %r with seed %d", self.cfg.scene.start, self.seed)
        self._bruise_geoms = {
            n: [
                g
                for k in range(BRUISE_PATCHES)
                if (g := mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_GEOM, f"{n}_bruise{k}")) >= 0
            ]
            for n in self.item_body
        }
        self._bruise_rng = np.random.default_rng((self.seed or 0) + 104729)
        mujoco.mj_forward(m, self.data)
        # each fruit is bruised by chance, so the crates differ: bruised_per_crate on average
        for n in sorted(self.item_body):
            if n not in self.removed:
                self.set_bruised(n, bool(self._bruise_rng.random() < self._bruise_share(self.item_type[n])))
        # let items settle into the tray slots (fruit in tilted crates needs longer to roll down)
        settle = 3.0 if any(t.is_crate and t.tilt > 0 for _s, t in self.cfg.scene.world_trays()) else 0.5
        for _ in range(int(settle / m.opt.timestep)):
            self.step_physics()
        self._next_lost_check = self.data.time + 1.0

    # -- events
    def emit(self, ev: dict) -> None:
        ev.setdefault("sim_time", round(self.data.time, 3))
        self._emit(ev)

    # -- stepping
    def step_physics(self, n: int = 1) -> None:
        dt = self.model.opt.timestep
        for _ in range(n):
            self.conveyor.pre_step(dt)
            self.drive_crates(self.data)
            mujoco.mj_step(self.model, self.data)
        if self.data.time >= self._next_lost_check:
            self._next_lost_check = self.data.time + 1.0
            self.sweep_lost()
            self.update_strays()

    @property
    def time(self) -> float:
        return float(self.data.time)

    # -- item queries (ground truth "perception"; a camera-based locator can replace this)
    def item_pos(self, name: str) -> np.ndarray:
        return self.data.xpos[self.item_body[name]].copy()

    # -- crate shaking (a known, smooth motion: predictions can reproduce it exactly)
    def shake(
        self, typ: str, amp=(0.02, 0.015), freq=(1.3, 1.7), duration: float = 6.0, start: float | None = None
    ) -> None:
        """Shake the crate of `typ` in its plane: x = ax sin(2 pi fx t), y = ay sin(2 pi fy t + pi/3),
        with smooth ramps in and out. The fruit rolls and collides; the robot must grasp while it moves."""
        t0 = self.data.time if start is None else start
        self.shakers[typ] = Shake(t0, duration, np.asarray(amp, float), np.asarray(freq, float))
        self.emit({"type": "shake", "item": typ, "duration": duration})

    def drive_crates(self, d) -> None:
        """Set every crate's slide joints: from its shake profile, or held at rest (works on any
        MjData: the real one or a prediction fork)."""
        for typ, (qx, qy, vx, vy) in self._crate_q.items():
            sh = self.shakers.get(typ)
            if sh is None:
                d.qpos[qx] = d.qpos[qy] = d.qvel[vx] = d.qvel[vy] = 0.0
                continue
            (x, y), (dx, dy) = sh.at(d.time)
            d.qpos[qx], d.qpos[qy], d.qvel[vx], d.qvel[vy] = x, y, dx, dy

    # single-station helpers (tests, tools)
    @property
    def robot(self) -> Robot:
        return self.stations[0].robot

    @property
    def home_q(self) -> np.ndarray:
        return self.stations[0].home_q

    def items_in_tray(self, typ: str) -> list[str]:
        out = []
        for _si, t in self.cfg.scene.world_trays():
            if t.item != typ:
                continue
            frame = self.handles.crate_frames.get(t.item)
            if frame is not None:
                for n in self.handles.item_bodies[typ]:
                    if n in self.removed:
                        continue
                    q = frame.to_local(self.item_pos(n))
                    if abs(q[0]) < frame.hx + 0.01 and abs(q[1]) < frame.hy + 0.01 and -0.01 < q[2] < frame.wall + 0.08:
                        out.append(n)
                continue
            cx, cy = t.center
            hx, hy = t.half_extent()
            for n in self.handles.item_bodies[typ]:
                p = self.item_pos(n)
                if (
                    abs(p[0] - cx) < hx + 0.01
                    and abs(p[1] - cy) < hy + 0.01
                    and p[2] < TRAY_THICKNESS + 0.1
                    and n not in self.removed
                ):
                    out.append(n)
        return out

    def crate_of(self, typ: str):
        """CrateFrame of the tilted crate that stocks `typ` (None for a flat grid tray)."""
        return self.handles.crate_frames.get(typ)

    def available(self, typ: str) -> list[str]:
        """Shelf items of a type that no running skill has claimed and the vision check did not reject."""
        return [n for n in self.items_in_tray(typ) if n not in self.reserved and n not in self.rejected]

    def _bruise_share(self, typ: str) -> float:
        """Chance that a fruit of `typ` is bruised: bruised_per_crate of its crate's capacity."""
        caps = [t.capacity for _s, t in self.cfg.scene.world_trays() if t.item == typ]
        return min(1.0, self.cfg.scene.bruised_per_crate / max(1, caps[0] if caps else 1))

    def set_bruised(self, name: str, on: bool) -> None:
        """Show or hide the dark patches of a fruit (visual only). New patches go on the side facing up, as the
        fruit lies now, so the cameras above the crates can see them."""
        if on:
            self._face_bruises_up(name)
        for g in self._bruise_geoms.get(name, []):
            self.model.geom_rgba[g, 3] = 1.0 if on else 0.0
        (self.bruised.add if on else self.bruised.discard)(name)

    def _face_bruises_up(self, name: str) -> None:
        """Move the patches of a fruit to its upper side: 20-50 degrees from the top, so they also sit beside a label
        drawn on the fruit's centre in a top-down photo."""
        gs = self._bruise_geoms.get(name, [])
        if not gs:
            return
        R = self.data.xmat[self.item_body[name]].reshape(3, 3)
        a = item_semi_axes(self.items[self.item_type[name]])
        for g in gs:
            tilt, az = self._bruise_rng.uniform(0.35, 0.9), self._bruise_rng.uniform(0, 2 * np.pi)
            local = R.T @ np.array([np.sin(tilt) * np.cos(az), np.sin(tilt) * np.sin(az), np.cos(tilt)])
            surface = local / np.sqrt(np.sum((local / a) ** 2))
            # a large sphere sunk almost entirely into the fruit: only a flat cap shows (as built in the scene)
            self.model.geom_pos[g] = surface - local * (self.model.geom_size[g, 0] - float(min(a)) * 0.08)

    def bruise_visible(self, name: str, min_up: float = 0.35) -> bool:
        """True if the fruit is bruised and one of its patches faces up (the fruit may have rolled since)."""
        if name not in self.bruised:
            return False
        c = self.data.xpos[self.item_body[name]]
        for g in self._bruise_geoms.get(name, []):
            v = self.data.geom_xpos[g] - c
            if v[2] > min_up * float(np.linalg.norm(v)):
                return True
        return False

    def free_stock(self, typ: str) -> int:
        """Items that a new order can still get: on the shelf, not claimed, not promised to an order."""
        return max(0, len(self.available(typ)) - self.reserved_counts().get(typ, 0))

    def stock(self) -> dict[str, dict[str, int]]:
        res = self.reserved_counts()
        out = {}
        for t in self.items:
            on_shelf = len(self.items_in_tray(t))
            out[t] = {
                "on_shelf": on_shelf,
                "reserved": res.get(t, 0),
                "available": self.free_stock(t),
                "shipped_total": self.shipped_total[t],
            }
            rejected = sum(1 for n in self.rejected if self.item_type[n] == t and n not in self.removed)
            if rejected:
                out[t]["rejected"] = rejected  # on the shelf, but called bruised by the vision check
            if self.lost_total[t]:
                out[t]["lost_total"] = self.lost_total[t]
        return out

    def box_contents(self, box: Box) -> list[str]:
        """Items whose centre is inside the box volume."""
        cfg = self.cfg.scene.box
        bp = self.data.xpos[box.body]
        out = []
        for n, bid in self.item_body.items():
            p = self.data.xpos[bid] - bp
            if (
                abs(p[0]) < cfg.inner[0] / 2 + 0.005
                and abs(p[1]) < cfg.inner[1] / 2 + 0.005
                and -0.01 < p[2] < cfg.inner[2] + 0.02
            ):
                out.append(n)
        return out

    def drop_slots(self, box: Box) -> list[np.ndarray]:
        """Release points inside the box (box frame offsets), 3 x 4 grid."""
        cfg = self.cfg.scene.box
        xs = np.linspace(-1, 1, 3) * (cfg.inner[0] / 2 - 0.065)
        ys = np.linspace(-1, 1, 4) * (cfg.inner[1] / 2 - 0.06)
        return [np.array([x, y]) for y in ys for x in xs][: cfg.capacity]

    # -- stock movements
    def _teleport(self, name: str, pos) -> None:
        a = self.item_qadr[name]
        self.data.qpos[a : a + 3] = pos
        self.data.qpos[a + 3 : a + 7] = [1, 0, 0, 0]
        dadr = self.model.jnt_dofadr[self.model.body_jntadr[self.item_body[name]]]
        self.data.qvel[dadr : dadr + 6] = 0

    def _remove(self, name: str) -> None:
        """Take an item out of the scene (it goes to the hidden supply pool)."""
        m = self.model
        for g in self._item_geoms[name]:
            m.geom_group[g] = HIDDEN_GROUP
            m.geom_contype[g] = 0
            m.geom_conaffinity[g] = 0
        m.body_gravcomp[self.item_body[name]] = 1.0
        self._teleport(name, POOL_POS)
        self.removed.add(name)
        self.reserved.discard(name)
        self._stray_since.pop(name, None)

    def _restore(self, name: str, pos) -> None:
        m = self.model
        for g in self._item_geoms[name]:
            m.geom_group[g], m.geom_contype[g], m.geom_conaffinity[g] = self._geom_defaults[g]
        m.body_gravcomp[self.item_body[name]] = 0.0
        self._teleport(name, pos)
        self.removed.discard(name)

    def on_box_exited(self, box: Box) -> None:
        """The box left the screen: its items are delivered to the store and leave the scene."""
        contents = self.box_contents(box)
        counts: dict[str, int] = {}
        for n in contents:
            counts[self.item_type[n]] = counts.get(self.item_type[n], 0) + 1
            self.shipped_total[self.item_type[n]] += 1
            self._remove(n)
        mujoco.mj_forward(self.model, self.data)
        box.state, box.v, box.route, box.station = BoxState.PARKED, 0.0, [], None
        box.y = self.conveyor.park_y(self.conveyor.boxes.index(box))
        rid, box.request_id = box.request_id, None
        self.emit({"type": "box_exited", "box_id": box.name, "request_id": rid, "contents": counts})
        if rid and self.on_shipped is not None:
            self.on_shipped(rid, box.name, counts)

    def refill(self, typ: str | None = None, count: int | None = None) -> dict[str, int]:
        """Supplier delivery: put pool items back on the shelves (as many as fit by default).

        Grid trays: into free slots. Crates (pile): dropped gently onto the pile, up to the capacity.
        """
        pool_before = set(self.removed)
        moved: dict[str, int] = {}
        discarded: dict[str, int] = {}
        trays = {t.item: t for _s, t in self.cfg.scene.world_trays()}
        for t, slots in self.handles.slot_positions.items():
            if typ and t != typ:
                continue
            # the delivery takes the rejected (bruised) fruit away; the crate is looked at again afterwards
            for n in [n for n in self.items_in_tray(t) if n in self.rejected and n not in self.reserved]:
                self._remove(n)
                pool_before.add(n)
                discarded[t] = discarded.get(t, 0) + 1
            self.crate_checked.pop(t, None)
            tray = trays[t]
            pool = sorted(n for n in self.removed if self.item_type[n] == t)
            if count is not None:
                pool = pool[:count]
            if tray.is_crate and tray.tilt == 0.0 and tray.trough == 0.0:
                # horizontal crate: one layer, into free spots checked with the real fruit shapes (the
                # fruit have moved since the start, so the start grid points are often partly covered)
                room = tray.capacity - len(self.items_in_tray(t))
                n_placed = len(self._layer_drop_points(t, pool[: max(room, 0)]))
                if n_placed:
                    moved[t] = moved.get(t, 0) + n_placed
                continue
            elif tray.layout == "pile":
                room = tray.capacity - len(self.items_in_tray(t))
                targets = self._pile_drop_points(tray, min(room, len(pool)))
            else:
                targets = self._free_slots(t, slots)
            for n, s in zip(pool, targets, strict=False):
                self._restore(n, [s[0], s[1], s[2] + 0.002])
                moved[t] = moved.get(t, 0) + 1
        # delivered fruit: bruised by chance, with the same share as at the start (positions first: the patches go
        # on the side that faces up)
        mujoco.mj_forward(self.model, self.data)
        for n in sorted(pool_before - self.removed):
            self.rejected.discard(n)
            self.set_bruised(n, bool(self._bruise_rng.random() < self._bruise_share(self.item_type[n])))
        mujoco.mj_forward(self.model, self.data)
        if moved or discarded:
            ev = {"type": "stock_refilled", "moved": moved, "stock": self.stock()}
            if discarded:
                ev["discarded"] = discarded
            self.emit(ev)
        return moved

    def _free_slots(self, t: str, slots) -> list:
        r = self.items[t].radius
        # A slot is free only if no item (of any type, also one in transit or one that rolled off
        # its slot) overlaps a fruit placed there: centre distance > sum of radii + 5 mm.
        others = [
            (self.item_pos(n), self.items[self.item_type[n]].radius) for n in self.item_body if n not in self.removed
        ]
        placed: list = []
        free = []
        for s in slots:
            c = np.array(s[:2])
            if all(np.linalg.norm(c - p[:2]) > r + ro + 0.005 for p, ro in others + placed):
                free.append(s)
                placed.append((np.array(s), r))
        return free

    def _layer_drop_points(self, t: str, pool: list[str], margin: float = 0.002) -> list[tuple[str, tuple, float]]:
        """Places for refilled fruit in a horizontal crate (one layer): (name, world point, yaw).

        Candidate points are ranked by free room (other fruit as circles of their smallest half width);
        each candidate is then checked with the real shapes: the fruit is put there (upright, at yaw 0
        or 90 deg) and the physics collision test must find no overlap with any fruit or the crate.
        """
        from restock.world.scene import item_semi_axes

        m, d = self.model, self.data
        f = self.handles.crate_frames[t]
        a = item_semi_axes(self.items[t])
        rmin = float(min(a[0], a[1]))
        others = [
            (f.to_local(self.item_pos(k)), float(min(item_semi_axes(self.items[self.item_type[k]])[:2])))
            for k in self.item_body
            if k not in self.removed
        ]
        # a fine grid (2.5 mm) plus the start positions: a gap left by a picked fruit is often only a few
        # mm wider than the fruit, so a coarse grid misses it
        xs = np.arange(-f.hx + rmin, f.hx - rmin + 1e-9, 0.0025)
        ys = np.arange(-f.hy + rmin, f.hy - rmin + 1e-9, 0.0025)
        gx, gy = (v.ravel() for v in np.meshgrid(xs, ys))
        start = np.array([f.to_local(np.asarray(s))[:2] for s in self.handles.slot_positions.get(t, [])]).reshape(-1, 2)
        gx, gy = np.r_[gx, start[:, 0]], np.r_[gy, start[:, 1]]
        wall0 = np.array([f.inner_clearance(x, y, float(a[2])) for x, y in zip(gx, gy, strict=True)]) - rmin
        out: list = []
        for name in pool:
            room = wall0.copy()
            for q, ro in others:
                room = np.minimum(room, np.hypot(gx - q[0], gy - q[1]) - rmin - ro)
            order = np.argsort(-room)
            placed = None
            self._restore(name, POOL_POS)
            tried: list = []
            for i in order:
                if room[i] < margin or len(tried) >= 150:
                    break
                if any(np.hypot(gx[i] - u, gy[i] - v) < 0.004 for u, v in tried):  # skip near-duplicates
                    continue
                tried.append((gx[i], gy[i]))
                p = f.to_world([gx[i], gy[i], float(a[2]) + 0.002])
                for yaw in np.radians([0, 90, 45, 135, 22.5, 67.5, 112.5, 157.5]):
                    self._teleport(name, p)
                    adr = self.item_qadr[name]
                    d.qpos[adr + 3 : adr + 7] = [np.cos(yaw / 2), 0, 0, np.sin(yaw / 2)]
                    mujoco.mj_forward(m, d)
                    if self._fits(name, margin):
                        placed = (p, yaw)
                        break
                if placed:
                    break
            if placed is None:
                # no gap in the layer (the neighbours rolled into it): put the fruit gently ON the pile,
                # at the lowest point well inside the low walls; it settles into the layer by itself
                top = self._on_pile_point(t, name)
                if top is None:
                    self._remove(name)
                    break
                self._teleport(name, top)
                mujoco.mj_forward(m, d)
                placed = (top, 0.0)
            out.append((name, tuple(placed[0]), placed[1]))
            others.append((f.to_local(placed[0]), rmin))
        return out

    def _on_pile_point(self, t: str, name: str):
        """World point on top of the pile (the lowest one at least 2 fruit widths inside the walls)."""
        from restock.world.scene import item_semi_axes

        f = self.handles.crate_frames[t]
        a = item_semi_axes(self.items[t])
        r = float(max(a))
        best = None
        others = [
            (f.to_local(self.item_pos(k)), float(max(item_semi_axes(self.items[self.item_type[k]]))))
            for k in self.item_body
            if k not in self.removed and k != name
        ]
        for x in np.linspace(-f.hx + 2 * r, f.hx - 2 * r, 9):
            for y in np.linspace(-f.hy + 2 * r, f.hy - 2 * r, 13):
                z = float(a[2]) + 0.002
                for q, ro in others:
                    dxy = np.hypot(x - q[0], y - q[1])
                    if dxy < r + ro:
                        z = max(z, q[2] + np.sqrt((r + ro) ** 2 - dxy**2) + 0.003)
                if best is None or z < best[0]:
                    best = (z, (x, y, z))
        return None if best is None else tuple(f.to_world(best[1]))

    def _fits(self, name: str, margin: float) -> bool:
        """True if the item touches nothing (other fruit, crate) closer than -margin/2 (physics test)."""
        m, d = self.model, self.data
        bid = self.item_body[name]
        for i in range(d.ncon):
            c = d.contact[i]
            if bid in (m.geom_bodyid[c.geom1], m.geom_bodyid[c.geom2]) and c.dist < margin / 2:
                other = m.geom_bodyid[c.geom2] if m.geom_bodyid[c.geom1] == bid else m.geom_bodyid[c.geom1]
                if other != 0 or c.dist < 0:  # the crate floor below is fine if not penetrating
                    return False
        return True

    def _pile_drop_points(self, tray, n: int) -> list:
        """Points in the crate where refilled fruit can be put without overlapping other fruit.

        The crate is filled in one layer from the back (the high back wall holds the fruit); the
        fruit then rolls to the front by itself. Fruit is placed in the lowest free spot first.
        If the layer is full, fruit goes on top, but only near the back wall (never above the
        low side walls or the front lip, where it could roll out).
        """
        if n <= 0:
            return []
        f = self.handles.crate_frames[tray.item]
        r = self.items[tray.item].radius
        others = [
            (f.to_local(self.item_pos(k)), self.items[self.item_type[k]].radius)
            for k in self.item_body
            if k not in self.removed
        ]
        rng = np.random.default_rng(int(self.data.time * 1000) + n)
        cands = []
        for _ in range(3000):
            x = rng.uniform(-f.hx + r + 0.004, f.hx - r - 0.004)
            y = rng.uniform(-f.hy + r + 0.004, f.hy - r - 0.004)
            cands.append((x, y))
        pts: list = []
        for _k in range(n):
            best = None
            for x, y in cands:
                z = f.floor(x) + r + 0.002
                for q, ro in others + [(np.array(p), r) for p in pts]:
                    dxy = np.hypot(x - q[0], y - q[1])
                    if dxy < r + ro + 0.002:
                        z = max(z, q[2] + np.sqrt(max((r + ro + 0.002) ** 2 - dxy**2, 0.0)) + 0.004)
                on_top = z > f.floor(x) + r + 0.01
                if on_top and y < f.hy - 4 * r:  # stacked fruit only at the back
                    continue
                if z - f.floor(x) > f.wall - r:  # never above the back wall
                    continue
                # lowest first, then nearest to the back wall
                key = (round(z - f.floor(x), 3), -y)
                if best is None or key < best[0]:
                    best = (key, (x, y, z))
            if best is None:
                break
            pts.append(best[1])
        return [tuple(f.to_world(p)) for p in pts]

    def lost_items(self) -> list[str]:
        """Items that fell off the table (not removed, not held)."""
        return [
            n
            for n in self.item_body
            if n not in self.removed and n not in self.reserved and self.item_pos(n)[2] < LOST_Z
        ]

    #: s a stray fruit must lie still before a robot fetches it (or it is written off)
    STRAY_STILL_S = 1.5

    def stray_items(self) -> list[str]:
        """Fruit that lie still outside their crate (on a table, the belt, another crate), not held, not
        in a box at a station, not on the floor, not being fetched. Robots put these back (`return_stray`)."""
        home = {n for t in self.items for n in self.items_in_tray(t)}
        return [
            n
            for n, t0 in self._stray_since.items()
            if self.data.time - t0 >= self.STRAY_STILL_S
            and n not in self.reserved
            and n not in home
            and n not in self.removed
        ]

    def update_strays(self) -> None:
        """Track fruit outside their crate: when each one came to rest (called once per second)."""
        in_boxes = {n for b in self.conveyor.boxes if b.state != BoxState.PARKED for n in self.box_contents(b)}
        home = {n for t in self.items for n in self.items_in_tray(t)}
        seen = set()
        for n, bid in self.item_body.items():
            if n in self.removed or n in self.reserved or n in home or n in in_boxes or self.item_pos(n)[2] < LOST_Z:
                continue
            adr = self.model.jnt_dofadr[self.model.body_jntadr[bid]]
            if np.linalg.norm(self.data.qvel[adr : adr + 3]) > 0.01:  # still moving
                self._stray_since.pop(n, None)
                continue
            seen.add(n)
            if n not in self._stray_since:
                self._stray_since[n] = self.data.time
                self.emit(
                    {
                        "type": "item_stray",
                        "item": self.item_type[n],
                        "name": n,
                        "pos": [round(float(v), 3) for v in self.item_pos(n)],
                    }
                )
        for n in list(self._stray_since):
            if n not in seen and n not in self.reserved:
                del self._stray_since[n]

    def write_off(self, name: str, reason: str) -> None:
        """A fruit that cannot be put back (out of reach, failed twice): it leaves the scene as lost."""
        self._stray_since.pop(name, None)
        self.reserved.discard(name)
        self.lost_total[self.item_type[name]] += 1
        self._remove(name)
        mujoco.mj_forward(self.model, self.data)
        self.emit({"type": "item_lost", "item": self.item_type[name], "reason": reason, "stock": self.stock()})

    def sweep_lost(self) -> None:
        """Remove items that fell to the floor, so they do not lie there for the rest of the demo."""
        lost = self.lost_items()
        for n in lost:
            self.lost_total[self.item_type[n]] += 1
            self._remove(n)
            self.emit({"type": "item_lost", "item": self.item_type[n], "stock": self.stock()})
        if lost:
            mujoco.mj_forward(self.model, self.data)
