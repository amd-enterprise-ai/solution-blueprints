# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Live camera stream for the web UI (MJPEG).

While at least one browser watches, the simulation thread copies its state at `stream_fps` (wall clock) and the
render thread draws the frame from that copy. In software rendering the stream drops shadows and reflections and
runs at a lower rate, so it does not take the CPU from the physics. JPEG encoding runs on the network side, once per new frame, shared
by every viewer.
"""

from __future__ import annotations

import asyncio
import threading
import time

import mujoco
import numpy as np
from PIL import Image
from restock.sim.camera import Cameras, to_jpeg
from restock.sim.overlay import OverlayRenderer, OverlayState

PANEL_SCENE = (1360, 1080)  # scene size next to the order / stock panel (the panel is 560 x 1080)


class FrameStreamer:
    def __init__(self, rt, cameras: Cameras):
        cfg = rt.cfg.web
        self.rt, self.cameras = rt, cameras
        self.size, self.quality = tuple(cfg.stream_size), cfg.jpeg_quality
        self._fps = cfg.stream_fps
        mode = str(cfg.stream_effects).lower()
        if mode not in ("auto", "on", "off"):
            raise ValueError(f"web.stream_effects must be auto, on or off, not {cfg.stream_effects!r}")
        self.effects: bool | None = None if mode == "auto" else mode == "on"
        self.camera = cfg.camera if cfg.camera in cameras.names else cameras.names[0]
        self.panel = cfg.panel
        self.viewers = 0
        self._lock = threading.Lock()
        self._frame: np.ndarray | None = None
        self._seq = 0
        self._jpeg: tuple[int, bytes] = (-1, b"")
        self._next = 0.0
        self._buf = mujoco.MjData(rt.world.model)
        self._inflight = False  # a frame is being rendered from _buf
        w = rt.world
        self.overlay = OverlayState(list(w.items), stations=[s.name for s in w.stations])
        self.overlay.caption = "Waiting for orders"
        self.overlay.stock = w.stock()
        self.renderer = OverlayRenderer(width=560, height=1080)
        rt.add_listener(self.overlay.on_event)
        rt.command_hooks.append(lambda msg: self.overlay.on_command(msg, rt.world.time))
        rt.reply_hooks.append(lambda msg: self.overlay.on_reply(msg, rt.world.time))
        rt.frame_hooks.append(self.capture)

    @property
    def fps(self) -> float:
        if self._fps > 0:
            return self._fps
        return 20.0 if self.cameras.hardware else 8.0

    # ---- simulation thread
    def capture(self, rt) -> None:
        if self.viewers <= 0 or self._inflight:
            return
        now = time.perf_counter()
        if now < self._next:
            return
        self._next = now + 1.0 / max(self.fps, 0.5)
        self.overlay.now = rt.world.time
        self.cameras.snapshot(self._buf)
        self._inflight = True
        self.cameras.submit(self._draw)

    # ---- render thread
    def _draw(self, cameras: Cameras) -> None:
        try:
            if self.panel:
                frame = self.renderer.compose(
                    cameras.render(self.camera, PANEL_SCENE, self._buf, self.effects), self.overlay
                )
            else:
                img = Image.fromarray(cameras.render(self.camera, self.size, self._buf, self.effects))
                self.renderer.caption(img, self.overlay)
                frame = np.asarray(img)
            with self._lock:
                self._frame, self._seq = frame, self._seq + 1
        finally:
            self._inflight = False

    # ---- network side
    def set_view(self, camera: str | None = None, panel: bool | None = None) -> None:
        if camera is not None:
            if camera not in self.cameras.names:
                raise ValueError(f"unknown camera {camera!r}; known: {self.cameras.names}")
            self.camera = camera
        if panel is not None:
            self.panel = bool(panel)
        self._next = 0.0  # draw the new view on the next simulation frame instead of waiting for the frame timer

    def latest_jpeg(self) -> tuple[int, bytes] | None:
        with self._lock:
            frame, seq = self._frame, self._seq
            if frame is None:
                return None
            if self._jpeg[0] == seq:
                return self._jpeg
        if frame.shape[1] > 1280:  # 1920 x 1080 with the panel: send 1280 x 720
            frame = np.asarray(Image.fromarray(frame).resize((1280, 720)))
        jpeg = (seq, to_jpeg(frame, self.quality))
        with self._lock:
            self._jpeg = jpeg
        return jpeg

    async def frames(self):
        """Yield new JPEG frames for one viewer until it disconnects."""
        self.viewers += 1
        loop = asyncio.get_running_loop()
        last = -1
        try:
            while True:
                got = await loop.run_in_executor(None, self.latest_jpeg)
                if got is not None and got[0] != last:
                    last = got[0]
                    yield got[1]
                await asyncio.sleep(0.5 / max(self.fps, 0.5))
        finally:
            self.viewers -= 1
