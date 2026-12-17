# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Learned policies as skills (extension point).

`Policy` is the minimal contract for a learned controller: observations in, actions
out, at a fixed rate. A locomotion policy (for example an ONNX walking
policy), a grasping policy or a VLA can implement it and run through
`PolicySkill`, so the task planner can mix scripted and learned skills.

Nothing in the demo uses this yet. It shows where such models plug in.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

import numpy as np
from restock.skills.base import Skill, SkillContext, SkillGen, SkillResult


class Policy(ABC):
    #: control period in seconds (must be a multiple of the runtime control tick)
    period: float = 0.02

    def reset(self, ctx: SkillContext, goal: dict[str, Any]) -> None:  # noqa: B027 - optional hook
        """Called once before the first action."""

    @abstractmethod
    def observe(self, ctx: SkillContext) -> np.ndarray:
        """The observation the policy acts on."""

    @abstractmethod
    def act(self, obs: np.ndarray) -> np.ndarray:
        """The action for an observation."""

    @abstractmethod
    def apply(self, ctx: SkillContext, action: np.ndarray) -> None:
        """Write the action to the robot (joint targets, base velocity, ...)."""

    @abstractmethod
    def done(self, ctx: SkillContext) -> SkillResult | None:
        """Return a result when finished, else None."""


class PolicySkill(Skill):
    name = "policy"

    def __init__(self, policy: Policy, goal: dict[str, Any] | None = None, timeout: float = 30.0):
        self.policy, self.goal, self.timeout = policy, goal or {}, timeout

    def run(self, ctx: SkillContext) -> SkillGen:
        self.policy.reset(ctx, self.goal)
        every = max(1, int(round(self.policy.period / ctx.control_dt)))
        t, k = 0.0, 0
        while t < self.timeout:
            if k % every == 0:
                self.policy.apply(ctx, self.policy.act(self.policy.observe(ctx)))
            res = self.policy.done(ctx)
            if res is not None:
                return res
            yield
            t += ctx.control_dt
            k += 1
        return SkillResult(False, error="policy timeout")
