# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
DM-Count crowd density server, run through ONNX Runtime's MIGraphX provider.

Input queue: (stream_id, RGB HWC uint8 tile at the model's input size, seq).
Output queues, one per stream: (seq, density map 2D float32, count), maxsize 2; a stale
result is dropped before each put.
"""
from __future__ import annotations

import logging
import queue
import time
from multiprocessing import Queue
from multiprocessing.synchronize import Event, Lock

import numpy as np
import onnxruntime as ort
from combined_pipeline.inference.session import cache_entry, create_session, has_program

logger = logging.getLogger(__name__)

# ImageNet normalisation constants (float32)
_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32).reshape(1, 3, 1, 1)
_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32).reshape(1, 3, 1, 1)


def _preprocess_batch(
    frames: list[np.ndarray],
    infer_w: int,
    infer_h: int,
    batch_size: int,
    dtype: np.dtype,
) -> np.ndarray:
    """ImageNet-normalise and zero-pad RGB tiles at the model's input size into one NCHW batch of dtype."""
    batch = np.zeros((batch_size, 3, infer_h, infer_w), dtype=np.float32)
    for i, frame in enumerate(frames):
        if i >= batch_size:
            break
        chw = np.ascontiguousarray(frame.transpose(2, 0, 1), dtype=np.float32) / 255.0
        batch[i] = chw
    n = min(len(frames), batch_size)
    batch[:n] = (batch[:n] - _MEAN) / _STD
    return batch.astype(dtype)


def _input_dtype(session: ort.InferenceSession) -> type[np.floating]:
    return np.float16 if "float16" in session.get_inputs()[0].type else np.float32


def run_density_server_onnx(
    gpu_id: int,
    device_index: int,
    model_path: str,
    infer_w: int,
    infer_h: int,
    batch_size: int,
    batch_timeout_ms: float,
    in_queue: Queue,
    result_queues: dict[int, Queue],
    stop_event: Event,
    compile_lock: Lock,
    compile_delay_s: float = 90.0,
    migraphx_options: dict | None = None,
) -> None:
    """Serve DM-Count density maps for the streams in result_queues until stop_event is set.

    gpu_id is the device as this process sees it and device_index the same device among
    all the GPUs the container can use, which is what selects the cached program.
    compile_delay_s is how long a compile waits, so that it starts after the stream workers
    have; a cached program is loaded at once.
    """
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    )
    logger.info(
        "DensityServer-ONNX starting: gpu=%d display_streams=%d res=%dx%d",
        device_index,
        len(result_queues),
        infer_w,
        infer_h,
    )

    options = {"device_id": str(gpu_id), **{k: str(v) for k, v in (migraphx_options or {}).items()}}
    entry = cache_entry(model_path, options, device_index)
    if compile_delay_s > 0 and not has_program(entry):
        logger.info("DensityServer-ONNX: compiling in %.0fs, once the stream workers have started", compile_delay_s)
        if stop_event.wait(compile_delay_s):
            logger.info("DensityServer-ONNX: stop requested before compiling, exiting")
            return

    def validate(candidate: ort.InferenceSession) -> None:
        """Run the model a few times, which also brings it to steady-state speed."""
        dummy = np.zeros((batch_size, 3, infer_h, infer_w), dtype=_input_dtype(candidate))
        for _ in range(3):
            candidate.run(None, {candidate.get_inputs()[0].name: dummy})

    session = create_session(model_path, options, compile_lock, entry, validate)
    input_name = session.get_inputs()[0].name
    dtype = _input_dtype(session)
    logger.info("DensityServer-ONNX ready (gpu=%d batch=%d)", device_index, batch_size)

    timeout_s = max(batch_timeout_ms / 1000.0, 0.001)
    frame_count = 0
    batch_count = 0
    last_log = time.monotonic()

    while not stop_event.is_set():
        batch = _collect_batch(in_queue, batch_size, timeout_s, stop_event)
        if not batch:
            continue

        stream_ids: list[int] = []
        frames: list[np.ndarray] = []
        seqs: list[int] = []

        for sid, frame, seq in batch:
            if sid not in result_queues:
                continue
            stream_ids.append(sid)
            frames.append(frame)
            seqs.append(seq)

        if not frames:
            continue

        try:
            inp = _preprocess_batch(frames, infer_w, infer_h, batch_size, dtype)
            outs = session.run(None, {input_name: inp})
            density_batch = outs[0]  # (batch_size, 1, H', W')

            for i, sid in enumerate(stream_ids):
                out_q = result_queues.get(sid)
                if out_q is None:
                    continue
                density_map = density_batch[i, 0].astype(np.float32)
                count = float(np.maximum(density_map, 0).sum())
                # Latest-wins: discard stale result
                try:
                    out_q.get_nowait()
                except queue.Empty:
                    # No stale result to drop; queue was already empty.
                    pass
                try:
                    out_q.put_nowait((seqs[i], density_map, count))
                except queue.Full:
                    # Consumer is behind; drop this result (latest-wins).
                    pass

            frame_count += len(stream_ids)
            batch_count += 1
        except Exception:
            logger.exception("DensityServer-ONNX batch error")

        now = time.monotonic()
        if now - last_log >= 10.0:
            elapsed = now - last_log
            fps = frame_count / elapsed if elapsed > 0 else 0.0
            avg = frame_count / batch_count if batch_count > 0 else 0.0
            logger.info(
                "DensityServer-ONNX: %.1f FPS (%.1f frames/batch avg, gpu=%d)",
                fps,
                avg,
                device_index,
            )
            frame_count = 0
            batch_count = 0
            last_log = now

    logger.info("DensityServer-ONNX stopped (gpu=%d)", device_index)


def _collect_batch(
    in_queue: Queue,
    max_batch: int,
    timeout_s: float,
    stop_event: Event,
) -> list[tuple[int, np.ndarray, int]]:
    """Collect up to max_batch items, waiting at most timeout_s after the first one arrives."""
    batch: list[tuple[int, np.ndarray, int]] = []
    deadline: float | None = None
    while len(batch) < max_batch and not stop_event.is_set():
        wait = 0.05 if deadline is None else deadline - time.monotonic()
        if wait <= 0:
            break
        try:
            batch.append(in_queue.get(timeout=wait))
        except queue.Empty:
            if deadline is not None:
                break
            continue
        if deadline is None:
            deadline = time.monotonic() + timeout_s
    return batch
