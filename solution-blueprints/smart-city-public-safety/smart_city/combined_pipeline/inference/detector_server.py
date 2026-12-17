# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Object detection server for the combined pipeline.

Runs the exported OmDet-Turbo model (scripts/export_omdet_onnx.py) through ONNX Runtime's
MIGraphX provider. Stream workers leave each frame as a uint8 plane in shared memory; this
server batches the planes, runs them, and puts boxes in full-frame coordinates on each
stream's result queue.
"""

from __future__ import annotations

import logging
import math
import queue
import time
from multiprocessing import Queue
from multiprocessing.synchronize import Event, Lock
from typing import Callable

import numpy as np
import onnxruntime as ort
from combined_pipeline.inference.session import cache_entry, create_session
from combined_pipeline.inference.vocabulary import CLASS_IDS
from combined_pipeline.ipc.frame_store import attach_frame_store
from combined_pipeline.ipc.messages import Detection, InferJob, InferResult, result_to_payload

logger = logging.getLogger(__name__)

_OUTPUTS = ["boxes", "class_logits"]


def _model_classes(session: ort.InferenceSession, model_path: str) -> np.ndarray:
    """Return the COCO class id for each of the model's output classes, in output order."""
    labels = session.get_modelmeta().custom_metadata_map.get("labels", "")
    names = [name for name in labels.split(",") if name]
    unknown = [name for name in names if name not in CLASS_IDS]
    if not names or unknown:
        raise RuntimeError(
            f"{model_path} detects {names or 'no recorded classes'}; every class must be one of "
            f"{sorted(CLASS_IDS)} (combined_pipeline/inference/vocabulary.py). Re-export it with "
            "scripts/export_omdet_onnx.py."
        )
    return np.array([CLASS_IDS[name] for name in names], dtype=np.int64)


def _nms(boxes: np.ndarray, scores: np.ndarray, iou_threshold: float) -> np.ndarray:
    """Greedy non-maximum suppression. Returns the kept indices, highest score first."""
    x1, y1, x2, y2 = boxes.T
    areas = (x2 - x1) * (y2 - y1)
    order = np.argsort(-scores, kind="stable")
    keep: list[int] = []
    while order.size:
        i = order[0]
        keep.append(int(i))
        rest = order[1:]
        inter = np.clip(np.minimum(x2[i], x2[rest]) - np.maximum(x1[i], x1[rest]), 0.0, None) * np.clip(
            np.minimum(y2[i], y2[rest]) - np.maximum(y1[i], y1[rest]), 0.0, None
        )
        union = areas[i] + areas[rest] - inter
        iou = np.divide(inter, union, out=np.zeros_like(inter), where=union > 0)
        order = rest[iou <= iou_threshold]
    return np.asarray(keep, dtype=np.int64)


def decode_detections(
    boxes: np.ndarray,
    class_logits: np.ndarray,
    class_ids: np.ndarray,
    full_w: int,
    full_h: int,
    conf_threshold: float,
    iou_threshold: float,
    max_detections: int,
) -> list[list[Detection]]:
    """Turn raw model outputs into per-frame detections in full-frame pixel coordinates.

    boxes is (N, queries, 4) normalised centre/size, class_logits is (N, queries, classes).
    A query can be kept for more than one class, and suppression only compares boxes of
    the same class, as in the model's reference post-processing.
    """
    logit_threshold = math.log(conf_threshold / (1.0 - conf_threshold))
    # Shifting each class into its own coordinate range keeps suppression within a class.
    class_offset = float(max(full_w, full_h) + 1)
    results: list[list[Detection]] = []
    for frame_boxes, frame_logits in zip(boxes, class_logits):
        query, cls = np.nonzero(frame_logits > logit_threshold)
        if query.size == 0:
            results.append([])
            continue
        scores = 1.0 / (1.0 + np.exp(-frame_logits[query, cls].astype(np.float64)))
        cx, cy, w, h = frame_boxes[query].astype(np.float64).T
        xyxy = np.stack(
            [(cx - w / 2) * full_w, (cy - h / 2) * full_h, (cx + w / 2) * full_w, (cy + h / 2) * full_h],
            axis=1,
        )
        keep = _nms(xyxy + (cls * class_offset)[:, None], scores, iou_threshold)[:max_detections]
        xyxy = xyxy[keep]
        np.clip(xyxy[:, 0::2], 0.0, full_w, out=xyxy[:, 0::2])
        np.clip(xyxy[:, 1::2], 0.0, full_h, out=xyxy[:, 1::2])
        results.append(
            [
                Detection(
                    x1=float(b[0]),
                    y1=float(b[1]),
                    x2=float(b[2]),
                    y2=float(b[3]),
                    class_id=int(class_ids[c]),
                    score=float(s),
                )
                for b, c, s in zip(xyxy, cls[keep], scores[keep])
            ]
        )
    return results


def _run_loop(
    in_queue: Queue,
    stop_event: Event,
    timeout_s: float,
    batch_size: int,
    flush_batch: Callable[[list[InferJob]], None],
) -> None:
    """Collect jobs into batches, flushing when a batch fills or its oldest job times out."""
    pending: list[InferJob] = []
    deadline: float | None = None
    while not stop_event.is_set():
        wait = 0.02 if deadline is None else max(0.0, min(0.02, deadline - time.monotonic()))
        try:
            pending.append(in_queue.get(timeout=wait))
        except queue.Empty:
            # Nothing arrived within the wait; the deadline check below still has to run.
            pass

        now = time.monotonic()
        if pending and deadline is None:
            deadline = now + timeout_s

        if pending and (len(pending) >= batch_size or (deadline is not None and now >= deadline)):
            flush_batch(pending)
            pending.clear()
            deadline = None

    if pending:
        flush_batch(pending)


def run_detector_server(
    gpu_id: int,
    device_index: int,
    model_path: str,
    infer_w: int,
    infer_h: int,
    infer_dtype_str: str,
    num_slots: int,
    full_h: int,
    full_w: int,
    infer_shm_name: str,
    in_queue: Queue,
    result_queues: list[Queue],
    stop_event: Event,
    ready_event: Event,
    compile_lock: Lock,
    batch_size: int,
    batch_timeout_ms: float,
    conf_threshold: float,
    iou_threshold: float,
    max_detections: int,
    migraphx_options: dict | None = None,
) -> None:
    """Serve detection batches from in_queue until stop_event is set.

    gpu_id is the device as this process sees it and device_index the same device among
    all the GPUs the container can use, which is what selects the cached program.
    """
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(levelname)s: %(message)s")
    logger.info("Detector gpu=%d starting", device_index)
    if not 0.0 < conf_threshold < 1.0:
        raise ValueError(f"conf_threshold must be between 0 and 1, got {conf_threshold}")

    store = attach_frame_store(
        infer_shm_name=infer_shm_name,
        num_slots=num_slots,
        infer_height=infer_h,
        infer_width=infer_w,
        infer_dtype=np.dtype(infer_dtype_str),
    )

    def validate(candidate: ort.InferenceSession) -> None:
        """Check the model against the frames the pipeline prepares, then run it once."""
        _model_classes(candidate, model_path)
        candidate_input = candidate.get_inputs()[0]
        _, _, height, width = candidate_input.shape
        if (width, height) != (infer_w, infer_h) or candidate_input.type != "tensor(uint8)":
            raise RuntimeError(
                f"{model_path} takes {candidate_input.type} frames of {width}x{height}, but the pipeline "
                f"prepares {store.infer_dtype} frames of {infer_w}x{infer_h}."
            )
        candidate.run(_OUTPUTS, {candidate_input.name: np.zeros(candidate_input.shape, dtype=np.uint8)})

    try:
        options = {"device_id": str(gpu_id), **{k: str(v) for k, v in (migraphx_options or {}).items()}}
        session = create_session(
            model_path, options, compile_lock, cache_entry(model_path, options, device_index), validate
        )
        class_ids = _model_classes(session, model_path)
        model_input = session.get_inputs()[0]
        model_batch, _, model_h, model_w = model_input.shape
        if batch_size > model_batch:
            logger.warning(
                "Detector gpu=%d: batch_size %d exceeds the model's fixed batch of %d; using %d",
                device_index,
                batch_size,
                model_batch,
                model_batch,
            )
            batch_size = model_batch

        # Every run uses the model's full batch, the only shape MIGraphX compiled for. Rows past
        # the jobs in a batch hold earlier frames, and their outputs are discarded.
        batch_buf = np.zeros((model_batch, 3, model_h, model_w), dtype=np.uint8)
        logger.info(
            "Detector gpu=%d ready: up to %d frames per run on a model batch of %d, COCO classes %s",
            device_index,
            batch_size,
            model_batch,
            class_ids.tolist(),
        )
        ready_event.set()

        fps_frames = 0
        fps_batches = 0
        fps_t0 = time.monotonic()

        def flush_batch(jobs: list[InferJob]) -> None:
            nonlocal fps_frames, fps_batches, fps_t0
            active = len(jobs)
            for i, job in enumerate(jobs):
                np.copyto(batch_buf[i], store.infer_view(job.infer_slot))
            boxes, class_logits = session.run(_OUTPUTS, {model_input.name: batch_buf})
            dets_batch = decode_detections(
                boxes[:active],
                class_logits[:active],
                class_ids,
                full_w,
                full_h,
                conf_threshold,
                iou_threshold,
                max_detections,
            )
            for job, dets in zip(jobs, dets_batch):
                r = InferResult(
                    seq=job.seq,
                    detections=dets,
                    count=len(dets),
                    ts_ns=job.ts_ns,
                )
                result_queues[job.stream_id].put(result_to_payload(r))

            fps_frames += active
            fps_batches += 1
            elapsed = time.monotonic() - fps_t0
            if elapsed >= 10.0:
                logger.info(
                    "Detector gpu=%d: %.1f FPS (%.1f frames/batch avg)",
                    device_index,
                    fps_frames / elapsed,
                    fps_frames / max(fps_batches, 1),
                )
                fps_frames = 0
                fps_batches = 0
                fps_t0 = time.monotonic()

        _run_loop(in_queue, stop_event, max(batch_timeout_ms / 1000.0, 0.001), batch_size, flush_batch)
    finally:
        store.close()
        logger.info("Detector gpu=%d stopped", device_index)
