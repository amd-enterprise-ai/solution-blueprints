# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Build the MuJoCo scene (MjSpec) from a SceneConfig.

Layout (world frame, metres; z=0 is the work surface). Stations are placed along the belt
(world +y); each has a robot at (0, y_station) with one shelf on each side:

     +y   station_2: [pear]   robot r1   [kiwi]        ||  <- box stops at y = +0.85
      |   station_1: [orange] robot r0   [apple]       ||  <- box stops at y = -0.85
      |                                            conveyor (x = 0.58; box enters at -y, leaves at +y)
      +----> +x

Each robot is added through the `Robot` registry, so another embodiment (a different arm,
a mobile base, a humanoid) only needs its own `add_to_spec`.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any

import mujoco
import numpy as np
from restock.config import BoxConfig, SceneConfig

# Collision groups (contype / conaffinity bit masks).
#   world/static and robot: type 1, affinity 1
#   items:                  type 1, affinity 1|4   (touch everything)
#   boxes:                  type 4, affinity 0     (touch items only; boxes and belt do not collide,
#                                                   the conveyor moves boxes kinematically)
ITEM_CONTYPE, ITEM_CONAFF = 1, 5
CRATE_CONTYPE, CRATE_CONAFF = 2, 1  # crates: touch fruit and robot, not each other or the static scene
BOX_CONTYPE, BOX_CONAFF = 4, 0

TRAY_THICKNESS = 0.02
TABLE_Z = -0.80  # floor


@dataclass
class SceneHandles:
    """Names in the compiled model that the runtime looks up."""

    item_bodies: dict[str, list[str]]  # item type -> body names
    slot_positions: dict[str, list[tuple[float, float, float]]]  # item type -> slot centres (rest pose, world)
    box_bodies: list[str]
    box_joints: list[str]
    robot_prefixes: list[str]  # one per station
    crate_frames: dict = field(default_factory=dict)  # item type -> CrateFrame (pile layout only)


def _material(spec: mujoco.MjSpec, name: str, rgba, **kw) -> str:
    mat = spec.add_material(name=name)
    mat.rgba = rgba
    for k, v in kw.items():
        setattr(mat, k, v)
    return name


def _add_box_body(spec: mujoco.MjSpec, name: str, cfg: BoxConfig, pos) -> tuple[str, str]:
    """Open cardboard box on a slide joint along y (the conveyor drives the joint)."""
    body = spec.worldbody.add_body(name=name, pos=pos)
    jname = f"{name}_slide"
    body.add_joint(name=jname, type=mujoco.mjtJoint.mjJNT_SLIDE, axis=[0, 1, 0], armature=1.0)
    ix, iy, iz = (c / 2 for c in cfg.inner)
    w = cfg.wall / 2
    common = dict(
        type=mujoco.mjtGeom.mjGEOM_BOX,
        material="cardboard",
        contype=BOX_CONTYPE,
        conaffinity=BOX_CONAFF,
        friction=[0.6, 0.01, 0.002],
        condim=4,
    )
    body.add_geom(name=f"{name}_floor", size=[ix + 2 * w, iy + 2 * w, w], pos=[0, 0, w], mass=0.3, **common)
    h = iz + w
    body.add_geom(name=f"{name}_wx0", size=[w, iy + 2 * w, iz], pos=[-ix - w, 0, h], mass=0.1, **common)
    body.add_geom(name=f"{name}_wx1", size=[w, iy + 2 * w, iz], pos=[ix + w, 0, h], mass=0.1, **common)
    body.add_geom(name=f"{name}_wy0", size=[ix, w, iz], pos=[0, -iy - w, h], mass=0.1, **common)
    body.add_geom(name=f"{name}_wy1", size=[ix, w, iz], pos=[0, iy + w, h], mass=0.1, **common)
    # tape strip for a cardboard look
    body.add_geom(
        type=mujoco.mjtGeom.mjGEOM_BOX,
        size=[0.012, iy + 2 * w + 0.001, iz * 0.6],
        pos=[ix + 2 * w, 0, h],
        rgba=[0.75, 0.62, 0.42, 1],
        contype=0,
        conaffinity=0,
        mass=0,
    )
    return name, jname


CRATE_ARMATURE = 1000.0  # kg (slide joints of the crates)


def item_semi_axes(item) -> np.ndarray:
    """Semi-axes (x, y, z) of the item's body ellipsoid in its own frame (m)."""
    vs = item.vscale or (1.0, 1.0, item.squash)
    return np.array([item.radius * vs[0], item.radius * vs[1], item.radius * vs[2]])


BRUISE_PATCHES = 3  # hidden dark patches on every fruit; shown on bruised fruit (World.set_bruised)
BRUISE_RGBA = {"kiwi": [0.10, 0.09, 0.08, 0.0]}  # darker on the brown kiwi skin
BRUISE_RGBA_DEFAULT = [0.28, 0.16, 0.07, 0.0]


def _add_bruises(body, name: str, item, a: np.ndarray, seed: int) -> None:
    """Dark patches on the upper half of the fruit, transparent (not drawn) until the fruit is bruised. Visual
    only: no contacts, no mass."""
    rng = np.random.default_rng(sum((i + 1) * ord(c) for i, c in enumerate(name)) + 7919 * seed)
    for k in range(BRUISE_PATCHES):
        d = rng.normal(size=3)
        d[2] = abs(d[2]) + 0.6
        d /= np.linalg.norm(d)
        surface = d / np.sqrt(np.sum((d / a) ** 2))
        # a large sphere sunk almost entirely into the fruit: only a flat cap (about 0.35 r across) shows
        big = float(min(a)) * 0.5
        body.add_geom(
            name=f"{name}_bruise{k}",
            type=mujoco.mjtGeom.mjGEOM_SPHERE,
            size=[big, 0, 0],
            pos=list(surface - d * (big - float(min(a)) * 0.08)),
            rgba=BRUISE_RGBA.get(item.name, BRUISE_RGBA_DEFAULT),
            contype=0,
            conaffinity=0,
            mass=0,
        )


# ---------------- fruit look: one smooth mesh per product (visual only) and a few skin textures per product
FRUIT_SEGMENTS, FRUIT_RINGS = 40, 32  # lathe mesh resolution (around the axis, along the profile)
FRUIT_VARIANTS = 4  # skin textures per product; each fruit gets one, so a crate is not 36 copies of one fruit
FRUIT_TEX = (128, 256)  # skin texture (height = along the profile, width = around the axis)
# (specular, shininess): waxy apple, matte pear, dull dimpled orange, fuzzy kiwi
FRUIT_FINISH = {"apple": (0.35, 0.55), "orange": (0.18, 0.25), "pear": (0.12, 0.25), "kiwi": (0.02, 0.05)}


def fruit_profile(item) -> tuple[np.ndarray, np.ndarray]:
    """Lathe profile of the visible fruit, bottom pole to top pole: radius r and height z (m), in the item frame.
    The long axis is z (the kiwi's mesh is turned onto y when it is placed)."""
    a = item_semi_axes(item)
    t = np.linspace(0.0, np.pi, FRUIT_RINGS)
    r0, z0 = np.sin(t), -np.cos(t)
    if item.name == "apple":
        # broader shoulders, a stem cavity on top and a shallow dimple at the calyx
        r = r0 * (1.0 + 0.07 * z0)
        z = z0 - np.sign(z0) * np.where(z0 > 0, 0.22, 0.10) * np.exp(-((r0 / 0.30) ** 2))
        return r * a[0], z * a[2]
    if item.name == "pear":
        # one smooth outline: the round body (the lower half of the collision ellipsoid) narrows with a concave waist
        # into the neck, so there is no seam that makes one pear look like two fruits from above
        R = item.radius
        z0, z1, rn, cap = 0.30 * R, 1.12 * R, 0.50 * R, 0.58 * R  # waist from z0 to z1, neck radius, neck cap height
        z = -a[2] + (z1 + cap + a[2]) * (1 - np.cos(t)) / 2

        def body(zz):
            return a[0] * np.sqrt(np.clip(1 - (zz / a[2]) ** 2, 0, None))

        r_b0 = body(z0)
        slope = -a[0] * (z0 / a[2] ** 2) / np.sqrt(1 - (z0 / a[2]) ** 2)  # dr/dz of the body at z0
        s_ = np.clip((z - z0) / (z1 - z0), 0, 1)
        h00, h10, h01 = 2 * s_**3 - 3 * s_**2 + 1, s_**3 - 2 * s_**2 + s_, -2 * s_**3 + 3 * s_**2
        waist = h00 * r_b0 + h10 * (z1 - z0) * slope + h01 * rn  # Hermite: matches the body's slope, flat at z1
        neck = rn * np.sqrt(np.clip(1 - ((z - z1) / cap) ** 2, 0, None))
        return np.where(z < z0, body(z), np.where(z < z1, waist, neck)), z
    if item.name == "kiwi":
        return r0 * a[0], z0 * a[1]
    # orange (and any other round product): a ball with a small navel at the top
    z = z0 - 0.04 * np.exp(-((r0 / 0.12) ** 2)) * (z0 > 0)
    return r0 * a[0], z * a[2]


def _add_fruit_mesh(spec: mujoco.MjSpec, item) -> str:
    """Lathe mesh with texture coordinates (u around the axis, v bottom to top)."""
    r, z = fruit_profile(item)
    n, m = len(r), FRUIT_SEGMENTS
    phi = np.linspace(0, 2 * np.pi, m + 1)  # the seam column is repeated for the texture
    verts, uv = [[0.0, 0.0, z[0]]], [[0.5, 0.0]]
    for i in range(1, n - 1):
        for j in range(m + 1):
            verts.append([r[i] * np.cos(phi[j]), r[i] * np.sin(phi[j]), z[i]])
            uv.append([j / m, i / (n - 1)])
    verts.append([0.0, 0.0, z[-1]])
    uv.append([0.5, 1.0])
    top = len(verts) - 1

    def ring(i, j):
        return 1 + (i - 1) * (m + 1) + j

    faces = []
    for j in range(m):
        faces.append([0, ring(1, j + 1), ring(1, j)])
        faces.append([top, ring(n - 2, j), ring(n - 2, j + 1)])
    for i in range(1, n - 2):
        for j in range(m):
            a_, b_, c_, d_ = ring(i, j), ring(i, j + 1), ring(i + 1, j), ring(i + 1, j + 1)
            faces += [[a_, b_, d_], [a_, d_, c_]]
    mesh = spec.add_mesh(name=f"mesh_{item.name}")
    mesh.uservert = np.asarray(verts, float).ravel().tolist()
    mesh.usertexcoord = np.asarray(uv, float).ravel().tolist()
    mesh.userface = np.asarray(faces, int).ravel().tolist()
    mesh.inertia = mujoco.mjtMeshInertia.mjMESH_INERTIA_SHELL  # visual only (mass 0), any closed shell is fine
    return mesh.name


def _noise(rng, h: int, w: int, cells: tuple[int, int]) -> np.ndarray:
    """Smooth value noise in [0, 1], shape (h, w), periodic around the fruit (along w)."""
    cv, cu = cells
    g = rng.random((cv + 1, cu))
    v = np.linspace(0, cv, h)
    u = np.linspace(0, cu, w, endpoint=False)
    v0, u0 = np.floor(v).astype(int).clip(0, cv - 1), np.floor(u).astype(int)
    fv, fu = (v - v0)[:, None], (u - u0)[None, :]
    fv, fu = fv * fv * (3 - 2 * fv), fu * fu * (3 - 2 * fu)  # smoothstep
    u1 = (u0 + 1) % cu
    top = g[v0][:, u0] * (1 - fu) + g[v0][:, u1] * fu
    bot = g[v0 + 1][:, u0] * (1 - fu) + g[v0 + 1][:, u1] * fu
    return top * (1 - fv) + bot * fv


def _speckle(rng, h: int, w: int, density: float, size: int = 1) -> np.ndarray:
    """Sparse small dots (lenticels, pores) as a mask in [0, 1]."""
    dots = (rng.random((h, w)) < density).astype(float)
    for _ in range(size - 1):
        dots = np.maximum(dots, np.roll(dots, 1, 0))
        dots = np.maximum(dots, np.roll(dots, 1, 1))
    return dots


def fruit_skin(name: str, variant: int, base) -> np.ndarray:
    """Skin texture (H, W, 3) uint8 for one product variant; row 0 is the bottom of the fruit."""
    h, w = FRUIT_TEX
    rng = np.random.default_rng(1000 * variant + sum(ord(c) for c in name))
    v = np.linspace(0, 1, h)[:, None]  # 0 bottom, 1 top
    base = np.asarray(base[:3], float)
    lo, hi = _noise(rng, h, w, (3, 6)), _noise(rng, h, w, (12, 48))
    if name == "apple":
        tints = [(0.72, 0.05, 0.06), (0.80, 0.13, 0.07), (0.60, 0.05, 0.09), (0.82, 0.22, 0.08)]
        red = np.asarray(tints[variant % len(tints)])
        # vertical streaks: noise that changes fast around the fruit and slowly from bottom to top
        streak = _noise(rng, h, w, (2, 70))
        col = red * (0.80 + 0.30 * streak[..., None])
        # a yellow-green ground colour shows through in patches and around the calyx / stem cavity
        ground = np.array([0.80, 0.68, 0.22])
        blush = np.clip((lo - (0.68 - 0.06 * variant)) * 2.5, 0, 0.8)
        blush = np.maximum(blush, np.clip(np.abs(v - 0.5) * 2.6 - 1.75, 0, 1) * 0.9)
        col = col * (1 - blush[..., None]) + ground * blush[..., None]
        dots = _speckle(rng, h, w, 0.004)
        col = col * (1 - 0.45 * dots[..., None]) + np.array([0.95, 0.85, 0.60]) * 0.45 * dots[..., None]
    elif name == "orange":
        tints = [(0.98, 0.52, 0.06), (0.95, 0.45, 0.04), (1.0, 0.58, 0.10), (0.93, 0.50, 0.05)]
        col = np.asarray(tints[variant % len(tints)]) * (0.92 + 0.10 * lo[..., None])
        pores = _noise(rng, h, w, (60, 120))
        col = col * (0.93 + 0.10 * pores[..., None])
        if variant == 3:  # a little green left near the stem
            g = np.clip((v - 0.85) * 6, 0, 1)[..., None] * 0.5
            col = col * (1 - g) + np.array([0.55, 0.55, 0.10]) * g
    elif name == "pear":
        tints = [(0.72, 0.80, 0.26), (0.80, 0.82, 0.30), (0.66, 0.76, 0.22), (0.84, 0.80, 0.32)]
        col = np.asarray(tints[variant % len(tints)]) * (0.90 + 0.15 * lo[..., None])
        # greener toward the neck
        g = np.clip(v - 0.55, 0, 1)[..., None] * 0.5
        col = col * (1 - g) + np.array([0.52, 0.66, 0.18]) * g
        if variant in (1, 3):  # a soft orange-red blush on one side
            side = np.clip(np.cos(np.linspace(0, 2 * np.pi, w, endpoint=False)), 0, 1)[None, :] * lo
            b = (0.35 * side)[..., None]
            col = col * (1 - b) + np.array([0.85, 0.50, 0.20]) * b
        dots = _speckle(rng, h, w, 0.003)
        col = col * (1 - 0.25 * dots[..., None]) + np.array([0.70, 0.62, 0.35]) * 0.25 * dots[..., None]
    elif name == "kiwi":
        col = base * (0.85 + 0.20 * lo[..., None]) * (0.88 + 0.18 * rng.random((h, w, 1)))  # fuzz
        col = col * (0.95 + 0.10 * hi[..., None])
    else:
        col = base * (0.92 + 0.12 * lo[..., None])
    return (np.clip(col, 0, 1) * 255).astype(np.uint8)


def _add_fruit_materials(spec: mujoco.MjSpec, item) -> None:
    spec_, shine = FRUIT_FINISH.get(item.name, (0.3, 0.4))
    for k in range(FRUIT_VARIANTS):
        tex = spec.add_texture(
            name=f"skin_{item.name}_{k}",
            type=mujoco.mjtTexture.mjTEXTURE_2D,
            width=FRUIT_TEX[1],
            height=FRUIT_TEX[0],
            nchannel=3,
        )
        tex.data = fruit_skin(item.name, k, item.rgba).tobytes()
        mat = spec.add_material(name=f"mat_{item.name}_{k}")
        mat.textures[mujoco.mjtTextureRole.mjTEXROLE_RGB] = tex.name
        mat.rgba = [1, 1, 1, 1]
        mat.specular, mat.shininess = spec_, shine


def _add_item(spec: mujoco.MjSpec, name: str, item, pos, seed: int = 0) -> None:
    body = spec.worldbody.add_body(name=name, pos=pos)
    body.add_freejoint(name=f"{name}_free")
    # Solid-sphere inertia with a small, per-item random centre-of-mass offset (deterministic).
    rng = np.random.default_rng(sum((i + 1) * ord(c) for i, c in enumerate(name)))
    off = rng.normal(size=3)
    off = off / np.linalg.norm(off) * item.com_offset
    # The collision shape IS the visual body shape: an ellipsoid with the item's semi-axes
    # (radius x vscale). Apple: slightly flattened; kiwi: elongated; orange: a sphere; pear: the
    # round body (the narrow neck on top is visual only, it never touches the pads or the box).
    a = item_semi_axes(item)
    body.explicitinertial = True
    body.mass = item.mass
    body.ipos = off
    body.inertia = [
        0.2 * item.mass * (a[1] ** 2 + a[2] ** 2),
        0.2 * item.mass * (a[0] ** 2 + a[2] ** 2),
        0.2 * item.mass * (a[0] ** 2 + a[1] ** 2),
    ]
    body.add_geom(
        name=f"{name}_col",
        type=mujoco.mjtGeom.mjGEOM_SPHERE if np.allclose(a, a[0]) else mujoco.mjtGeom.mjGEOM_ELLIPSOID,
        size=list(a),
        mass=0,
        rgba=[0, 0, 0, 0],
        group=3,
        friction=[item.friction, 0.01, item.roll_friction],
        condim=6,
        # priority 1: the fruit's contact parameters are used against the box, tray and other fruit;
        # the gripper pads have priority 2, so the grasp contact stays stiff.
        priority=1,
        solref=[item.contact_timeconst, item.contact_damping],
        solimp=[0.9, 0.95, 0.001, 0.5, 2],
        contype=ITEM_CONTYPE,
        conaffinity=ITEM_CONAFF,
    )
    # The look: one smooth lathe mesh per product (see fruit_profile), turned by a random angle about its axis and
    # with one of a few skin textures, so no two neighbours look the same.
    look = np.random.default_rng(sum((i + 1) * ord(c) for i, c in enumerate(name)) + 31 * seed)
    spin = look.uniform(0, 2 * np.pi)
    visual = dict(contype=0, conaffinity=0, mass=0)
    R = _rot_x(-np.pi / 2) @ _rot_z(spin) if item.name == "kiwi" else _rot_z(spin)  # kiwi: long axis along y
    body.add_geom(
        type=mujoco.mjtGeom.mjGEOM_MESH,
        meshname=f"mesh_{item.name}",
        material=f"mat_{item.name}_{look.integers(FRUIT_VARIANTS)}",
        quat=_quat(R),
        **visual,
    )
    r_prof, z_prof = fruit_profile(item)
    top = float(z_prof[-1])  # the top of the mesh on the axis (the bottom of the apple's stem cavity)
    tilt = look.uniform(-20, 20)
    if item.name == "kiwi":  # dark stem scar and blossom end at the two ends of the long axis
        for sgn in (-1, 1):
            body.add_geom(
                type=mujoco.mjtGeom.mjGEOM_ELLIPSOID,
                size=[0.004, 0.0012, 0.004],
                pos=[0, sgn * (a[1] - 0.0008), 0],
                rgba=[0.22, 0.15, 0.07, 1],
                **visual,
            )
    elif item.name == "orange":  # the small green-brown calyx at the stem end
        body.add_geom(
            type=mujoco.mjtGeom.mjGEOM_ELLIPSOID,
            size=[0.0045, 0.0045, 0.0012],
            pos=[0, 0, top + 0.0004],
            rgba=[0.38, 0.40, 0.12, 1],
            **visual,
        )
    if item.stem:
        body.add_geom(
            type=mujoco.mjtGeom.mjGEOM_CAPSULE,
            size=[0.0022, 0.0085, 0],
            pos=[0.0015 * np.sign(tilt), 0, top + 0.0075],
            euler=[0, tilt, 0],
            rgba=[0.32, 0.22, 0.10, 1],
            **visual,
        )
    if item.leaf and look.random() < 0.3:  # a leaf on some fruit, not on all
        # attached at the stem base, pointing away from it and slightly up
        body.add_geom(
            type=mujoco.mjtGeom.mjGEOM_ELLIPSOID,
            size=[0.008, 0.0035, 0.001],
            pos=list(_rot_z(spin) @ [0.0075, 0, 0] + [0, 0, top + 0.003]),
            quat=_quat(_rot_z(spin) @ _rot_y(np.radians(-15))),
            rgba=[0.24, 0.50, 0.16, 1],
            **visual,
        )
    _add_bruises(body, name, item, a, seed)


def _add_grid_tray(wb, t, it) -> list[tuple[float, float, float]]:
    """Flat tray with one pocket per fruit (rows x cols). Returns the slot centres (rest poses)."""
    cx, cy = t.center
    sx, sy = t.half_extent()
    wb.add_geom(
        name=f"table_{t.item}",
        type=mujoco.mjtGeom.mjGEOM_BOX,
        size=[sx + 0.05, sy + 0.05, (0 - TABLE_Z) / 2],
        pos=[cx, cy, TABLE_Z / 2],
        material="table",
    )
    wb.add_geom(
        name=f"tray_{t.item}",
        type=mujoco.mjtGeom.mjGEOM_BOX,
        size=[sx, sy, TRAY_THICKNESS / 2],
        pos=[cx, cy, TRAY_THICKNESS / 2],
        material="tray",
        friction=[1, 0.02, 0.002],
    )
    for sgn in (-1, 1):  # low rim
        wb.add_geom(
            type=mujoco.mjtGeom.mjGEOM_BOX,
            size=[0.006, sy, 0.012],
            pos=[cx + sgn * sx, cy, TRAY_THICKNESS + 0.012],
            material="tray",
        )
        wb.add_geom(
            type=mujoco.mjtGeom.mjGEOM_BOX,
            size=[sx, 0.006, 0.012],
            pos=[cx, cy + sgn * sy, TRAY_THICKNESS + 0.012],
            material="tray",
        )
    slots = []
    for r in range(t.rows):
        for c in range(t.cols):
            x = cx + (r - (t.rows - 1) / 2) * t.pitch
            y = cy + (c - (t.cols - 1) / 2) * t.pitch
            slots.append((x, y, TRAY_THICKNESS + it.radius + 0.0005))
            # slot ring (visual) and a shallow cup of 6 small bumps, like the pockets of a fruit crate:
            # the fruit rests on the tray and the bumps stop it from rolling out of its slot
            wb.add_geom(
                type=mujoco.mjtGeom.mjGEOM_CYLINDER,
                size=[it.radius * 0.55, 0.0015, 0],
                pos=[x, y, TRAY_THICKNESS + 0.0015],
                material="dark",
                contype=0,
                conaffinity=0,
            )
            for k in range(6):
                a = k * np.pi / 3
                rr = it.radius * 0.82
                wb.add_geom(
                    type=mujoco.mjtGeom.mjGEOM_SPHERE,
                    size=[0.006, 0, 0],
                    pos=[x + rr * np.cos(a), y + rr * np.sin(a), TRAY_THICKNESS + 0.001],
                    material="dark",
                )
    return slots


CRATE_WALL_T = 0.008


@dataclass
class CrateFrame:
    """Pose of a tilted crate: world = pos + R @ local. Local axes: x across the front edge,
    y from the front (-hy, next to the robot) to the back (+hy), z up from the crate base."""

    pos: np.ndarray
    R: np.ndarray
    hx: float
    hy: float
    wall: float  # back wall height
    trough: float  # rad
    side: float = 0.06  # side wall height
    lip: float = 0.015  # front lip height above the floor
    lanes: tuple = ()  # local x of the lane centres (lanes layout); empty = one V trough
    lane_v: float = 0.0  # rad
    flare: float = 0.0  # rad, side walls lean outward by this angle
    flare_y: float = 0.0  # rad, front and back walls lean outward (horizontal crates)
    spawn_gap: float = 0.0  # m, free space between neighbouring fruits on the start grid
    _d: Any = None  # MjData the crate position is read from (the crate can be shaken)
    _qx: int = -1  # qpos address of the crate's local-x slide joint
    _qy: int = -1

    def origin(self) -> np.ndarray:
        """Current position of the crate frame (base pose + shaker offset)."""
        if self._d is None or self._qx < 0:
            return self.pos
        return self.pos + self.R @ np.array([self._d.qpos[self._qx], self._d.qpos[self._qy], 0.0])

    def at(self, d) -> CrateFrame:
        """The same crate, reading its position from another MjData (e.g. a prediction fork)."""
        return replace(self, _d=d)

    def front_back_y(self, h: float) -> float:
        """Local |y| of the front / back wall inner face at height h above the floor."""
        return self.hy + max(h, 0.0) * np.tan(self.flare_y)

    corner_r: float = 0.0  # m, plan radius of the rounded inner corners at the floor (horizontal crates)

    def inner_clearance(self, x: float, y: float, h: float) -> float:
        """Distance (m) from the local point (x, y) at height h above the floor to the inner wall of a
        horizontal crate (positive = inside). The inner wall is a rounded rectangle that grows outward
        with height (flared walls): half sizes hx + h tan(flare), hy + h tan(flare), corner radius
        corner_r + h tan(flare)."""
        g = max(h, 0.0) * np.tan(self.flare)
        ax, ay, rc = self.hx + g, self.hy + g, self.corner_r + g
        qx, qy = abs(x) - (ax - rc), abs(y) - (ay - rc)
        if qx > 0 and qy > 0:
            return rc - float(np.hypot(qx, qy))
        return min(ax - abs(x), ay - abs(y))

    def side_x(self, h: float) -> float:
        """Local x of the (flared) side wall inner face at height h above the floor at the wall."""
        return self.hx + max(h, 0.0) * np.tan(self.flare)

    def floor(self, x: float) -> float:
        """Local floor height at local x: one V trough, or a V per lane (corrugated floor)."""
        if self.lanes:
            return min(abs(x - c) for c in self.lanes) * np.tan(self.lane_v)
        return abs(x) * np.tan(self.trough)

    def lip_top(self, x: float) -> float:
        """Local height of the front lip top at local x."""
        if self.lanes:
            return self.lip  # straight bar, measured from the lane bottom
        return self.floor(x) + self.lip

    def lane_of(self, x: float) -> int:
        return int(np.argmin([abs(x - c) for c in self.lanes])) if self.lanes else 0

    def to_local(self, p) -> np.ndarray:
        return self.R.T @ (np.asarray(p, float) - self.origin())

    def to_world(self, q) -> np.ndarray:
        return self.origin() + self.R @ np.asarray(q, float)


def _quat(R) -> list[float]:
    q = np.zeros(4)
    mujoco.mju_mat2Quat(q, np.asarray(R, float).reshape(9))
    return q.tolist()


def _rot_x(a):
    c, s = np.cos(a), np.sin(a)
    return np.array([[1, 0, 0], [0, c, -s], [0, s, c]])


def _rot_y(a):
    c, s = np.cos(a), np.sin(a)
    return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])


def _rot_z(a):
    c, s = np.cos(a), np.sin(a)
    return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])


def _add_crate(spec, t, it, robot_y: float, seed: int = 0) -> tuple[list[tuple[float, float, float]], CrateFrame]:
    """Tilted fruit crate (gravity flow): the floor slopes down toward the robot and, as a shallow V,
    toward the middle, so fruit rolls to the front centre. Returns spawn points and the crate frame."""
    wb = spec.worldbody
    cx, cy = t.center
    hx, hy = t.half_extent()
    wt, wh = CRATE_WALL_T, t.crate_wall
    tilt, trough = np.radians(t.tilt), np.radians(t.trough)
    # local -y must point to the robot: crates beside the robot at larger y need no yaw, crates at
    # smaller y are turned by 180 deg
    yaw = 0.0 if cy > robot_y else np.pi
    R = _rot_z(yaw) @ _rot_x(tilt)
    pos = np.array([cx, cy, TRAY_THICKNESS + hy * np.sin(tilt) + 0.004])
    lanes = tuple(t.lane_centres()) if t.layout == "lanes" else ()
    flare = np.radians(t.crate_flare)
    horizontal = t.tilt == 0.0 and t.trough == 0.0 and not lanes
    if horizontal:  # all four walls low and leaning outward
        wh = t.crate_side
        frame = CrateFrame(
            pos, R, hx, hy, wh, trough, t.crate_side, t.crate_side, lanes, np.radians(t.lane_v), flare, flare
        )
    else:
        frame = CrateFrame(pos, R, hx, hy, wh, trough, t.crate_side, t.crate_lip, lanes, np.radians(t.lane_v), flare)
    body = wb.add_body(name=f"crate_{t.item}", pos=pos.tolist(), quat=_quat(R))
    # two slide joints (crate x, y): the crate can be shaken; the world drives them kinematically
    for ax, nm in (([1, 0, 0], "x"), ([0, 1, 0], "y")):
        # large armature: the crate behaves as if it were very heavy. The world sets these joints every
        # step (still or shaking), so a crate never drifts; within one step the gripper can push it by
        # 0.02 mm with armature 10, much less with 1000.
        body.add_joint(name=f"crate_{t.item}_{nm}", type=mujoco.mjtJoint.mjJNT_SLIDE, axis=ax, armature=CRATE_ARMATURE)
    # base slab, then the floor: one V trough (pile) or a V per lane (lanes). Each V is two plates
    # that rise from the lane centre; the outer plates rise on to the side walls.
    body.add_geom(type=mujoco.mjtGeom.mjGEOM_BOX, size=[hx + wt, hy + wt, 0.004], pos=[0, 0, -0.004], material="crate")
    th = 0.004
    if lanes:
        a = np.radians(t.lane_v)
        edges = [-hx] + [(lanes[i] + lanes[i + 1]) / 2 for i in range(len(lanes) - 1)] + [hx]
        for i, cx_l in enumerate(lanes):
            for x0, x1 in ((edges[i], cx_l), (cx_l, edges[i + 1])):
                sgn = 1 if x1 > cx_l + 1e-9 else -1  # +1: plate rises toward +x
                length = abs(x1 - x0)
                mid = (x0 + x1) / 2
                half = length / 2 / np.cos(a)
                body.add_geom(
                    type=mujoco.mjtGeom.mjGEOM_BOX,
                    size=[half, hy, th],
                    pos=[mid, 0, abs(mid - cx_l) * np.tan(a) - th / np.cos(a)],
                    quat=_quat(_rot_y(-sgn * a)),
                    material="crate_floor",
                    friction=[1, 0.02, 0.002],
                )
            # lane stripe (visual)
            body.add_geom(
                type=mujoco.mjtGeom.mjGEOM_BOX,
                size=[0.003, hy, 0.0005],
                pos=[cx_l, 0, 0.0006],
                material="dark",
                contype=0,
                conaffinity=0,
            )
    else:
        for sgn in (-1, 1):
            half = hx / 2 / np.cos(trough)
            body.add_geom(
                type=mujoco.mjtGeom.mjGEOM_BOX,
                size=[half, hy, th],
                pos=[sgn * hx / 2, 0, hx / 2 * np.tan(trough) - th / np.cos(trough)],
                quat=_quat(_rot_y(-sgn * trough)),
                material="crate_floor",
                friction=[1, 0.02, 0.002],
            )
    # walls: high back wall, low side walls, a low lip at the front (robot side)
    top_x = hx + t.crate_side * np.tan(flare)  # half width at the top of the side walls (above the floor edge)
    if horizontal:
        # Four flared walls with ROUNDED corners: the straight walls stop where the corner arcs begin;
        # each corner arc is made of `nseg` flared wall segments around the corner centre.
        rc = t.crate_corner
        frame.corner_r = rc
        hs = (t.crate_side + 0.006) / 2 / np.cos(flare)
        zc = (t.crate_side - 0.006) / 2
        off = zc * np.tan(flare) + wt / 2 / np.cos(flare)  # wall centre outside the floor edge, at mid height
        for sgn in (-1, 1):  # front / back (along x)
            body.add_geom(
                type=mujoco.mjtGeom.mjGEOM_BOX,
                size=[max(hx - rc, 0.001), wt / 2, hs],
                pos=[0, sgn * (hy + off), zc],
                quat=_quat(_rot_x(-sgn * flare)),
                material="crate",
            )
        for sgn in (-1, 1):  # left / right (along y)
            body.add_geom(
                type=mujoco.mjtGeom.mjGEOM_BOX,
                size=[wt / 2, max(hy - rc, 0.001), hs],
                pos=[sgn * (hx + off), 0, zc],
                quat=_quat(_rot_y(sgn * flare)),
                material="crate",
            )
        if rc > 0:
            nseg = 6
            for sx in (-1, 1):
                for sy in (-1, 1):
                    cxc, cyc = sx * (hx - rc), sy * (hy - rc)
                    for k in range(nseg):
                        # segment k of the quarter arc between the two walls of this corner
                        a_lo = 0.0 if sx > 0 else np.pi / 2
                        if sx > 0 and sy < 0:
                            a_lo = -np.pi / 2
                        elif sx < 0 and sy < 0:
                            a_lo = np.pi
                        span = np.pi / 2
                        a_mid = a_lo + (k + 0.5) * span / nseg
                        nrm = np.array([np.cos(a_mid), np.sin(a_mid)])  # outward normal of this segment
                        # chord segments: put them so their INNER face touches the arc at the segment ends
                        # (a polygon around the arc), i.e. the face midpoint lies at rc / cos(half angle)
                        half_ang = span / nseg / 2
                        r_face = rc / np.cos(half_ang)
                        seg_half = r_face * np.sin(half_ang) + 0.003
                        centre = np.array([cxc, cyc]) + nrm * (rc * np.cos(half_ang) + off)
                        # orient: box x along the tangent, box y along the outward normal, and the top
                        # leaning OUTWARD (rotation about the tangent axis by +flare, so local z tips toward +y)
                        yaw_seg = a_mid - np.pi / 2
                        R_seg = _rot_z(yaw_seg) @ _rot_x(-flare)
                        body.add_geom(
                            type=mujoco.mjtGeom.mjGEOM_BOX,
                            size=[seg_half, wt / 2, hs],
                            pos=[centre[0], centre[1], zc],
                            quat=_quat(R_seg),
                            material="crate",
                        )
    elif lanes:
        # front lip: a straight bar, `crate_lip` above the lane bottoms
        body.add_geom(
            type=mujoco.mjtGeom.mjGEOM_BOX,
            size=[top_x + wt, wt / 2, (t.crate_lip + 0.006) / 2],
            pos=[0, -(hy + wt / 2), (t.crate_lip - 0.006) / 2],
            material="crate",
        )
    else:
        # front lip: two segments that follow the V floor, `crate_lip` high above it. They reach from
        # below the floor (no gap under the lip) and overlap the side walls (no gap in the corners).
        for sgn in (-1, 1):
            half = (hx + wt) / 2 / np.cos(trough)
            hz = t.crate_lip / 2 + 0.006
            body.add_geom(
                type=mujoco.mjtGeom.mjGEOM_BOX,
                size=[half, wt / 2, hz],
                pos=[sgn * (hx + wt) / 2, -(hy + wt / 2), (hx + wt) / 2 * np.tan(trough) + t.crate_lip - hz],
                quat=_quat(_rot_y(-sgn * trough)),
                material="crate",
            )
        # corner pieces: close the front between the floor edge and the flared side walls
        if top_x > hx + 0.002 and not horizontal:
            for sgn in (-1, 1):
                body.add_geom(
                    type=mujoco.mjtGeom.mjGEOM_BOX,
                    size=[(top_x - hx) / 2 + wt, wt / 2, (t.crate_side + 0.006) / 2],
                    pos=[sgn * (hx + (top_x - hx) / 2), -(hy + wt / 2), frame.floor(hx) + (t.crate_side - 0.006) / 2],
                    material="crate",
                )
    if not horizontal:
        # back wall: tall, as two slats with a gap plus an invisible inner wall (spans the flared width)
        for zc, hz in ((wh * 0.25, wh * 0.25), (wh * 0.8, wh * 0.2)):
            body.add_geom(
                type=mujoco.mjtGeom.mjGEOM_BOX,
                size=[top_x + wt, wt / 2, hz],
                pos=[0, hy + wt / 2, zc],
                material="crate",
            )
        body.add_geom(
            type=mujoco.mjtGeom.mjGEOM_BOX,
            size=[top_x + wt, wt / 2, wh / 2],
            pos=[0, hy + wt / 2, wh / 2],
            group=3,
            rgba=[0, 0, 0, 0],
        )
    # side walls: lean outward by `crate_flare`; the inner face starts at the floor edge (x = +/-hx)
    # and rises `crate_side` above it
    z0 = frame.floor(hx)  # floor height at the walls
    hs = (t.crate_side + 0.006) / 2 / np.cos(flare)
    for sgn in (-1, 1) if not horizontal else ():  # horizontal crates have their (rounded) walls above
        zc = z0 + (t.crate_side - 0.006) / 2
        cx_w = sgn * (hx + (zc - z0) * np.tan(flare) + wt / 2 / np.cos(flare))
        body.add_geom(
            type=mujoco.mjtGeom.mjGEOM_BOX,
            size=[wt / 2, hy + wt, hs],
            pos=[cx_w, 0, zc],
            quat=_quat(_rot_y(sgn * flare)),
            material="crate",
        )
    # Crates move (shaker slide joints), so crate geoms must not collide with other crates or the
    # static scene: contype 2 / conaffinity 1. They still collide with fruit (contype 1) and with the
    # robot (contype 1), so wall contacts of the gripper are detected.
    for g in body.geoms:
        if g.contype or g.conaffinity:
            g.contype, g.conaffinity = CRATE_CONTYPE, CRATE_CONAFF
    # table under the crate and two legs that hold up the back edge (visual only)
    wb.add_geom(
        name=f"table_{t.item}",
        type=mujoco.mjtGeom.mjGEOM_BOX,
        size=[top_x + 0.03, hy + 0.06, (0 - TABLE_Z) / 2],
        pos=[cx, cy, TABLE_Z / 2],
        material="table",
    )
    back = frame.to_world([0, hy, 0])
    for sx in (-1, 1):
        leg_top = frame.to_world([sx * (hx - 0.02), hy - 0.02, -0.008])
        h = leg_top[2] / 2
        wb.add_geom(
            type=mujoco.mjtGeom.mjGEOM_BOX,
            size=[0.015, 0.015, h],
            pos=[leg_top[0], leg_top[1], h],
            material="dark",
            contype=0,
            conaffinity=0,
        )
    del back
    if lanes:
        # spawn: fill the lanes from the front, round robin, one fruit after the other in each lane
        rng = np.random.default_rng(sum(map(ord, t.item)) + seed)
        per_lane = [0] * len(lanes)
        out = []
        for k in range(t.capacity):
            i = k % len(lanes)
            y = -hy + it.radius + 0.004 + per_lane[i] * (2 * it.radius + 0.004)
            per_lane[i] += 1
            x = lanes[i] + rng.uniform(-0.002, 0.002)
            out.append(tuple(frame.to_world([x, y, it.radius / np.cos(np.radians(t.lane_v)) + 0.004])))
        return out, frame
    if t.tilt == 0.0 and t.trough == 0.0:
        # horizontal crate: an even grid with gaps between the fruits (no gravity flow), so the pads
        # come down between the fruits. 36 fruits: 6 rows x 6 columns over the crate floor.
        rng = np.random.default_rng(sum(map(ord, t.item)) + seed)
        n = t.capacity
        a = item_semi_axes(it)
        # lay elongated fruit with its long axis along the crate's long side (y), and size the grid by
        # the real footprint: columns along x by the short axis, rows along y by the long axis
        ax_, ay_ = min(a[0], a[1]), max(a[0], a[1])
        best: tuple[float, int, int] | None = None
        for ny in range(1, n + 1):
            nx = int(np.ceil(n / ny))
            gx = (2 * hx - 2 * nx * ax_) / max(nx, 1)  # free space per column
            gy = (2 * hy - 2 * ny * ay_) / max(ny, 1)
            gap = min(gx, gy)
            if best is None or gap > best[0]:
                best = (gap, nx, ny)
        assert best is not None  # n >= 1, so the loop ran
        _gap, nx, ny = best
        xs = np.linspace(-hx + ax_ + 0.004, hx - ax_ - 0.004, nx) if nx > 1 else np.zeros(1)
        ys = np.linspace(-hy + ay_ + 0.004, hy - ay_ - 0.004, ny) if ny > 1 else np.zeros(1)
        grid = [(x, y) for y in ys for x in xs]
        # rounded corners: a grid point too close to a corner arc moves inward along the diagonal
        rc = t.crate_corner
        if rc > 0:
            fixed = []
            for x, y in grid:
                qx, qy = abs(x) - (hx - rc), abs(y) - (hy - rc)
                if qx > 0 and qy > 0:
                    dist = float(np.hypot(qx, qy))
                    lim = rc - max(ax_, ay_) - 0.004
                    if dist > lim:
                        s = lim / dist
                        x = np.sign(x) * (hx - rc + qx * s)
                        y = np.sign(y) * (hy - rc + qy * s)
                fixed.append((x, y))
            grid = fixed
        grid = grid[:n]
        out = [
            tuple(frame.to_world([x + rng.uniform(-0.002, 0.002), y + rng.uniform(-0.002, 0.002), a[2] + 0.002]))
            for x, y in grid
        ]
        frame.spawn_gap = float(_gap)
        return out, frame
    # spawn points: one layer on a jittered hex grid, back rows first; fruit that does not fit in one
    # layer starts on top near the back wall (the high wall holds it) and rolls forward when space opens
    rng = np.random.default_rng(sum(map(ord, t.item)) + seed)
    d = 2 * it.radius + 0.006
    pts = []
    rows = []
    y = hy - it.radius - 0.004
    k = 0
    while y > -hy + it.radius:
        off = (d / 2) if k % 2 else 0.0
        xs = np.arange(-hx + it.radius + 0.004 + off, hx - it.radius - 0.003, d)
        rows.append((y, xs))
        y -= d * 0.866
        k += 1
    for y, xs in rows:
        for x in xs:
            pts.append((x + rng.uniform(-0.003, 0.003), y + rng.uniform(-0.003, 0.003), 0))
    extra = max(0, t.capacity - len(pts))
    pts = pts[: t.capacity]
    for e in range(extra):  # second layer at the back
        y0, xs0 = rows[0]
        pts.append((xs0[e % len(xs0)] + d / 2 * ((e // len(xs0)) % 2), y0 - d * 0.5 * (e // len(xs0)), 1))
    world_pts: list[tuple[float, float, float]] = []
    for x, y, layer in pts:
        z = frame.floor(x) + it.radius + 0.004 + layer * (2 * it.radius + 0.004)
        wx, wy, wz = frame.to_world([x, y, z])
        world_pts.append((float(wx), float(wy), float(wz)))
    return world_pts, frame


def build_spec(cfg: SceneConfig) -> tuple[mujoco.MjSpec, SceneHandles]:
    from restock.robots import get_robot_class

    spec = mujoco.MjSpec()
    spec.modelname = "restock_station"
    opt = spec.option
    opt.timestep = 0.002
    opt.integrator = mujoco.mjtIntegrator.mjINT_IMPLICITFAST
    opt.cone = mujoco.mjtCone.mjCONE_ELLIPTIC
    opt.impratio = 10
    spec.visual.global_.offwidth = 1920
    spec.visual.global_.offheight = 1080
    spec.visual.quality.shadowsize = 4096
    spec.stat.center = [0.4, 0, 0.1]
    spec.stat.extent = 2.4

    # textures / materials
    spec.add_texture(
        name="sky",
        type=mujoco.mjtTexture.mjTEXTURE_SKYBOX,
        builtin=mujoco.mjtBuiltin.mjBUILTIN_GRADIENT,
        rgb1=[0.45, 0.55, 0.65],
        rgb2=[0.1, 0.12, 0.15],
        width=512,
        height=3072,
    )
    spec.add_texture(
        name="floor",
        type=mujoco.mjtTexture.mjTEXTURE_2D,
        builtin=mujoco.mjtBuiltin.mjBUILTIN_CHECKER,
        rgb1=[0.33, 0.35, 0.37],
        rgb2=[0.30, 0.32, 0.34],
        width=512,
        height=512,
        mark=mujoco.mjtMark.mjMARK_EDGE,
        markrgb=[0.4, 0.4, 0.4],
    )
    spec.add_texture(
        name="belt",
        type=mujoco.mjtTexture.mjTEXTURE_2D,
        builtin=mujoco.mjtBuiltin.mjBUILTIN_CHECKER,
        rgb1=[0.1, 0.1, 0.1],
        rgb2=[0.13, 0.13, 0.13],
        width=64,
        height=64,
    )
    floor = spec.add_material(name="floor")
    floor.textures[mujoco.mjtTextureRole.mjTEXROLE_RGB] = "floor"
    floor.texrepeat = [8, 8]
    floor.texuniform = True
    floor.reflectance = 0.05
    belt = spec.add_material(name="belt")
    belt.textures[mujoco.mjtTextureRole.mjTEXROLE_RGB] = "belt"
    belt.texrepeat = [2, 30]
    _material(spec, "cardboard", [0.66, 0.5, 0.32, 1])
    _material(spec, "steel", [0.6, 0.62, 0.65, 1], specular=0.6, shininess=0.6)
    _material(spec, "table", [0.82, 0.8, 0.76, 1])
    _material(spec, "tray", [0.18, 0.35, 0.6, 1])
    _material(spec, "crate", [0.72, 0.56, 0.36, 1])
    _material(spec, "crate_floor", [0.6, 0.45, 0.28, 1])
    _material(spec, "dark", [0.15, 0.15, 0.17, 1])
    _material(spec, "stripe", [0.95, 0.8, 0.1, 1])
    for it in cfg.items:
        _material(spec, f"mat_{it.name}", list(it.rgba), specular=0.4, shininess=0.5)
        _add_fruit_materials(spec, it)
        _add_fruit_mesh(spec, it)

    wb = spec.worldbody
    wb.add_light(
        name="key",
        pos=[1.5, -1.0, 2.5],
        dir=[-0.5, 0.35, -1],
        type=mujoco.mjtLightType.mjLIGHT_DIRECTIONAL,
        castshadow=1,
        diffuse=[0.7, 0.7, 0.7],
        specular=[0.2, 0.2, 0.2],
    )
    wb.add_light(
        name="fill",
        pos=[-1, 1, 2.5],
        dir=[0.3, -0.3, -1],
        type=mujoco.mjtLightType.mjLIGHT_DIRECTIONAL,
        castshadow=0,
        diffuse=[0.35, 0.35, 0.38],
    )
    wb.add_geom(
        name="floor", type=mujoco.mjtGeom.mjGEOM_PLANE, size=[0, 0, 0.05], pos=[0, 0, TABLE_Z], material="floor"
    )

    # robot pedestals (one per station)
    for i, s in enumerate(cfg.stations):
        wb.add_geom(
            name=f"pedestal_{i}",
            type=mujoco.mjtGeom.mjGEOM_CYLINDER,
            size=[0.11, (0 - TABLE_Z) / 2, 0],
            pos=[0, s.y, TABLE_Z / 2 - 0.0005],
            material="dark",
        )

    # stock tables + trays
    slot_positions: dict[str, list[tuple[float, float, float]]] = {}
    item_bodies: dict[str, list[str]] = {}
    crate_frames: dict[str, CrateFrame] = {}
    items = {it.name: it for it in cfg.items}
    for _si, t in cfg.world_trays():
        it = items[t.item]
        if t.is_crate:
            slots, crate_frames[t.item] = _add_crate(spec, t, it, cfg.stations[_si].y, cfg.seed or 0)
        else:
            slots = _add_grid_tray(wb, t, it)
        slot_positions.setdefault(t.item, []).extend(slots)
        names = []
        for i, p in enumerate(slots):
            n = f"{t.item}_{len(item_bodies.get(t.item, [])) + i:02d}"
            _add_item(spec, n, it, p, cfg.seed or 0)
            names.append(n)
        item_bodies.setdefault(t.item, []).extend(names)

    # conveyor
    cv = cfg.conveyor
    belt_h = 0.03
    wb.add_geom(
        name="belt",
        type=mujoco.mjtGeom.mjGEOM_BOX,
        size=[cv.width / 2, cv.length / 2, belt_h / 2],
        pos=[cv.x, 0, -belt_h / 2],
        material="belt",
    )
    frame_h = (0 - TABLE_Z) / 2
    for sgn in (-1, 1):
        wb.add_geom(
            type=mujoco.mjtGeom.mjGEOM_BOX,
            size=[0.02, cv.length / 2, 0.035],
            pos=[cv.x + sgn * (cv.width / 2 + 0.02), 0, 0.005],
            material="steel",
            contype=0,
            conaffinity=0,
        )
        for yl in np.arange(-cv.length / 2 + 0.2, cv.length / 2, 1.0):
            wb.add_geom(
                type=mujoco.mjtGeom.mjGEOM_BOX,
                size=[0.02, 0.02, frame_h],
                pos=[cv.x + sgn * (cv.width / 2 - 0.02), yl, TABLE_Z / 2 - belt_h],
                material="steel",
                contype=0,
                conaffinity=0,
            )
    # station markers (yellow posts on both belt sides, at the upstream edge of the stopped box)
    for i, s in enumerate(cfg.stations):
        for sgn in (-1, 1):
            wb.add_geom(
                name=f"marker_{i}_{'r' if sgn > 0 else 'l'}",
                type=mujoco.mjtGeom.mjGEOM_BOX,
                size=[0.021, 0.015, 0.036],
                pos=[cv.x + sgn * (cv.width / 2 + 0.02), s.y - cfg.box.inner[1] / 2 - 0.02, 0.006],
                material="stripe",
                contype=0,
                conaffinity=0,
            )

    # boxes (a small pool: one per station plus boxes coming in / leaving)
    box_bodies, box_joints = [], []
    for i in range(cfg.n_boxes):
        b, j = _add_box_body(spec, f"box_{i}", cfg.box, pos=[cv.x, 0, 0.0005])
        box_bodies.append(b)
        box_joints.append(j)

    # cameras (the demo camera frames all stations; box spawn / exit points stay off screen)
    ys = [s.y for s in cfg.stations]
    mid, span = (min(ys) + max(ys)) / 2, max(ys) - min(ys)
    wb.add_camera(name="overview", pos=[2.35, mid - 1.45, 1.35], xyaxes=[0.53, 0.85, 0, -0.36, 0.22, 0.91], fovy=45)
    wb.add_camera(
        name="front", pos=[2.6 + 0.6 * span, mid, 1.25 + 0.3 * span], xyaxes=[0, 1, 0, -0.42, 0, 0.91], fovy=50
    )
    if len(cfg.stations) == 1:
        wb.add_camera(
            name="demo", pos=[2.5, mid - 0.6, 1.4], xyaxes=[0.2631, 0.9648, 0, -0.4344, 0.1185, 0.8929], fovy=32
        )
    else:
        # the whole scene: all four crates, both robots (arms up) and the belt between the outer crates.
        # Fitted so every crate corner, robot top and the belt ends lie inside the 1360 x 1080 scene view
        # with a 40 px margin (view from the belt side, 25 deg toward the first station, 50 deg down).
        d_ = 4.5 + 0.55 * max(span - 2.0, 0.0)
        tgt = np.array([0.35, mid, 0.25])
        az, el = np.radians(-25.0), np.radians(50.0)
        cam = tgt + d_ * np.array([np.cos(el) * np.cos(az), np.cos(el) * np.sin(az), np.sin(el)])
        wb.add_camera(name="demo", **_look_at(cam, tgt), fovy=40)
    for i, s in enumerate(cfg.stations):
        wb.add_camera(name=f"station_{i}", **_look_at([1.9, s.y - 0.35, 1.15], [0.3, s.y, 0.12]), fovy=40)
    wb.add_camera(name="top", pos=[0.35, mid, 2.6 + 1.2 * span], xyaxes=[0, 1, 0, -1, 0, 0], fovy=60)

    # robots
    prefixes = []
    for i, s in enumerate(cfg.stations):
        robot_cls = get_robot_class(s.robot.kind)
        prefixes.append(robot_cls.add_to_spec(spec, s.robot, prefix=f"r{i}_", base_y=s.y))

    return spec, SceneHandles(item_bodies, slot_positions, box_bodies, box_joints, prefixes, crate_frames)


def _look_at(pos, target) -> dict:
    pos, target = np.asarray(pos, float), np.asarray(target, float)
    f = target - pos
    f /= np.linalg.norm(f)
    r = np.cross(f, [0, 0, 1])
    r /= np.linalg.norm(r)
    u = np.cross(r, f)
    return {"pos": pos.tolist(), "xyaxes": [*np.round(r, 4).tolist(), *np.round(u, 4).tolist()]}


def build_model(cfg: SceneConfig) -> tuple[mujoco.MjModel, SceneHandles]:
    spec, handles = build_spec(cfg)
    model = spec.compile()
    return model, handles
