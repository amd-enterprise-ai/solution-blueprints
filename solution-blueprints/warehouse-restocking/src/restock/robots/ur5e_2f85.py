# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""UR5e arm + Robotiq 2F-85 parallel gripper (both from MuJoCo Menagerie)."""

from __future__ import annotations

import threading

import mujoco
import numpy as np
from restock.config import ASSETS
from restock.robots import register_robot
from restock.robots.base import EEPose, Robot

UR5E_XML = ASSETS / "menagerie" / "universal_robots_ur5e" / "ur5e.xml"
GRIPPER_XML = ASSETS / "menagerie" / "robotiq_2f85" / "2f85.xml"
PREFIX = "r0_"  # default name prefix; each station uses its own (r0_, r1_, ...)
ARM_JOINTS = [
    "shoulder_pan_joint",
    "shoulder_lift_joint",
    "elbow_joint",
    "wrist_1_joint",
    "wrist_2_joint",
    "wrist_3_joint",
]
ARM_ACTUATORS = ["shoulder_pan", "shoulder_lift", "elbow", "wrist_1", "wrist_2", "wrist_3"]
# A comfortable "elbow up, tool down" posture used as IK seed and null-space target.
HOME_Q = np.array([0.0, -1.9, 1.9, -1.571, -1.571, 0.0])
GRIP_OPEN, GRIP_CLOSED = 0.0, 255.0
# Silicone pads: the real 2F-85 fingertips are soft silicone that deforms into a contact AREA. A rigid box
# pad touches a fruit in one point, and a round fruit then rolls between the pads under sideways load
# (measured: up to 10 mm along the pads at 12 m/s^2). condim 6 adds rolling friction to the torsional
# friction: the contact patch resists rolling and spinning. Tuned on oranges under a 2 Hz sideways shake
# of 2-12 m/s^2: worst slide along the pads 10.4 -> 3.1 mm, all 8 survived 12 m/s^2 (was 7/8); apple and
# mango unchanged (their shape already stops rolling); more rolling friction (0.05) or a softer pad
# (solref 0.01) made it worse. No measurable cost in computing time.
PAD_CONDIM = 6
PAD_TORSIONAL_FRICTION = 0.1  # m; contact patch radius scale for the spin friction of the pads
PAD_ROLLING_FRICTION = 0.02  # m; resistance of the patch to a fruit rolling along the pad


@register_robot("ur5e_2f85")
class UR5e2F85(Robot):
    capabilities = frozenset({"arm", "gripper"})

    @classmethod
    def add_to_spec(cls, spec: mujoco.MjSpec, cfg, prefix: str = PREFIX, base_y: float = 0.0) -> str:
        arm = mujoco.MjSpec.from_file(str(UR5E_XML))
        grip = mujoco.MjSpec.from_file(str(GRIPPER_XML))
        # remove the arm's own light so the scene lighting stays under our control
        for light in list(arm.worldbody.lights):
            arm.delete(light)
        for sp in (arm, grip):  # match the parent options, avoids attach-conflict warnings
            sp.option.impratio = spec.option.impratio
            sp.option.cone = spec.option.cone
            sp.option.integrator = spec.option.integrator
        # Pads win contact-parameter selection against fruit (priority 2 > 1): stiff, grippy grasp.
        # Silicone pad model (see PAD_CONDIM): torsional friction stops the fruit spinning around the
        # axis between the pads (with condim 3 a held fruit turned up to 180 deg); rolling friction
        # stops a round fruit rolling along the pad faces.
        for pad in ("right_pad1", "right_pad2", "left_pad1", "left_pad2"):
            g = grip.geom(pad)
            g.priority = 2
            g.condim = PAD_CONDIM
            g.friction = [g.friction[0], PAD_TORSIONAL_FRICTION, PAD_ROLLING_FRICTION]
        arm.site("attachment_site").attach_body(grip.body("base_mount"), "g_", "")
        # Menagerie base has quat (0 0 0 -1); turn it so shoulder_pan = 0 reaches toward +x.
        base = [cfg.base[0], cfg.base[1] + base_y, cfg.base[2]]
        frame = spec.worldbody.add_frame(pos=base, quat=[0, 0, 0, 1])
        frame.attach_body(arm.body("base"), prefix, "")
        # The controller compensates gravity (like a real UR controller does). This must be set
        # in the spec: MuJoCo skips gravity compensation if no body had it at compile time.
        for b in spec.bodies:
            if b.name.startswith(prefix):
                b.gravcomp = 1.0
        return prefix

    def __init__(self, prefix: str = PREFIX) -> None:
        super().__init__(prefix)
        self.m: mujoco.MjModel | None = None

    def bind(self, model: mujoco.MjModel, data: mujoco.MjData) -> None:
        self.m, self.d = model, data
        P, GP = self.prefix, self.prefix + "g_"
        self.jids = [model.joint(P + j).id for j in ARM_JOINTS]
        self.qadr = np.array([model.jnt_qposadr[j] for j in self.jids])
        self.dadr = np.array([model.jnt_dofadr[j] for j in self.jids])
        self.aids = np.array([model.actuator(P + a).id for a in ARM_ACTUATORS])
        self.grip_aid = model.actuator(GP + "fingers_actuator").id
        self.site = model.site(GP + "pinch").id
        self.base_pos = model.body(P + "base").pos.copy()
        self.lo = model.jnt_range[self.jids, 0].copy()
        self.hi = model.jnt_range[self.jids, 1].copy()
        self.drv_q = model.jnt_qposadr[model.joint(GP + "right_driver_joint").id]
        self.pad_bodies = {
            model.body(GP + n).id
            for n in (
                "right_pad",
                "left_pad",
                "right_follower",
                "left_follower",
                "right_silicone_pad",
                "left_silicone_pad",
            )
        }
        # private IK data per thread, so the simulation state is never touched and grasp predictions
        # can solve IK in parallel threads
        self._tls = threading.local()

    # ---- state / commands ---------------------------------------------------------
    @property
    def arm_qpos(self) -> np.ndarray:
        return self.d.qpos[self.qadr].copy()

    #: The UR5e actuators are position servos u = kp (q_cmd - q) - kv qdot with kv / kp = 0.2 s: a
    #: moving target is followed with a lag of 0.2 s x velocity. Adding that term to the command
    #: (velocity feedforward) makes the joints track a moving target without lag.
    FF_GAIN = 0.2

    def set_arm_target(self, q: np.ndarray, qdot: np.ndarray | None = None) -> None:
        """Joint position target; with `qdot` (the target's velocity) the servo lag is cancelled."""
        if qdot is None:
            self.d.ctrl[self.aids] = q
        else:
            self.d.ctrl[self.aids] = np.asarray(q) + self.FF_GAIN * np.asarray(qdot)

    def reset_to(self, q: np.ndarray) -> None:
        self.d.qpos[self.qadr] = q
        self.d.qvel[self.dadr] = 0
        self.d.ctrl[self.aids] = q
        self.d.ctrl[self.grip_aid] = GRIP_OPEN

    def ee_pose(self) -> EEPose:
        return EEPose(self.d.site_xpos[self.site].copy(), self.d.site_xmat[self.site].reshape(3, 3).copy())

    def set_gripper(self, closed: bool) -> None:
        self.d.ctrl[self.grip_aid] = GRIP_CLOSED if closed else GRIP_OPEN

    #: measured: actuator command -> distance between the pad centres (m), free (nothing in between)
    _GRIP_CMD = np.array([0, 20, 40, 60, 80, 100, 120, 140, 160, 180, 200, 230, 255], float)
    _GRIP_GAP = np.array([93.2, 87.4, 81.3, 75.0, 68.5, 61.8, 54.9, 47.9, 40.7, 33.5, 26.2, 15.1, 8.8]) / 1000

    def gripper_cmd_for(self, pad_distance: float) -> float:
        """Actuator command that opens the pads to `pad_distance` (m, between the pad centres)."""
        return float(np.interp(-pad_distance, -self._GRIP_GAP, self._GRIP_CMD))

    def open_gripper_to(self, pad_distance: float) -> None:
        """Open only as far as needed (not fully): the fingers then need less room next to the fruit."""
        self.d.ctrl[self.grip_aid] = self.gripper_cmd_for(pad_distance)

    def gripper_opening(self) -> float:
        return float(np.clip(self.d.qpos[self.drv_q] / 0.8, 0, 1))

    def touching(self, body_id: int) -> bool:
        m, d = self.m, self.d
        assert m is not None, "bind() the robot to a model first"
        for i in range(d.ncon):
            c = d.contact[i]
            b1, b2 = m.geom_bodyid[c.geom1], m.geom_bodyid[c.geom2]
            if (b1 == body_id and b2 in self.pad_bodies) or (b2 == body_id and b1 in self.pad_bodies):
                return True
        return False

    # ---- kinematics ---------------------------------------------------------------
    @property
    def _ik(self) -> mujoco.MjData:
        t = self._tls
        if not hasattr(t, "d"):
            assert self.m is not None, "bind() the robot to a model first"
            t.d = mujoco.MjData(self.m)
            t.jac = np.zeros((6, self.m.nv))
        return t.d

    @property
    def _jac(self) -> np.ndarray:
        self._ik  # noqa: B018 - make sure the thread-local buffers exist
        return self._tls.jac

    def fk(self, q: np.ndarray) -> EEPose:
        d = self._ik
        d.qpos[self.qadr] = q
        mujoco.mj_kinematics(self.m, d)
        return EEPose(d.site_xpos[self.site].copy(), d.site_xmat[self.site].reshape(3, 3).copy())

    def solve_ik(self, pos, mat, q_init, iters: int = 60, tol: float = 1e-4, null_gain: float = 0.02):
        """Damped least squares on the 6-D tool error, with a weak pull to HOME_Q."""
        m, d = self.m, self._ik
        q = np.array(q_init, dtype=float)
        target_quat = np.zeros(4)
        mujoco.mju_mat2Quat(target_quat, np.asarray(mat, dtype=float).reshape(9))
        cur_quat, neg, dq_quat, err = np.zeros(4), np.zeros(4), np.zeros(4), np.zeros(6)
        jacp, jacr = self._jac[:3], self._jac[3:]
        lam = 1e-3
        for _ in range(iters):
            d.qpos[self.qadr] = q
            mujoco.mj_kinematics(m, d)
            mujoco.mj_comPos(m, d)
            err[:3] = pos - d.site_xpos[self.site]
            mujoco.mju_mat2Quat(cur_quat, d.site_xmat[self.site])
            mujoco.mju_negQuat(neg, cur_quat)
            mujoco.mju_mulQuat(dq_quat, target_quat, neg)
            mujoco.mju_quat2Vel(err[3:], dq_quat, 1.0)
            if np.linalg.norm(err[:3]) < tol and np.linalg.norm(err[3:]) < 10 * tol:
                break
            mujoco.mj_jacSite(m, d, jacp, jacr, self.site)
            J = self._jac[:, self.dadr]
            JJt = J @ J.T + lam * np.eye(6)
            dq = J.T @ np.linalg.solve(JJt, err)
            # null-space posture term
            N = np.eye(6) - J.T @ np.linalg.solve(JJt, J)
            dq += N @ (null_gain * (HOME_Q - q))
            n = np.linalg.norm(dq)
            if n > 0.3:
                dq *= 0.3 / n
            q = np.clip(q + dq, self.lo, self.hi)
        return q, float(np.linalg.norm(err[:3]) + 0.1 * np.linalg.norm(err[3:]))
