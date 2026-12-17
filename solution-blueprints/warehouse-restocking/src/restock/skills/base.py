# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Skills: reusable robot behaviours with a success / failure result.

A skill is a Python generator. The runtime calls `next()` once per control tick
(100 Hz by default) and the skill sets robot commands in between. This keeps the
simulation single-threaded and deterministic, and lets one loop run scripted
skills, learned policies (`PolicySkill`) or a mix of them.

New skills register with `@register_skill("name")`. The task planner calls skills by name,
so it does not need to know which robot or controller runs them.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable, Generator
from concurrent.futures import Future
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from restock.grasping.quick_model import QuickGraspModel
    from restock.motion import MotionPlanner
    from restock.world import World
    from restock.world.world import Station

SkillGen = Generator[None, None, "SkillResult"]


@dataclass
class SkillResult:
    ok: bool
    info: dict[str, Any] = field(default_factory=dict)
    error: str | None = None


class PlannerBackend(Protocol):
    """What the skills need from the planners (`restock.planning.Planners`). The planners run the skills in
    copies of the scene, so the skills get them through the context instead of importing them."""

    def snapshot(self, ctx: SkillContext) -> tuple[Any, SkillContext]:
        """A frozen copy of the scene: (world view, skill context of the copy)."""

    def submit(self, job, *args) -> Future:
        """Run a planner job in the background."""

    def choose_grasp(self, world, ctx: SkillContext, ranked: list[tuple[str, float]], k: int) -> tuple[Any, list]:
        """(best prediction, all predictions) of the best `k` ranked grasps."""

    def choose_push(self, world, ctx: SkillContext, fruits: list[str], k: int) -> Any:
        """(fruit, target, ease, mode) of a push whose future succeeds, or None."""

    def start_next(self, ctx: SkillContext, typ: str, taken: set[str], hover_height: float, k: int) -> Future:
        """Plan the next pick of `typ` in the background, from a copy of the scene taken now."""


@dataclass
class SkillContext:
    """What a skill may use. One context per station: `station` selects the robot and its shelves."""

    world: World
    planner: MotionPlanner
    control_dt: float
    control_every: int  # physics steps per tick
    # None selects the first station (in __post_init__), so after construction it is always a Station
    station: Station = None  # type: ignore[assignment]
    #: the runtime's planners (planned picks, pushes, the next pick in the background); None: rule-based only
    planners: PlannerBackend | None = None
    #: per-fruit quick-grasp limits learned from the planners' futures (one per runtime)
    quick_model: QuickGraspModel | None = None
    #: vision check before picking (set by the web app when a model is configured): item type -> Future of
    #: the names of the fruit in its crate that the model calls bruised. None: no check.
    inspect_crate: Callable[[str], Future] | None = None
    #: box QA at the last station before the box ships (set by the web app when a model is configured):
    #: (box, request ID, packed counts) -> Future that is done when the check is published. None: no check.
    inspect_box: Callable[[Any, str, dict[str, int]], Future] | None = None

    def __post_init__(self) -> None:
        if self.station is None:
            self.station = self.world.stations[0]

    @property
    def robot(self):
        return self.station.robot

    @property
    def rcfg(self):
        """Robot motion settings of this station (speeds, heights, retries)."""
        return self.station.cfg.robot

    def wait(self, seconds: float):
        for _ in range(max(1, int(round(seconds / self.control_dt)))):
            yield


class Skill(ABC):
    name: str = "skill"

    @abstractmethod
    def run(self, ctx: SkillContext) -> SkillGen:
        """Advance one control tick per `next()`; return the result."""


_SKILLS: dict[str, type[Skill]] = {}


def register_skill(name: str):
    def deco(cls):
        cls.name = name
        _SKILLS[name] = cls
        return cls

    return deco


def make_skill(name: str, **kwargs) -> Skill:
    return _SKILLS[name](**kwargs)


def skill_names() -> list[str]:
    return sorted(_SKILLS)
