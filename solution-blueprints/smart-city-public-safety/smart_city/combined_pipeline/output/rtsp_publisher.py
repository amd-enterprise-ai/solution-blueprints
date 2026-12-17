# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

import logging
import math
import os
import queue
import subprocess
import threading
import time
from typing import Optional

import numpy as np

logger = logging.getLogger(__name__)

_WRITE_STALL_TIMEOUT_S = 5.0
# Frames arrive at the source clip's rate, which can be below the output fps, minus any the
# worker skips, but the encoder stamps them by count at the output fps. The writer holds that
# count within this many frames of the wall clock, repeating a frame when the stream falls
# behind and skipping one when it runs ahead. The slack exceeds normal arrival jitter, so a
# steady stream passes through unchanged.
_CLOCK_SLACK_FRAMES = 2
# A longer gap restarts the count instead of being filled with repeated frames.
_MAX_FILL_S = 5.0

# Smallest and largest fraction of the rendered frame that OUTPUT_SCALE may select.
_MIN_OUTPUT_SCALE = 0.25
_MAX_OUTPUT_SCALE = 1.0


def _output_scale() -> float:
    """Fraction of the rendered frame size to publish, from OUTPUT_SCALE.

    Every viewer downloads each stream it has on screen, so the published size sets how
    much bandwidth a dashboard full of tiles needs. Unset or unparsable publishes at full
    size.
    """
    try:
        scale = float(os.environ.get("OUTPUT_SCALE", "") or _MAX_OUTPUT_SCALE)
    except ValueError:
        return _MAX_OUTPUT_SCALE
    return min(_MAX_OUTPUT_SCALE, max(_MIN_OUTPUT_SCALE, scale))


def published_size(width: int, height: int) -> tuple[int, int]:
    """Frame size after OUTPUT_SCALE. Both sides stay even, which yuv420p requires."""
    scale = _output_scale()
    return max(2, int(width * scale) // 2 * 2), max(2, int(height * scale) // 2 * 2)


def _build_encoder_cmd(rtsp_url: str, width: int, height: int, fps: int) -> list[str]:
    """Command line of the process that encodes raw RGB frames from stdin and publishes them.

    GStreamer scales the frames, encodes them with OpenH264 and sends the stream to the RTSP
    server. rawvideoparse stamps the frames by count at fps; the publisher's writer keeps that
    count on the wall clock.
    """
    key_interval = max(1, fps)
    # Bitrate scales with the published frame area, clamped to 300-2000 kb/s. The cap keeps the
    # output within what WebRTC readers can take when many streams are watched at once. The
    # floor is only reached by frames OUTPUT_SCALE has shrunk; a full-size frame sits above it.
    out_width, out_height = published_size(width, height)
    target_kbps = max(300, min(2000, out_width * out_height // 250))
    max_kbps = int(target_kbps * 1.5)
    return [
        "gst-launch-1.0",
        "--quiet",
        # One read takes a whole frame when the pipe holds one.
        "fdsrc",
        "fd=0",
        f"blocksize={width * height * 3}",
        "!",
        "rawvideoparse",
        "format=rgb",
        f"width={width}",
        f"height={height}",
        f"framerate={fps}/1",
        "!",
        "videoconvertscale",
        "!",
        f"video/x-raw,format=I420,width={out_width},height={out_height}",
        "!",
        # Constrained Baseline without B-frames, which WebRTC readers need. One thread per
        # stream: the encoder otherwise starts one for every CPU of the node. A keyframe every
        # second, at a fixed interval, lets the RTSP server cut one-second HLS segments.
        "openh264enc",
        "complexity=low",
        "rate-control=bitrate",
        f"bitrate={target_kbps * 1000}",
        f"max-bitrate={max_kbps * 1000}",
        f"gop-size={key_interval}",
        "scene-change-detection=false",
        "multi-thread=1",
        "!",
        # Repeats the stream's parameter sets with every keyframe for readers that join late.
        "h264parse",
        "config-interval=-1",
        "!",
        "rtspclientsink",
        f"location={rtsp_url}",
        "protocols=tcp",
    ]


class _FrameClock:
    """Counts the frames written to the encoder against the wall clock."""

    def __init__(self, fps: int) -> None:
        self._fps = max(1, fps)
        self._start: float | None = None
        self._written = 0

    def copies(self, now: float) -> int:
        """Return how many times to write the frame that arrived at now; 0 skips it."""
        if self._start is None:
            self._start = now
        lag = (now - self._start) * self._fps - self._written
        if lag > _MAX_FILL_S * self._fps:
            self._start, lag = now - self._written / self._fps, 0.0
        if lag < -_CLOCK_SLACK_FRAMES:
            return 0
        copies = 1 + max(0, math.ceil(lag - _CLOCK_SLACK_FRAMES))
        self._written += copies
        return copies


class RtspPublisher:
    """Per-stream GStreamer process that encodes raw RGB frames and publishes them over RTSP."""

    def __init__(self, rtsp_url: str, width: int, height: int, fps: int) -> None:
        self.rtsp_url = rtsp_url
        self._fps = fps
        cmd = _build_encoder_cmd(rtsp_url, width, height, fps)
        self._proc: Optional[subprocess.Popen] = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        self._write_error: Exception | None = None
        self._write_started_at: float | None = None
        self._stopping = False
        self._frames: "queue.Queue[bytes | None]" = queue.Queue(maxsize=1)
        self._writer = threading.Thread(target=self._drain_frames, daemon=True)
        self._writer.start()
        self._stderr_reader = threading.Thread(target=self._log_stderr, args=(self._proc,), daemon=True)
        self._stderr_reader.start()

    def _log_stderr(self, proc: subprocess.Popen) -> None:
        """Forward the encoder's stderr lines to the Python logger at WARNING level."""
        if proc.stderr is None:
            return
        try:
            for line in proc.stderr:
                if self._stopping:
                    return
                stripped = line.rstrip()
                if stripped:
                    logger.warning(
                        "encoder [%s]: %s",
                        self.rtsp_url,
                        stripped.decode("utf-8", errors="replace"),
                    )
        except (ValueError, OSError):
            # stderr was closed by stop(); nothing further to forward.
            return

    def _drain_frames(self) -> None:
        """Drain frames from the queue to the encoder process."""
        clock = _FrameClock(self._fps)
        while True:
            payload = self._frames.get()
            if payload is None or self._stopping:
                return
            if self._proc is None or self._proc.stdin is None:
                return
            try:
                for _ in range(clock.copies(time.monotonic())):
                    self._write_started_at = time.monotonic()
                    self._proc.stdin.write(payload)
                    self._proc.stdin.flush()
            except Exception as exc:
                self._write_error = exc
                return
            finally:
                self._write_started_at = None

    def write(self, frame: np.ndarray) -> None:
        """Queue a frame for the encoder, replacing one it has not taken yet.

        Raises RuntimeError once the encoder has exited, failed a write or stalled.
        """
        if self._proc is None or self._proc.stdin is None:
            raise RuntimeError("publisher not started")
        returncode = self._proc.poll()
        if returncode is not None:
            raise RuntimeError(f"publisher exited with code {returncode}")
        if self._write_error is not None:
            raise RuntimeError("publisher write failed") from self._write_error
        # Read once: the writer thread sets it back to None when its write returns.
        write_started_at = self._write_started_at
        if write_started_at is not None and time.monotonic() - write_started_at > _WRITE_STALL_TIMEOUT_S:
            raise RuntimeError("publisher write stalled")
        payload = np.ascontiguousarray(frame).tobytes()
        # Drop the oldest frame if the encoder can't keep up
        try:
            self._frames.put_nowait(payload)
        except queue.Full:
            try:
                self._frames.get_nowait()
            except queue.Empty:
                # The writer has already taken the queued frame.
                pass
            self._frames.put_nowait(payload)

    def stop(self) -> None:
        """Stop the publisher and release its process and both threads.

        A writer blocked inside ``stdin.write()`` holds the stream lock, so stdin cannot be
        closed under it. Signalling the process fails that write with EPIPE and lets both
        threads be joined.
        """
        proc = self._proc
        if proc is None:
            return
        self._stopping = True
        self._proc = None

        # Wake the writer even if the queue is already full.
        try:
            self._frames.put_nowait(None)
        except queue.Full:
            try:
                self._frames.get_nowait()
            except queue.Empty:
                # The writer has already taken the queued frame.
                pass
            try:
                self._frames.put_nowait(None)
            except queue.Full:
                # Another frame is queued. The writer still stops, on _stopping.
                pass

        self._writer.join(timeout=1)
        writer_parked = self._writer.is_alive()

        # Only let the encoder drain and exit on its own when nothing is mid-write.
        if not writer_parked:
            if proc.stdin is not None and not proc.stdin.closed:
                try:
                    proc.stdin.close()
                except (OSError, ValueError):
                    # Already closed, or the encoder exited and the pipe is broken.
                    pass
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                # Still running, so it is signalled below.
                pass

        if proc.poll() is None:
            for signal_process in (proc.terminate, proc.kill):
                try:
                    signal_process()
                except OSError:
                    # The process has already exited.
                    pass
                try:
                    proc.wait(timeout=2)
                    break
                except subprocess.TimeoutExpired:
                    continue
            else:
                logger.warning("encoder [%s] survived SIGKILL", self.rtsp_url)

        for thread, label in ((self._writer, "writer"), (self._stderr_reader, "stderr")):
            thread.join(timeout=2)
            if thread.is_alive():
                logger.warning("encoder [%s] %s thread did not exit", self.rtsp_url, label)

        # Safe only once the owning thread is gone, for the lock reason above.
        if not self._writer.is_alive() and proc.stdin is not None and not proc.stdin.closed:
            try:
                proc.stdin.close()
            except (OSError, ValueError):
                # Already closed, or the encoder exited and the pipe is broken.
                pass
        if not self._stderr_reader.is_alive() and proc.stderr is not None and not proc.stderr.closed:
            try:
                proc.stderr.close()
            except (OSError, ValueError):
                # The descriptor is already closed.
                pass
