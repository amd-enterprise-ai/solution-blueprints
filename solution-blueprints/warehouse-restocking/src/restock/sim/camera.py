# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Off-screen rendering on a dedicated render thread, from snapshots of the simulation state.

The simulation thread owns the live MjData. It hands a copy (mj_copyData, about 0.1 ms) to the render thread,
which owns the GL context and renders without blocking the physics. Headless machines use EGL
(MUJOCO_GL=egl) or OSMesa (MUJOCO_GL=osmesa). EGL renders on a GPU with a graphics pipeline (AMD Radeon) and falls
back to Mesa's software renderer (llvmpipe) on the CPU; compute-only GPUs (AMD Instinct) cannot render. The render thread reads the shared MjModel; the simulation only
changes visibility flags in it (delivered fruit), which at worst shows one frame early or late.
"""

from __future__ import annotations

import concurrent.futures
import copy
import io
import logging
import os
import queue
import threading
from collections.abc import Callable
from typing import Any

import mujoco
import numpy as np
from PIL import Image

log = logging.getLogger("restock.camera")


def to_jpeg(frame: np.ndarray, quality: int = 80) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(frame).save(buf, format="JPEG", quality=quality)
    return buf.getvalue()


SOFTWARE_RENDERERS = ("llvmpipe", "softpipe", "swrast", "osmesa")


def _pick_egl_device() -> None:
    """Point MuJoCo at the first EGL device that can create an OpenGL context (render thread, before any renderer).

    MuJoCo takes the first device that initialises, but a compute-only GPU (AMD Instinct) initialises and then
    refuses a graphics context, which would stop all rendering. Mesa's software device always comes last.
    """
    if os.environ.get("MUJOCO_GL", "").lower() != "egl" or "MUJOCO_EGL_DEVICE_ID" in os.environ:
        return
    from mujoco import egl  # type: ignore[attr-defined]

    for i in range(len(egl.EGL.eglQueryDevicesEXT())):
        os.environ["MUJOCO_EGL_DEVICE_ID"] = str(i)
        try:
            egl.GLContext(1, 1).free()
            return
        except Exception as e:  # e.g. "radeonsi: can't create a graphics context on a compute chip"
            log.info("EGL device %d cannot render (%s); trying the next one", i, str(e).splitlines()[0][:120])
            if egl.EGL_DISPLAY is not None:
                egl.EGL.eglTerminate(egl.EGL_DISPLAY)
                egl.EGL_DISPLAY = None
    del os.environ["MUJOCO_EGL_DEVICE_ID"]


def _gl_renderer() -> str:
    """Name of the OpenGL renderer of the current context, e.g. "AMD Radeon Pro W7900 (radeonsi, ...)"."""
    from OpenGL import GL, error

    try:
        name = GL.glGetString(GL.GL_RENDERER)
    except error.GLError as e:  # an error flag left by earlier GL calls; the string itself is valid
        name = e.result
    return name.decode() if isinstance(name, bytes) else str(name or "unknown")


def project(glcam, size: tuple[int, int], points: np.ndarray) -> np.ndarray:
    """Pixel (u, v) of world points (N, 3) in an image rendered with the scene camera `glcam` (mjvGLCamera)."""
    pts = np.asarray(points, float).reshape(-1, 3)
    pos, fwd, up = np.array(glcam.pos), np.array(glcam.forward), np.array(glcam.up)
    right = np.cross(fwd, up)
    d = pts - pos
    z = np.maximum(d @ fwd, 1e-9)
    x, y = (d @ right) * glcam.frustum_near / z, (d @ up) * glcam.frustum_near / z
    half_h = (glcam.frustum_top - glcam.frustum_bottom) / 2
    half_w = half_h * size[0] / size[1]  # perspective: the width follows the aspect ratio
    u = (x - (glcam.frustum_center - half_w)) / (2 * half_w) * size[0]
    v = (glcam.frustum_top - y) / (2 * half_h) * size[1]
    return np.stack([u, v], axis=1)


class Cameras:
    def __init__(self, world):
        self.world, self.model = world, world.model
        self.names = [world.model.camera(i).name for i in range(world.model.ncam)]
        self._renderers: dict[tuple[int, int], mujoco.Renderer] = {}
        self.renderer_name: str | None = None  # set by the render thread with the first renderer
        self._jobs: queue.Queue[tuple[Callable[[Cameras], Any], concurrent.futures.Future] | None] = queue.Queue()
        self._thread = threading.Thread(target=self._run, name="restock-render", daemon=True)
        self._thread.start()

    # ---- simulation thread
    def snapshot(self, into: mujoco.MjData | None = None) -> mujoco.MjData:
        """A copy of the live state for the render thread (into a reusable buffer if given)."""
        if into is None:
            return copy.copy(self.world.data)
        mujoco.mj_copyData(into, self.model, self.world.data)
        return into

    # ---- any thread
    def submit(self, fn: Callable[[Cameras], Any]) -> concurrent.futures.Future:
        """Run fn(cameras) on the render thread."""
        fut: concurrent.futures.Future = concurrent.futures.Future()
        self._jobs.put((fn, fut))
        return fut

    def close(self) -> None:
        self._jobs.put(None)

    @property
    def hardware(self) -> bool | None:
        """True when a GPU renders, False for software rendering, None before the first render."""
        if self.renderer_name is None:
            return None
        return not any(s in self.renderer_name.lower() for s in SOFTWARE_RENDERERS)

    # ---- render thread
    def _run(self) -> None:
        try:
            _pick_egl_device()
        except Exception:
            log.exception("could not choose an EGL device; using MuJoCo's default")
        while True:
            job = self._jobs.get()
            if job is None:
                break
            fn, fut = job
            if not fut.set_running_or_notify_cancel():
                continue  # cancelled while queued (a timed-out vision check): nothing waits for it
            try:
                result = fn(self)
            except Exception as e:
                log.exception("render job failed")
                fut.set_exception(e)
            else:
                fut.set_result(result)
        for r in self._renderers.values():
            r.close()

    def _renderer(self, width: int, height: int) -> mujoco.Renderer:
        key = (width, height)
        if key not in self._renderers:
            vis = self.model.vis.global_
            # the model's offscreen buffer limits the render size
            vis.offwidth, vis.offheight = max(vis.offwidth, width), max(vis.offheight, height)
            self._renderers[key] = mujoco.Renderer(self.model, height, width)
            if self.renderer_name is None:
                self.renderer_name = "osmesa" if os.environ.get("MUJOCO_GL") == "osmesa" else _gl_renderer()
                log.info("rendering with %s (%s)", self.renderer_name, "GPU" if self.hardware else "CPU")
        return self._renderers[key]

    def render(
        self, camera: str | mujoco.MjvCamera, size: tuple[int, int], data: mujoco.MjData, effects: bool | None = True
    ) -> np.ndarray:
        """Render one image. `effects`: shadows and reflections; None = only when a GPU renders.

        In software they cost about two thirds of the frame time: the scene is drawn again for every light.
        """
        r = self._renderer(*size)
        on = int(bool(self.hardware) if effects is None else effects)
        r.scene.flags[mujoco.mjtRndFlag.mjRND_SHADOW] = on
        r.scene.flags[mujoco.mjtRndFlag.mjRND_REFLECTION] = on
        r.update_scene(data, camera=camera)
        return r.render().copy()

    @staticmethod
    def look_at(target, distance: float, elevation: float = -89.0, azimuth: float = 180.0) -> mujoco.MjvCamera:
        cam = mujoco.MjvCamera()
        cam.type = mujoco.mjtCamera.mjCAMERA_FREE
        cam.lookat[:] = np.asarray(target, float)
        cam.distance, cam.elevation, cam.azimuth = distance, elevation, azimuth
        return cam

    # The vision checks render without shadows: from above, the hard cast shadows of neighbouring fruit, stems and
    # leaves (and shadow-map speckle in software rendering) look like the dark patches of bruised fruit, and a shadow
    # across a pear can split it into two shapes. The stream keeps its shadows.
    def box_view(self, box, size: tuple[int, int], data: mujoco.MjData) -> np.ndarray:
        """Top-down view into a box on the belt."""
        target = data.xpos[box.body].copy()
        target[2] += self.world.cfg.scene.box.inner[2] / 2
        return self.render(self.look_at(target, 0.42), size, data, effects=False)

    def crate_view(self, item: str, size: tuple[int, int], data: mujoco.MjData) -> np.ndarray | None:
        """Top-down view of the crate that stocks `item` (None for grid trays)."""
        frame = self.world.crate_of(item)
        if frame is None:
            return None
        frame = frame.at(data)
        target = frame.origin() + frame.R @ np.array([0.0, 0.0, 0.04])
        return self.render(self.look_at(target, 1.0), size, data, effects=False)

    def crate_view_points(
        self, item: str, size: tuple[int, int], data: mujoco.MjData, points: np.ndarray, distance: float = 0.6
    ) -> tuple[np.ndarray, np.ndarray] | None:
        """A closer top-down view of the crate of `item`, and the pixel (u, v) of every world point in `points`
        (shape (N, 3)). None for grid trays."""
        frame = self.world.crate_of(item)
        if frame is None:
            return None
        frame = frame.at(data)
        target = frame.origin() + frame.R @ np.array([0.0, 0.0, 0.04])
        img = self.render(self.look_at(target, distance), size, data, effects=False)
        cams = self._renderer(*size).scene.camera
        # the scene holds two eye cameras, half the stereo eye distance to either side: use their average
        return img, project(mujoco.mjv_averageCamera(cams[0], cams[1]), size, points)

    def station_view(self, station_index: int, size: tuple[int, int], data: mujoco.MjData) -> np.ndarray:
        return self.render(f"station_{station_index}", size, data)
