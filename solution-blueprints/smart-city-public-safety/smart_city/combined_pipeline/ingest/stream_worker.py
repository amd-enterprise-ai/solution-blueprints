# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Per-camera process: decodes the RTSP input, submits frames for detection and density, and
publishes the annotated output.
"""

from __future__ import annotations

import faulthandler
import logging
import queue
import time
from collections import deque
from multiprocessing import Queue
from multiprocessing.synchronize import Event
from typing import Any, Optional

import numpy as np
from combined_pipeline.inference.preprocess import frame_to_infer_plane
from combined_pipeline.inference.vocabulary import CLASS_IDS
from combined_pipeline.ingest.rtsp_source import RtspSource, pick_decoder
from combined_pipeline.ipc.frame_store import attach_frame_store, global_slot
from combined_pipeline.ipc.messages import InferJob, InferResult, payload_to_result
from combined_pipeline.output.rtsp_publisher import RtspPublisher
from combined_pipeline.overlay.renderer import (
    blend_heatmap_over_frame,
    compute_density_heatmap_rgb,
    density_tile,
    draw_detections,
)

logger = logging.getLogger(__name__)

# The crowd count covers people only; other detected classes are drawn and included in det_count.
_PERSON_CLASS_ID = CLASS_IDS["person"]

# Tokens the output-rate bucket can hold, so frames that arrive slightly early or back to back
# are still published while the long-run rate stays at the configured fps.
_OUTPUT_BURST_FRAMES = 2.0


def should_submit_density_frame(seq: int, cadence: int) -> bool:
    """Return whether this frame should be sent to density inference."""
    return seq % max(1, cadence) == 0


def take_output_token(tokens: float, refilled_at: float | None, now: float, fps: int) -> tuple[bool, float]:
    """Refill the output-rate bucket at fps and spend a token if one is available.

    Returns whether to publish this frame and the tokens left. fps <= 0 disables the cap.
    """
    if fps <= 0:
        return True, tokens
    if refilled_at is not None:
        tokens = min(_OUTPUT_BURST_FRAMES, tokens + (now - refilled_at) * fps)
    if tokens < 1.0:
        return False, tokens
    return True, tokens - 1.0


def run_stream_worker(
    stream_id: int,
    input_rtsp: str,
    # Output RTSP endpoints
    detection_rtsp: str,  # detections only; density streams use it until density arrives
    paired_rtsp: str,  # detections and density side by side (density streams)
    physical_gpu_id: int,
    slots_per_stream: int,
    num_global_slots: int,
    infer_shm_name: str,
    full_w: int,
    full_h: int,
    infer_w: int,
    infer_h: int,
    infer_dtype_str: str,
    job_queue: Queue,
    result_queue: Queue,
    stop_event: Event,
    output_fps: int,
    decode_mode: str,
    # Density path - both None for detection-only streams
    density_in_queue: Optional[Queue],
    density_out_queue: Optional[Queue],
    density_frame_interval: int = 1,
    density_infer_w: int = 0,
    density_infer_h: int = 0,
    vaapi_device: Optional[str] = None,
    hw_decode_stagger_ms: int = 0,
    # Shared stats dict (multiprocessing Manager dict) updated with live metrics
    shared_stats: Optional[Any] = None,
) -> None:
    faulthandler.enable()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    )

    is_density_stream = density_in_queue is not None and density_out_queue is not None
    if is_density_stream and (density_infer_w <= 0 or density_infer_h <= 0):
        raise ValueError(f"stream_id={stream_id}: density streams need the density model's input size")

    infer_dtype = np.dtype(infer_dtype_str)
    store = attach_frame_store(
        infer_shm_name=infer_shm_name,
        num_slots=num_global_slots,
        infer_height=infer_h,
        infer_width=infer_w,
        infer_dtype=infer_dtype,
    )

    # Adds stream_id * hw_decode_stagger_ms to the orchestrator's spawn interval before VA-API init.
    if hw_decode_stagger_ms > 0 and decode_mode == "hardware":
        stagger_s = (stream_id * hw_decode_stagger_ms) / 1000.0
        if stagger_s > 0:
            logger.info("Stream %d: staggering VA-API init by %.1fs", stream_id, stagger_s)
            time.sleep(stagger_s)

    decoder = pick_decoder(decode_mode=decode_mode, vaapi_device=vaapi_device)
    logger.info("Stream %d: using decoder %s", stream_id, decoder)
    source = RtspSource(input_rtsp, decoder, width=full_w, height=full_h)
    source.start()

    # For density streams: single paired publisher (2*full_w x full_h)
    # For non-density streams: detection-only publisher (full_w x full_h)
    detection_publisher: RtspPublisher | None = None
    paired_publisher: RtspPublisher | None = None

    # Video is published at the output rate whether or not detection keeps up: each frame is
    # drawn with the latest detections. A frame goes to the detector only when this stream has
    # none in flight, which keeps the detector's queue short so boxes come from a recent frame;
    # with many streams there are still enough jobs waiting to fill the detector's batches.
    _MAX_DETECTIONS_IN_FLIGHT = 1
    # Boxes older than this are not drawn.
    _MAX_BOX_AGE_S = 2.0
    seq = 0
    in_flight = 0
    latest_result: InferResult | None = None
    latest_result_at = 0.0

    # Latency percentiles are logged for stream 0 only.
    _lat_samples: deque[float] = deque(maxlen=600)
    _lat_log_interval = 300  # log percentiles every N detection results
    _lat_frame_count = 0

    # FPS / metadata tracker.  shared_stats is refreshed on a wall-clock interval
    # rather than every N frames so the cadence does not depend on stream fps: a
    # stream that is still publishing always stamps a recent updated_at, and one
    # that stalls stops stamping, which is what the API derives liveness from.
    _fps_window: deque[float] = deque(maxlen=120)  # publish timestamps
    _latest_count: int = 0
    _latest_latency_ms: float = 0.0
    _STATS_UPDATE_INTERVAL_S = 2.0
    _last_stats_push_at: float = 0.0
    _output_tokens = _OUTPUT_BURST_FRAMES
    _output_tokens_at: float | None = None

    # After this many restarts in a row without recovering, the stream is reported OFFLINE
    # and publishes nothing more until the pipeline restarts. The liveness probe restarts
    # the pipeline once no stream is live. The first writes to a new encoder succeed even
    # when it is about to exit, so a restart counts as recovered only once it has kept
    # working for _PUBLISH_RECOVERY_S.
    _MAX_CONSECUTIVE_PUBLISH_FAILURES = 5
    _PUBLISH_RECOVERY_S = 10.0
    _consecutive_publish_failures = 0
    _last_publisher_restart_at = 0.0
    _publish_failed = False

    # The input side reconnects indefinitely. rtspsrc posts a bus error for some drops and
    # stops delivering without one for others, so this many empty reads in a row also count
    # as a drop. A read waits up to 1 s for a frame.
    _READS_BEFORE_RECONNECT = 10
    _RECONNECT_BACKOFF_S = 2.0  # minimum time between reconnect attempts
    _reads_since_frame = 0
    _last_reconnect_at: float | None = None

    # Exponential moving average of the density count (alpha 0.3), for display and stats only.
    _COUNT_EMA_ALPHA = 0.3
    latest_density_map: np.ndarray | None = None
    latest_density_count: float = 0.0  # EMA-smoothed, for display

    # Heatmap panel for the last density map, rebuilt only when the map changes because density
    # updates less often than detection. Holding the source array, not its id(), keeps the
    # identity check valid.
    _cached_heatmap_rgb: np.ndarray | None = None
    _cached_heatmap_source: np.ndarray | None = None

    def _poll_density() -> None:
        """Apply every density result that has arrived; each comes from an earlier frame."""
        nonlocal latest_density_map, latest_density_count
        if not is_density_stream:
            return
        try:
            while True:
                _d_seq, d_map, d_count = density_out_queue.get_nowait()  # type: ignore[union-attr]
                if latest_density_map is None:
                    latest_density_count = d_count
                else:
                    latest_density_count = _COUNT_EMA_ALPHA * d_count + (1.0 - _COUNT_EMA_ALPHA) * latest_density_count
                latest_density_map = d_map
        except queue.Empty:
            pass

    def _get_publisher(rtsp_url: str, width: int = full_w) -> RtspPublisher:
        return RtspPublisher(rtsp_url, width, full_h, output_fps)

    def _mark_publish_failure(reason: str) -> None:
        """Record that this stream can no longer deliver output frames."""
        nonlocal _publish_failed
        if _publish_failed:
            return
        _publish_failed = True
        logger.error("stream_id=%d: %s, marking stream OFFLINE", stream_id, reason)
        if shared_stats is not None:
            try:
                shared_stats[stream_id] = {
                    "count": _latest_count,
                    "paired_published": False,
                    "fps": 0.0,
                    "latency_ms": round(_latest_latency_ms, 1),
                    "status": "OFFLINE",
                    "updated_at": time.time(),
                }
            except Exception:
                logger.debug("stream_id=%d: shared_stats unavailable", stream_id, exc_info=True)

    def _reconnect_source(reason: str) -> None:
        """Rebuild the input pipeline after the stream stops arriving."""
        nonlocal _reads_since_frame, _last_reconnect_at
        _reads_since_frame = 0
        if _last_reconnect_at is not None:
            wait = _RECONNECT_BACKOFF_S - (time.monotonic() - _last_reconnect_at)
            if wait > 0:
                time.sleep(wait)
        _last_reconnect_at = time.monotonic()
        logger.warning("stream_id=%d: input stalled (%s), reconnecting", stream_id, reason)
        try:
            source.restart()
        except Exception:
            logger.warning("stream_id=%d: input reconnect failed, will retry", stream_id, exc_info=True)

    def _restart_publisher(
        publisher: RtspPublisher | None,
        rtsp_url: str,
        label: str,
        width: int = full_w,
    ) -> RtspPublisher | None:
        """Replace a dead publisher, or give up once the restart budget is spent.

        The dead publisher is always stopped first so its encoder process and both of
        its threads are released before a replacement is created.
        """
        nonlocal _consecutive_publish_failures, _last_publisher_restart_at
        if publisher is not None:
            try:
                publisher.stop()
            except Exception:
                logger.debug("stream_id=%d: error stopping %s publisher", stream_id, label, exc_info=True)
        if _consecutive_publish_failures >= _MAX_CONSECUTIVE_PUBLISH_FAILURES:
            _mark_publish_failure(
                f"{label} publisher failed {_consecutive_publish_failures} times in a row without recovering"
            )
            return None
        _consecutive_publish_failures += 1
        logger.warning(
            "stream_id=%d: %s publisher died, consecutive failure %d/%d",
            stream_id,
            label,
            _consecutive_publish_failures,
            _MAX_CONSECUTIVE_PUBLISH_FAILURES,
        )
        time.sleep(0.5 + stream_id * 0.02)
        _last_publisher_restart_at = time.monotonic()
        return _get_publisher(rtsp_url, width=width)

    def _note_publish_success() -> None:
        """Clear the failure budget once a restarted publisher has stayed up."""
        nonlocal _consecutive_publish_failures
        if not _consecutive_publish_failures:
            return
        if time.monotonic() - _last_publisher_restart_at < _PUBLISH_RECOVERY_S:
            return
        logger.info(
            "stream_id=%d: publisher recovered after %d consecutive failure(s)",
            stream_id,
            _consecutive_publish_failures,
        )
        _consecutive_publish_failures = 0

    def _publish(
        publisher: RtspPublisher | None,
        frame: np.ndarray,
        rtsp_url: str,
        label: str,
        width: int = full_w,
    ) -> tuple[RtspPublisher | None, bool]:
        """Write frame, replacing the publisher if its encoder has died.

        Returns the publisher to keep and whether the frame was written.
        """
        if publisher is None:
            publisher = _get_publisher(rtsp_url, width=width)
        try:
            publisher.write(frame)
        except RuntimeError:
            publisher = _restart_publisher(publisher, rtsp_url, label, width=width)
            if publisher is None:
                return None, False
            try:
                publisher.write(frame)
            except RuntimeError:
                return publisher, False
        _note_publish_success()
        return publisher, True

    def _handle_result(r: InferResult) -> None:
        """Make a detection result the latest for this stream."""
        nonlocal in_flight, latest_result, latest_result_at, _lat_frame_count, _latest_latency_ms
        in_flight -= 1
        latest_result = r
        latest_result_at = time.monotonic()
        if r.ts_ns <= 0:
            return
        # Latency from job submission to result.
        lat_ms = (time.time_ns() - r.ts_ns) / 1_000_000.0
        _latest_latency_ms = lat_ms
        if stream_id != 0:
            return
        _lat_samples.append(lat_ms)
        _lat_frame_count += 1
        if _lat_frame_count % _lat_log_interval == 0 and len(_lat_samples) >= 10:
            sorted_s = sorted(_lat_samples)
            n = len(sorted_s)
            logger.info(
                "LATENCY stream=0 results=%d  min=%.1fms  p50=%.1fms  p95=%.1fms  p99=%.1fms  max=%.1fms",
                _lat_frame_count,
                sorted_s[0],
                sorted_s[int(n * 0.50)],
                sorted_s[int(n * 0.95)],
                sorted_s[int(n * 0.99)],
                sorted_s[-1],
            )

    def _drain_results() -> None:
        """Apply every detection and density result that has arrived, without blocking."""
        try:
            while True:
                _handle_result(payload_to_result(result_queue.get_nowait()))
        except queue.Empty:
            pass
        _poll_density()

    def _render_and_publish(frame: np.ndarray) -> None:
        """Draw the latest detections, and density on density streams, onto frame and publish it."""
        nonlocal detection_publisher, paired_publisher
        nonlocal _latest_count, _last_stats_push_at
        nonlocal _cached_heatmap_rgb, _cached_heatmap_source
        nonlocal _output_tokens, _output_tokens_at

        # Once the restart budget is spent this stream stops publishing.
        if _publish_failed:
            return

        now = time.monotonic()
        publish_due, _output_tokens = take_output_token(_output_tokens, _output_tokens_at, now, output_fps)
        _output_tokens_at = now
        if not publish_due:
            return

        latest_detections = latest_result.detections if latest_result is not None else []
        drawn = latest_detections if now - latest_result_at <= _MAX_BOX_AGE_S else []

        # At its input size DM-Count misses people in sparse scenes, and the detector misses
        # people in dense crowds, so a density stream reports the larger of the two.
        persons = sum(1 for d in drawn if d.class_id == _PERSON_CLASS_ID)
        if is_density_stream and latest_density_map is not None:
            _latest_count = max(persons, int(round(latest_density_count)))
        else:
            _latest_count = persons

        detection_frame = frame.copy()
        draw_detections(detection_frame, drawn, count_label=f"det:{len(drawn)}")

        if is_density_stream and latest_density_map is not None:
            # Density streams with density data: publish paired (detections | density)
            if _cached_heatmap_rgb is None or _cached_heatmap_source is not latest_density_map:
                _cached_heatmap_rgb = compute_density_heatmap_rgb(latest_density_map, full_h, full_w)
                _cached_heatmap_source = latest_density_map
            density_frame = blend_heatmap_over_frame(frame, _cached_heatmap_rgb, alpha=0.55)
            paired_frame = np.hstack([detection_frame, density_frame])

            # Close the detection publisher used during warmup
            if detection_publisher is not None:
                try:
                    detection_publisher.stop()
                except Exception:
                    # Best-effort stop; the publisher is being discarded anyway.
                    pass
                detection_publisher = None

            paired_publisher, published = _publish(
                paired_publisher,
                paired_frame,
                paired_rtsp,
                "paired",
                width=full_w * 2,
            )
        else:
            # Detection only: non-density streams OR density streams during warmup
            detection_publisher, published = _publish(
                detection_publisher,
                detection_frame,
                detection_rtsp,
                "detection",
            )

        if not published:
            return
        _fps_window.append(time.monotonic())

        # updated_at is what the API and the liveness probe use to tell a live stream from a
        # dead one, so it is stamped only after a frame has been published.
        if shared_stats is not None and not _publish_failed:
            _stats_now = time.time()
            if _stats_now - _last_stats_push_at >= _STATS_UPDATE_INTERVAL_S:
                _last_stats_push_at = _stats_now
                window = list(_fps_window)
                if len(window) >= 2:
                    elapsed = window[-1] - window[0]
                    fps = round((len(window) - 1) / elapsed, 1) if elapsed > 0 else 0.0
                else:
                    fps = 0.0
                shared_stats[stream_id] = {
                    "count": _latest_count,
                    "paired_published": bool(paired_publisher is not None),
                    "fps": fps,
                    "latency_ms": round(_latest_latency_ms, 1),
                    "gpu_id": physical_gpu_id,
                    "status": "LIVE",
                    "updated_at": _stats_now,
                }

    try:
        while not stop_event.is_set():
            if source.error:
                _reconnect_source(source.error)
                continue

            _drain_results()

            try:
                frame = source.read(timeout_seconds=1.0)
            except TimeoutError:
                _reads_since_frame += 1
                if _reads_since_frame >= _READS_BEFORE_RECONNECT:
                    _reconnect_source(f"no frame for {_READS_BEFORE_RECONNECT}s")
                continue
            except RuntimeError as exc:
                _reconnect_source(str(exc))
                continue
            _reads_since_frame = 0

            if in_flight < _MAX_DETECTIONS_IN_FLIGHT:
                # Slots are reused round-robin, and fewer jobs than slots are ever outstanding,
                # so the slot written here is idle.
                local_slot = seq % slots_per_stream
                gs = global_slot(stream_id, slots_per_stream, local_slot)
                frame_to_infer_plane(frame, store.infer_view(gs), infer_w=infer_w, infer_h=infer_h)
                in_flight += 1
                job_queue.put(
                    InferJob(
                        stream_id=stream_id,
                        seq=seq,
                        infer_slot=gs,
                        ts_ns=time.time_ns(),
                    )
                )

                # Density samples the frames sent to the detector, so density_frame_interval
                # counts those rather than every decoded frame.
                if is_density_stream and should_submit_density_frame(seq, density_frame_interval):
                    # The tile is made here rather than in the density server: the queue payload is
                    # pickled for every submitted frame, so sending the small tile instead of the
                    # full frame keeps that cost off the hot path.
                    tile = np.ascontiguousarray(density_tile(frame, density_infer_w, density_infer_h))
                    try:
                        density_in_queue.put_nowait((stream_id, tile, seq))  # type: ignore[union-attr]
                    except queue.Full:
                        # Density worker is behind; drop this frame rather than block ingest.
                        pass

                seq += 1

            _render_and_publish(frame)

    finally:
        # Frames still queued are of no use once this worker stops, so the process exits without
        # flushing them.
        job_queue.cancel_join_thread()
        if density_in_queue is not None:
            density_in_queue.cancel_join_thread()
        source.stop()
        if detection_publisher is not None:
            detection_publisher.stop()
        if paired_publisher is not None:
            paired_publisher.stop()
        store.close()
        if shared_stats is not None:
            try:
                shared_stats[stream_id] = {
                    "count": _latest_count,
                    "paired_published": False,
                    "fps": 0.0,
                    "latency_ms": round(_latest_latency_ms, 1),
                    "status": "OFFLINE",
                    "updated_at": time.time(),
                }
            except Exception:
                # Shared stats dict may already be torn down during shutdown; ignore.
                pass
        logger.info("StreamWorker stream_id=%d stopped", stream_id)
