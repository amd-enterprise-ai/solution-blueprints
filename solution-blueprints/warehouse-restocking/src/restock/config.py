# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Scene and simulation configuration.

All numbers that describe the layout live here, so a new layout (other robot, other
stock items, other station) is a config change and not a code change.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field, fields, is_dataclass, replace
from pathlib import Path
from typing import Any

ASSETS = Path(os.environ.get("RESTOCK_ASSETS") or Path(__file__).resolve().parents[2] / "assets")


@dataclass
class ItemSpec:
    """One product type that can be ordered."""

    name: str
    radius: float  # m, base radius of the body ellipsoid (see vscale / squash)
    mass: float  # kg
    rgba: tuple[float, float, float, float]
    squash: float = 1.0  # z scale of the body ellipsoid (apples are a bit flat)
    # Scale of the body ellipsoid (x, y, z) relative to `radius`; used for BOTH the look and the
    # collision shape. None = (1, 1, squash).
    vscale: tuple[float, float, float] | None = None
    stem: bool = False
    leaf: bool = True
    # Contact model (MuJoCo solref = [time constant, damping ratio]). Calibrated with
    # drop tests to a coefficient of restitution of about 0.3 (apple) / 0.25 (orange)
    # and 3-5 mm of compression at impact, like real fruit on cardboard.
    contact_timeconst: float = 0.012
    contact_damping: float = 0.35
    friction: float = 0.7  # sliding
    roll_friction: float = 0.003  # m; small, so the fruit rolls a little and stops
    com_offset: float = 0.004  # m; real fruit is not a perfect ball, so it rocks and stops


@dataclass
class TrayConfig:
    """Stock shelf of one product type, relative to the station's robot base.

    layout "grid": a flat tray with rows x cols slots (one fruit per slot).
    layout "pile": a tilted crate (gravity flow) with one V trough; fruit rolls to the front centre.
    layout "lanes": a tilted crate with parallel V lanes (gravity flow, like a supermarket shelf);
                    the robot picks the front fruit of a lane. This is the default.
    """

    item: str
    center: tuple[float, float]  # x, y relative to the station's robot base
    rows: int = 3
    cols: int = 4
    pitch: float = 0.11  # m between slot centres (grid)
    fill: int | None = None  # items on the shelf at start (None = all); the rest wait in the supply pool
    layout: str = "grid"  # "grid" | "pile"
    capacity: int = 36  # pile: number of fruits
    crate_size: tuple[float, float] = (0.40, 0.56)  # pile: inner x, y (m); 36 fruits -> about one layer
    crate_wall: float = 0.13  # pile: back wall height above the crate floor (m)
    crate_side: float = 0.06  # pile: side wall height (low, so the finger linkage passes over it)
    crate_lip: float = 0.025  # pile: front lip height above the floor on the robot side. 2.2 cm is the
    #                            lowest that stops a single fruit rolling down an empty crate; the pads
    #                            reach 1 cm above the floor in front of a fruit at the lip.
    # lanes: a gravity-flow crate with parallel lanes (like a supermarket shelf). Each lane has a
    # shallow V floor; the fruit rolls to the front of its lane. The gripper takes the front fruit
    # of a lane with the fingers across the lanes: the pads come down in the gap between lanes.
    lanes: int = 5
    lane_pitch: float = 0.092  # m between lane centres (pads 43..51 mm from the fruit centre + gap)
    lane_v: float = 15.0  # deg, slope of each lane's V floor (keeps the fruit in its lane)
    lane_margin: float = 0.042  # m from the outer lane centres to the side walls at the floor
    crate_corner: float = 0.10  # m, radius of the rounded inner corners (horizontal crates): a fruit can
    #                             not sit in a corner, and some gripper angle always clears the walls
    crate_flare: float = 35.0  # deg, side walls lean outward: the crate gets wider higher up, like the
    #                            gripper (pads 43..51 mm, linkage up to 74 mm from the fruit centre)
    tilt: float = 8.0  # pile: the crate is tilted toward the robot (deg), so fruit rolls to the front edge
    #                    (12 deg: a single fruit rolling down an empty crate jumps over the low lip)
    trough: float = 8.0  # pile: the crate floor forms a V toward the middle (deg), so fruit leaves the corners

    @property
    def is_crate(self) -> bool:
        return self.layout in ("pile", "lanes")

    @property
    def n_items(self) -> int:
        return self.capacity if self.is_crate else self.rows * self.cols

    def lane_centres(self) -> list[float]:
        """Local x of the lane centres (lanes layout)."""
        return [(i - (self.lanes - 1) / 2) * self.lane_pitch for i in range(self.lanes)]

    def half_extent(self) -> tuple[float, float]:
        """Half size of the shelf area in x, y (inner area plus margin)."""
        if self.layout == "lanes":
            return (self.lanes - 1) * self.lane_pitch / 2 + self.lane_margin, self.crate_size[1] / 2
        if self.layout == "pile":
            return self.crate_size[0] / 2, self.crate_size[1] / 2
        return (self.rows - 1) * self.pitch / 2 + 0.08, (self.cols - 1) * self.pitch / 2 + 0.08


@dataclass
class ConveyorConfig:
    x: float = 0.58  # belt centre line, relative to the robot bases (belt runs along world y)
    length: float = 8.4
    width: float = 0.42
    start_y: float = -3.7  # box spawn (off screen)
    exit_y: float = 3.7  # box leaves the screen here -> delivered
    speed: float = 0.6  # m/s
    accel: float = 0.6  # m/s^2
    min_gap: float = 0.6  # m between box centres (boxes queue behind a stopped box)


@dataclass
class BoxConfig:
    inner: tuple[float, float, float] = (0.28, 0.36, 0.13)  # x, y, z (m)
    wall: float = 0.008
    capacity: int = 12


@dataclass
class PickConfig:
    """How the pick skill chooses and checks its grasps (per station: `[scene.stations.robot.pick]`)."""

    #: "planned": every pick is planned (its future computed) and replayed; "hybrid": an easy fruit (per-fruit
    #: free-room limit) is grasped directly, only hard ones / failures use the planned pick; "geometric": the
    #: grasp is chosen by exact finger geometry (no simulation step), the planned pick only when no grasp
    #: passes or the grasp fails
    mode: str = "geometric"
    #: largest vertical part of the fruit's surface normal where the better pad touches it (geometric mode)
    geo_max_vert: float = 0.4
    #: direct grasps tried (each a different fruit / angle) before the planner takes over
    quick_attempts: int = 2
    #: after the rule: a direct grasp chosen by the learned model (only fruit types with a model file)
    use_model: bool = False
    model_attempts: int = 1
    #: m of free room for the tighter pad (and the walls) that makes a fruit "easy" in hybrid mode
    #: (measured: 0 of 62 quick grasps failed at >= 3 mm)
    quick_ease: float = 0.003
    #: use the per-fruit quick-grasp limit learned from the planner (grasping.quick_model); False: quick_ease
    learn_quick: bool = True
    #: every computed future in a still crate also teaches the quick-grasp model
    learn_from_futures: bool = True
    #: plan the next pick in the background while the current fruit is carried away (planning.pipeline)
    pipeline: bool = True
    #: m: a pipelined plan is used if the target fruit and its neighbours lie this close to their planned spots
    pipeline_tol: float = 0.003
    #: grasps planned (their futures computed) per assessment: the best `predict_k` by free finger space
    predict_k: int = 4
    #: m above the crate floor for the hover pose from which the futures start
    hover_height: float = 0.20
    #: plan / push / settle rounds before giving up
    max_rounds: int = 6
    #: s to wait for fruit to settle after a replan or a push
    settle_s: float = 0.4
    #: m: quick check while replaying a plan: largest distance between the fruit and its planned path
    replay_tolerance: float = 0.003
    #: a planned grasp may touch the (fixed) crate wall lightly
    allow_wall_contact: bool = True
    #: path of a JSON-lines file: every computed grasp future is logged there (features + outcome)
    grasp_log: str | None = None


@dataclass
class RobotConfig:
    kind: str = "ur5e_2f85"
    base: tuple[float, float, float] = (0.0, 0.0, 0.0)  # on top of the pedestal
    speed: float = 0.6  # m/s Cartesian cruise speed of the gripper
    approach_height: float = 0.14  # above the item before the vertical descent
    release_height: float = 0.07  # above the box rim
    max_retries: int = 2
    pick: PickConfig = field(default_factory=PickConfig)


@dataclass
class StationConfig:
    """One arm station along the conveyor: a robot and its shelves (one per side).

    The box stops at y = `y` in front of the robot. Tray centres are relative to the robot base.
    """

    name: str
    y: float
    trays: list[TrayConfig]
    robot: RobotConfig = field(default_factory=RobotConfig)

    def items(self) -> list[str]:
        return [t.item for t in self.trays]


def _crate(item: str, side: int) -> TrayConfig:
    """Horizontal crate with a flat floor and walls that lean outward (flare). The fruit lies spread
    out in one layer; the robot can pick any fruit (no gravity flow)."""
    return TrayConfig(
        item, (0.10, side * 0.55), layout="pile", capacity=36, trough=0.0, tilt=0.0, crate_lip=0.05, crate_side=0.05
    )


def _default_stations() -> list[StationConfig]:
    """Two stations, each with two tilted crates of 36 fruits (one on each side of the robot)."""
    return [
        # stations 2.0 m apart: the inner crates (orange, kiwi) are 0.9 m apart, their rims 0.27 m apart
        StationConfig("station_1", -1.0, [_crate("apple", -1), _crate("orange", 1)]),
        StationConfig("station_2", 1.0, [_crate("kiwi", -1), _crate("pear", 1)]),
    ]


def grid_stations() -> list[StationConfig]:
    """The earlier layout: flat 3 x 4 trays (12 fruits per shelf). Faster physics."""
    return [
        StationConfig("station_1", -0.85, [TrayConfig("apple", (0.12, -0.50)), TrayConfig("orange", (0.12, 0.50))]),
        StationConfig("station_2", 0.85, [TrayConfig("kiwi", (0.12, -0.50)), TrayConfig("pear", (0.12, 0.50))]),
    ]


@dataclass
class SceneConfig:
    table_height: float = 0.0  # tables, belt and robot base share this height (world z=0)
    items: list[ItemSpec] = field(
        default_factory=lambda: [
            ItemSpec("apple", 0.034, 0.17, (0.78, 0.08, 0.08, 1.0), squash=0.9, stem=True),
            ItemSpec(
                "orange",
                0.036,
                0.19,
                (1.0, 0.5, 0.05, 1.0),
                contact_timeconst=0.015,
                contact_damping=0.42,
                friction=0.8,
                roll_friction=0.004,
                com_offset=0.003,
                leaf=False,  # oranges are sold without leaves; a small calyx marks the stem end
            ),
            # Collision shape = visual shape (ellipsoid semi-axes = radius x vscale). Kiwi: 58 x 76 x 58 mm,
            # 140 g, brown skin. A smaller kiwi (52 mm) lies so low that at 6 of 108 wall and corner spots no
            # grasp clears the leaning crate wall; 58 mm has none (tested at every wall and corner spot).
            # Rolling friction 0.02 (others 0.003-0.004): a kiwi nudged by a push drifted 5-6 mm in the next 20 s
            # and the planned grasp after the push was aborted ("fruit off the plan"); with 0.02 it drifts < 1 mm.
            ItemSpec(
                "kiwi", 0.029, 0.14, (0.50, 0.36, 0.20, 1.0), vscale=(1.0, 1.31, 1.0), leaf=False, roll_friction=0.02
            ),
            ItemSpec("pear", 0.034, 0.18, (0.66, 0.78, 0.22, 1.0), vscale=(0.95, 0.95, 1.2), stem=True),
        ]
    )
    stations: list[StationConfig] = field(default_factory=_default_stations)
    conveyor: ConveyorConfig = field(default_factory=ConveyorConfig)
    box: BoxConfig = field(default_factory=BoxConfig)
    n_boxes: int = 4
    #: shelf stock at start: "full", "random" (each crate 0 to full) or "low" (each crate 5-30 % full).
    #: A tray's own `fill` overrides it.
    start: str = "full"
    #: None: the fixed layout. A number: a reproducible start (which fruit are missing, small layout jitter).
    #: -1: a new random start every time (the seed is logged so the start can be repeated).
    seed: int | None = None
    #: bruised fruit per crate on average (dark patches on the skin; visual only, the physics is the same). Each
    #: fruit, at the start and when refilled, is bruised by chance, so crates differ. 0: no bruised fruit.
    bruised_per_crate: int = 3

    def world_trays(self) -> list[tuple[int, TrayConfig]]:
        """(station index, tray with world-frame centre) for every tray."""
        out = []
        for i, s in enumerate(self.stations):
            for t in s.trays:
                out.append((i, replace(t, center=(t.center[0], t.center[1] + s.y))))
        return out

    def station_of(self) -> dict[str, int]:
        """Item type -> index of the station that stocks it."""
        out: dict[str, int] = {}
        for i, s in enumerate(self.stations):
            for t in s.items():
                if t in out and out[t] != i:
                    raise ValueError(f"item {t!r} is stocked at two stations")
                out[t] = i
        return out


@dataclass
class WebConfig:
    """Browser UI: live camera stream, order and stock controls, agent chat."""

    enabled: bool = True
    port: int = 8080
    camera: str = "demo"  # camera of the live stream at start
    stream_fps: float = 0.0  # 0 = auto: 20 when a GPU renders, 8 in software (Mesa llvmpipe on the CPU)
    stream_effects: str = "auto"  # shadows and reflections in the stream: auto (only when a GPU renders), on, off
    stream_size: tuple[int, int] = (800, 600)  # width, height of the scene view
    jpeg_quality: int = 75
    panel: bool = False  # draw the order / stock panel next to the scene in the stream


@dataclass
class AgentConfig:
    """Orchestrator agent on an OpenAI-compatible endpoint (an AIM). Env: LLM_BASE_URL, LLM_MODEL, LLM_API_KEY."""

    base_url: str = ""  # e.g. http://aim-service/v1; empty = agent and vision checks are off
    model: str = ""  # empty = the first model the endpoint lists
    temperature: float = 0.1
    max_steps: int = 8  # tool calls per user request
    max_tokens: int = 1024
    timeout_s: float = 180.0
    history_turns: int = 6  # earlier question / answer pairs kept as context


@dataclass
class PerceptionConfig:
    """Vision checks by the vision-language model on rendered camera images."""

    box_qa: bool = True  # inspect every box before it ships
    #: before picking from a crate, the model looks at it and the robots leave the fruit it calls bruised
    quality_check: bool = True
    quality_recheck_s: float = 60.0  # s (simulated) before a crate is looked at again; a refill resets it
    spill_check_interval_s: float = 0.0  # 0 = spill checks only on request
    image_size: tuple[int, int] = (768, 576)


@dataclass
class SimConfig:
    timestep: float = 0.002
    control_every: int = 5  # physics steps per control tick (100 Hz)
    realtime_factor: float = 1.0  # 0 = as fast as possible
    planning_threads: int = 0  # threads for grasp futures; 0 = the CPUs available to the process, minus one
    host: str = "0.0.0.0"
    port: int = 5555
    scene: SceneConfig = field(default_factory=SceneConfig)
    web: WebConfig = field(default_factory=WebConfig)
    agent: AgentConfig = field(default_factory=AgentConfig)
    perception: PerceptionConfig = field(default_factory=PerceptionConfig)


def _tray(d: dict[str, Any]) -> TrayConfig:
    d = {**d, "center": tuple(d["center"])}
    if "crate_size" in d:
        d["crate_size"] = tuple(d["crate_size"])
    return TrayConfig(**d)


def _merge(obj: Any, data: dict[str, Any]) -> Any:
    for f in fields(obj):
        if f.name not in data:
            continue
        cur, new = getattr(obj, f.name), data[f.name]
        if is_dataclass(cur) and isinstance(new, dict):
            _merge(cur, new)
        elif f.name == "items":
            setattr(
                obj,
                f.name,
                [
                    ItemSpec(
                        **{**d, "rgba": tuple(d["rgba"]), **({"vscale": tuple(d["vscale"])} if "vscale" in d else {})}
                    )
                    for d in new
                ],
            )
        elif f.name == "trays":
            setattr(obj, f.name, [_tray(d) for d in new])
        elif f.name == "stations":
            stations = []
            for d in new:
                d = dict(d)
                trays = [_tray(t) for t in d.pop("trays")]
                robot = _merge(RobotConfig(), d.pop("robot", {}))
                stations.append(StationConfig(trays=trays, robot=robot, **d))
            setattr(obj, f.name, stations)
        elif isinstance(cur, tuple):
            setattr(obj, f.name, tuple(new))
        else:
            setattr(obj, f.name, new)
    return obj


def load_config(path: str | Path | None = None) -> SimConfig:
    """Defaults, optionally overridden by a TOML file with the same structure."""
    cfg = SimConfig()
    if path:
        with open(path, "rb") as fh:
            _merge(cfg, tomllib.load(fh))
    cfg.agent.base_url = os.environ.get("LLM_BASE_URL", cfg.agent.base_url)
    cfg.agent.model = os.environ.get("LLM_MODEL", cfg.agent.model)
    return cfg
