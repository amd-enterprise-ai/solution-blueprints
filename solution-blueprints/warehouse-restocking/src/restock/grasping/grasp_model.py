# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Learned grasp-success model (numpy inference, no PyTorch): P(grasp holds) for a (fruit, yaw) candidate.

Extension point: no weights ship with this blueprint, so every fruit type uses the geometric rule and the
planner. To add a model, train it on point clouds of the target fruit, its neighbours and the crate in the grasp
frame + 11 geometry numbers (labels from computed grasp futures), save the weights as an .npz in `models/`, list
it in MODEL_FILES and set `use_model` in the station's pick config (`[...robot.pick]`). One candidate takes well under a millisecond on the CPU.

Network (PointNet-style): per point 4 -> 64 -> 128 -> 256 (GELU), max + mean pool, concat features,
LayerNorm, 523 -> 256 -> 64 -> 1 (GELU), sigmoid.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import numpy as np
from restock.grasping import geometry as geo

MODELS = Path(__file__).with_name("models")
#: fruit type -> model file (types without a model use the geometric rule)
MODEL_FILES: dict[str, str] = {}  # e.g. {"pear": "pear_grasp.npz"}

N_TARGET, N_SCENE, RADIUS = 128, 384, 0.12


def _gelu(x: np.ndarray) -> np.ndarray:
    """GELU, tanh form (numpy only; differs from the exact erf form by < 1e-3, checked against PyTorch)."""
    return 0.5 * x * (1.0 + np.tanh(0.7978845608028654 * (x + 0.044715 * x**3)))


class GraspModel:
    def __init__(self, path: Path):
        z = np.load(path)
        self.p = {k: z[k].astype(np.float32) for k in z.files if k not in ("threshold", "nf")}
        self.threshold = float(z["threshold"])

    def _lin(self, x, name):
        return x @ self.p[name + "_weight"].T + self.p[name + "_bias"]

    def prob(self, clouds: np.ndarray, feats: np.ndarray) -> np.ndarray:
        """clouds (B, 512, 4) in metres (grasp frame), feats (B, 11) raw -> P(holds), shape (B,)."""
        c = clouds.astype(np.float32).copy()
        c[..., :3] *= 20.0
        f = feats.astype(np.float32).copy()
        f[:, [0, 1, 2, 3, 4, 7, 8, 9, 10]] *= 50.0
        h = _gelu(self._lin(c, "pt_0"))
        h = _gelu(self._lin(h, "pt_2"))
        h = self._lin(h, "pt_4")
        x = np.concatenate([h.max(1), h.mean(1), f], 1)
        mu, var = x.mean(1, keepdims=True), x.var(1, keepdims=True)
        x = (x - mu) / np.sqrt(var + 1e-5) * self.p["head_0_weight"] + self.p["head_0_bias"]
        x = _gelu(self._lin(x, "head_1"))
        x = _gelu(self._lin(x, "head_4"))
        z = self._lin(x, "head_6")[:, 0]
        return 1.0 / (1.0 + np.exp(-z))


@lru_cache(maxsize=8)
def model_for(typ: str) -> GraspModel | None:
    fn = MODEL_FILES.get(typ)
    return GraspModel(MODELS / fn) if fn and (MODELS / fn).exists() else None


# ---- inputs: the point cloud and the 11 geometry features of a grasp candidate --------------------------


def _unit_sphere(n: int, rng: np.random.Generator) -> np.ndarray:
    v = rng.normal(size=(n, 3))
    return v / np.linalg.norm(v, axis=1, keepdims=True)


def candidate_cloud(w, name: str, yaw: float, seed: int = 0) -> np.ndarray:
    """(512, 4) points [x, y, z, is_target] in the grasp frame (x: closing direction, y: along the pads, z up).
    Fixed seed: the same scene always gives the same cloud, so the decision is stable."""
    from restock.world.scene import item_semi_axes

    rng = np.random.default_rng(seed)
    d = w.data
    typ = w.item_type[name]
    p = w.item_pos(name)
    ax, ac = geo._axes(yaw)
    G = np.array([ax, ac, [0.0, 0.0, 1.0]])
    pts, lab = [], []
    R = d.xmat[w.item_body[name]].reshape(3, 3)
    a = item_semi_axes(w.items[typ])
    pts.append((_unit_sphere(N_TARGET, rng) * a) @ R.T + p)
    lab.append(np.ones(N_TARGET))
    near = []
    for k, bid in w.item_body.items():
        if k == name or k in w.removed:
            continue
        q = d.xpos[bid]
        if np.hypot(q[0] - p[0], q[1] - p[1]) < RADIUS + 0.05:
            near.append((k, bid, q))
    f = w.crate_of(typ)
    n_crate = 64 if f is not None else 0
    n_nb = N_SCENE - n_crate
    if near:
        per = np.full(len(near), n_nb // len(near))
        per[: n_nb - per.sum()] += 1
        for (k, bid, q), m in zip(near, per, strict=True):
            Rk = d.xmat[bid].reshape(3, 3)
            ak = item_semi_axes(w.items[w.item_type[k]])
            pts.append((_unit_sphere(int(m), rng) * ak) @ Rk.T + q)
            lab.append(np.zeros(int(m)))
    else:
        n_crate = N_SCENE
    if f is not None and n_crate:
        q0 = f.to_local(p)
        u = rng.uniform(-RADIUS, RADIUS, size=(n_crate, 2)) + q0[:2]
        h = rng.uniform(0.0, f.side, size=n_crate)
        on_wall = rng.random(n_crate) < 0.5
        loc = np.zeros((n_crate, 3))
        for i in range(n_crate):
            x, y = u[i]
            if on_wall[i]:
                g = h[i] * np.tan(f.flare)
                ax_, ay_ = f.hx + g, f.hy + g
                if ax_ - abs(x) < ay_ - abs(y):
                    x = np.sign(x) * ax_
                else:
                    y = np.sign(y) * ay_
                loc[i] = [x, y, h[i]]
            else:
                loc[i] = [np.clip(x, -f.hx, f.hx), np.clip(y, -f.hy, f.hy), 0.0]
        pts.append(np.array([f.to_world(v) for v in loc]))
        lab.append(np.zeros(n_crate))
    P = np.concatenate(pts)
    L = np.concatenate(lab)
    out = np.concatenate([(P - p) @ G.T, L[:, None]], axis=1).astype(np.float32)
    n = N_TARGET + N_SCENE
    if len(out) != n:
        out = out[rng.choice(len(out), n, replace=len(out) < n)]
    return out


def candidate_features(w, name: str, yaw: float) -> np.ndarray:
    g = geo.finger_geometry(w, name, yaw)
    return np.array(
        [geo.grasp_ease(w, name, yaw), *sorted(geo.pad_clearances(w, name, yaw)), geo.wall_clearance(w, name, yaw),
         geo.width_across(w, name, yaw), g["best_contact_vert"], g["worst_contact_vert"], g["best_contact_mm"] / 1000,
         g["worst_contact_mm"] / 1000, g["best_block_mm"] / 1000, g["worst_block_mm"] / 1000],
        np.float32,
    )  # fmt: skip
