# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Embodiment interface.

Skills only talk to a robot through this interface. A stationary arm, a mobile
manipulator (AMR + arm) or a humanoid can implement it. Capabilities that some
embodiments do not have (for example `base_move` for a fixed arm) raise
`NotImplementedError` and the task planner does not schedule skills that need them.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

import mujoco
import numpy as np


@dataclass
class EEPose:
    pos: np.ndarray  # (3,)
    mat: np.ndarray  # (3, 3) rotation, columns = frame axes in world


class Robot(ABC):
    kind: str = "abstract"
    #: capability flags the planner can check, e.g. {"arm", "gripper", "mobile_base", "legs"}
    capabilities: frozenset[str] = frozenset()

    # ---- scene construction -------------------------------------------------------
    @classmethod
    @abstractmethod
    def add_to_spec(cls, spec: mujoco.MjSpec, cfg, prefix: str, base_y: float = 0.0) -> str:
        """Add bodies/actuators to the spec with all names prefixed by `prefix` (several robots can
        share a scene). The robot base is shifted by `base_y` along the conveyor. Returns the prefix."""

    # ---- runtime ------------------------------------------------------------------
    def __init__(self, prefix: str) -> None:
        self.prefix = prefix

    @abstractmethod
    def bind(self, model: mujoco.MjModel, data: mujoco.MjData) -> None:
        """Look up ids in the compiled model."""

    @property
    @abstractmethod
    def arm_qpos(self) -> np.ndarray:
        """Current arm joint positions."""

    @abstractmethod
    def set_arm_target(self, q: np.ndarray) -> None:
        """Joint-space position target for the arm (sent to the actuators)."""

    @abstractmethod
    def ee_pose(self) -> EEPose:
        """Current pose of the tool point (between the gripper pads)."""

    @abstractmethod
    def solve_ik(self, pos: np.ndarray, mat: np.ndarray, q_init: np.ndarray) -> tuple[np.ndarray, float]:
        """Inverse kinematics for the tool point. Returns (q, residual error)."""

    @abstractmethod
    def set_gripper(self, closed: bool) -> None:
        """Command the gripper open or closed."""

    @abstractmethod
    def gripper_opening(self) -> float:
        """0 = fully open, 1 = fully closed."""

    @abstractmethod
    def touching(self, body_id: int) -> bool:
        """True if any gripper finger touches the given body."""

    # Optional capabilities (mobile base, legs). Override when supported.
    def base_move(self, target_xy_yaw: np.ndarray) -> None:  # pragma: no cover - interface
        raise NotImplementedError(f"{self.kind} has no mobile base")
