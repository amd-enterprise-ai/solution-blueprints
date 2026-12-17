# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Publishes the demo videos to the RTSP server as cameras that never end.

Each camera is one GStreamer pipeline that reads a video file and sends its H.264 stream to
the RTSP server as it is, without decoding it. A file plays as one segment, and when the
segment is done the pipeline seeks back to the start without flushing, so the stream's
timestamps keep counting and readers see one continuous stream.

Environment: STREAM_COUNT cameras are published as INPUT_BASE_RTSP1 .. INPUT_BASE_RTSPn from
the .mp4 files in VIDEO_DIR, taken in name order and repeated when there are fewer files than
cameras. REALTIME_INPUT=0 sends each file as fast as it can be read instead of at its own
frame rate. `publish_input_rtsp.py healthcheck` exits 0 while every camera is publishing.
"""

import logging
import os
import signal
import sys
import time
from pathlib import Path

import gi

gi.require_version("Gst", "1.0")
from gi.repository import GLib, Gst  # noqa: E402

logger = logging.getLogger("publish_input_rtsp")

READY_FILE = Path(os.environ.get("READY_FILE", "/tmp/rtsp-publisher-ready"))
# How often the cameras are checked, and how old the ready file may be for the health check.
_CHECK_INTERVAL_S = 10
_READY_MAX_AGE_S = 60
_RETRY_DELAY_S = 2

_LOOP = Gst.SeekFlags.SEGMENT
_FIRST_LOOP = Gst.SeekFlags.SEGMENT | Gst.SeekFlags.FLUSH


class Camera:
    """One video file published as one RTSP stream, over and over."""

    def __init__(self, name: str, video: Path, url: str, realtime: bool) -> None:
        self.name = name
        self._video = video
        self._url = url
        self._realtime = realtime
        self._pipeline: Gst.Pipeline | None = None
        self._demux: Gst.Element | None = None
        self._position = -1
        self._loops = 0
        self._retry_pending = False

    def start(self) -> None:
        # clocksync releases each frame at its timestamp, which is what paces the stream.
        pace = "clocksync ! " if self._realtime else ""
        self._pipeline = Gst.parse_launch(
            f'filesrc location="{self._video}" ! qtdemux name=demux demux.video_0 ! queue ! {pace}'
            f"rtspclientsink location={self._url} protocols=tcp"
        )
        self._demux = self._pipeline.get_by_name("demux")
        # The demuxer takes a seek only once it has read the file's index.
        self._demux.connect("no-more-pads", lambda _demux: GLib.idle_add(self._seek, _FIRST_LOOP))
        bus = self._pipeline.get_bus()
        bus.add_signal_watch()
        bus.connect("message", self._on_message)
        self._position = -1
        self._loops = 0
        self._pipeline.set_state(Gst.State.PLAYING)

    def stop(self) -> None:
        if self._pipeline is None:
            return
        self._pipeline.get_bus().remove_signal_watch()
        self._pipeline.set_state(Gst.State.NULL)
        self._pipeline = None
        self._demux = None

    def _seek(self, flags: Gst.SeekFlags) -> bool:
        if self._demux is not None:
            self._demux.seek(1.0, Gst.Format.TIME, flags, Gst.SeekType.SET, 0, Gst.SeekType.NONE, -1)
        return GLib.SOURCE_REMOVE

    def _on_message(self, _bus: Gst.Bus, message: Gst.Message) -> None:
        if message.type == Gst.MessageType.SEGMENT_DONE:
            self._loops += 1
            self._seek(_LOOP)
        elif message.type == Gst.MessageType.ERROR:
            error, _debug = message.parse_error()
            self._retry(error.message)
        elif message.type == Gst.MessageType.EOS:
            self._retry("the stream ended")

    def _retry(self, reason: str) -> None:
        if self._retry_pending:
            return
        logger.warning("%s stopped (%s); retrying in %d s", self.name, reason, _RETRY_DELAY_S)
        self._retry_pending = True
        self.stop()
        GLib.timeout_add_seconds(_RETRY_DELAY_S, self._restart)

    def _restart(self) -> bool:
        self._retry_pending = False
        try:
            self.start()
        except GLib.Error as exc:
            self._retry(exc.message)
        return GLib.SOURCE_REMOVE

    def progressed(self) -> bool:
        """Whether the camera has moved on in its file, or started it again, since the last call."""
        if self._demux is None:
            return False
        ok, position = self._demux.query_position(Gst.Format.TIME)
        moved = ok and (position != self._position or self._loops > 0)
        self._position = position if ok else -1
        self._loops = 0
        return bool(moved)


def healthcheck() -> int:
    try:
        age = time.time() - READY_FILE.stat().st_mtime
    except OSError:
        return 1
    return 0 if age < _READY_MAX_AGE_S else 1


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="[%(name)s] %(message)s", stream=sys.stdout)
    count = int(os.environ["STREAM_COUNT"])
    video_dir = Path(os.environ.get("VIDEO_DIR", "/videos"))
    base_url = os.environ.get("INPUT_BASE_RTSP", "rtsp://mediamtx:8554/cam")
    realtime = os.environ.get("REALTIME_INPUT", "1") == "1"

    videos = sorted(video_dir.glob("*.mp4"))
    if not videos:
        logger.error("no mp4 files found in %s", video_dir)
        return 1
    READY_FILE.unlink(missing_ok=True)
    logger.info("publishing %d streams from %d video file(s)", count, len(videos))

    Gst.init(None)
    cameras = []
    for index in range(1, count + 1):
        video = videos[(index - 1) % len(videos)]
        camera = Camera(f"cam{index}", video, f"{base_url}{index}", realtime)
        camera.start()
        cameras.append(camera)
        logger.info("cam%d <- %s", index, video.name)

    loop = GLib.MainLoop()
    publishing = -1

    def check() -> bool:
        nonlocal publishing
        now = sum(1 for camera in cameras if camera.progressed())
        if now != publishing:
            publishing = now
            logger.info("%d of %d RTSP streams are publishing", now, count)
        if now == count:
            READY_FILE.touch()
        return GLib.SOURCE_CONTINUE

    def shut_down() -> bool:
        loop.quit()
        return GLib.SOURCE_REMOVE

    GLib.timeout_add_seconds(_CHECK_INTERVAL_S, check)
    for number in (signal.SIGTERM, signal.SIGINT):
        GLib.unix_signal_add(GLib.PRIORITY_HIGH, number, shut_down)
    loop.run()

    for camera in cameras:
        camera.stop()
    READY_FILE.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    sys.exit(healthcheck() if sys.argv[1:] == ["healthcheck"] else main())
