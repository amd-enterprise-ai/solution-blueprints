# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

import logging
import os
import signal
import tempfile
import threading
import time
from multiprocessing import Event, Lock, Manager, Process, Queue, set_start_method
from multiprocessing.synchronize import Event as EventType
from pathlib import Path
from typing import Any, Optional

import numpy as np
from combined_pipeline.control.gpu_identity import GPU_IDENTITY_FILE, gpu_render_node, read_gpu_identity
from combined_pipeline.control.readiness import wait_tcp
from combined_pipeline.control.startup import output_rtsp_url
from combined_pipeline.control.stats import stats_file, stream_snapshot, write_json_file
from combined_pipeline.ipc.frame_store import FrameStore
from combined_pipeline.orchestrator.gpu_router import (
    gpu_for_stream,
    resolve_density_gpu,
    resolve_detector_gpus,
    visible_gpu_count,
)

logger = logging.getLogger(__name__)


# The entry points of the spawned processes. Each one sets its process's device mask and
# MIGraphX options before importing the subsystem it runs, because ROCm and MIGraphX read
# them as they initialise. The imports stay inside the functions for that reason, and because
# every spawned process re-imports this module and should load only what it runs.


def _apply_hsa_override() -> None:
    """Remove HSA_OVERRIDE_GFX_VERSION when it is set but empty.

    An empty value is how deployments say "no override" over the value baked into the image.
    """
    hsa_gfx = os.environ.get("HSA_OVERRIDE_GFX_VERSION", "").strip()
    if hsa_gfx:
        os.environ["HSA_OVERRIDE_GFX_VERSION"] = hsa_gfx
    else:
        os.environ.pop("HSA_OVERRIDE_GFX_VERSION", None)


def _run_detector_server(device_index: int, **kwargs: Any) -> None:
    """Run one detector replica on the container's GPU device_index.

    ROCR_VISIBLE_DEVICES hides every other device, so the replica addresses its own as device 0.
    """
    os.environ["ROCR_VISIBLE_DEVICES"] = str(device_index)
    os.environ["HSA_VISIBLE_DEVICES"] = str(device_index)
    _apply_hsa_override()
    from combined_pipeline.inference.detector_server import run_detector_server

    run_detector_server(gpu_id=0, device_index=device_index, **kwargs)


def _run_density_server_onnx(device_index: int, **kwargs: Any) -> None:
    """Run the density server on the container's GPU device_index, with every other device hidden."""
    os.environ["ROCR_VISIBLE_DEVICES"] = str(device_index)
    os.environ["HSA_VISIBLE_DEVICES"] = str(device_index)
    _apply_hsa_override()
    # MIGraphX's MLIR convolution kernels fault on gfx1201 with FP16 enabled. Deployments set
    # MIGRAPHX_DISABLE_MLIR for the whole container (1 on Radeon), so on Radeon the detector
    # also compiles without MLIR; this default only applies when the variable is unset.
    os.environ.setdefault("MIGRAPHX_DISABLE_MLIR", "1")
    from combined_pipeline.inference.density_server_onnx import run_density_server_onnx

    run_density_server_onnx(device_index=device_index, **kwargs)


def _run_stream_worker(**kwargs: object) -> None:
    if not os.environ.get("XDG_RUNTIME_DIR"):
        xdg_dir = tempfile.mkdtemp(prefix="xdg-runtime-")
        os.chmod(xdg_dir, 0o700)
        os.environ["XDG_RUNTIME_DIR"] = xdg_dir

    for key in (
        "ROCR_VISIBLE_DEVICES",
        "HSA_VISIBLE_DEVICES",
        "HSA_OVERRIDE_GFX_VERSION",
        "VK_ICD_FILENAMES",
    ):
        os.environ.pop(key, None)

    from combined_pipeline.ingest.stream_worker import run_stream_worker

    run_stream_worker(**kwargs)  # type: ignore[arg-type]


def run_pipeline(cfg: dict[str, Any]) -> None:
    """Start the detector, density and stream processes and run until one fails or a
    shutdown signal arrives.

    Raises:
        RuntimeError: MediaMTX is unreachable, or a child process exited with an error.
    """
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    )

    streams_cfg = cfg["streams"]
    ingest_cfg = cfg["ingest"]
    detector_cfg = cfg["detector"]
    density_cfg = cfg["density"]
    output_cfg = cfg["output"]
    shmem_cfg = cfg.get("shmem", {})
    mtx_cfg = cfg["mediamtx"]

    set_start_method("spawn", force=True)

    stop_event = Event()

    # The signal handler does not set stop_event itself. A handler runs in the main thread,
    # which spends its time inside stop_event.wait(), and Event.set() waits for every
    # waiter to wake up, so it would wait for the thread it is running on. The handler
    # writes to a pipe, and a thread reading the pipe sets the event.
    signal_read, signal_write = os.pipe()

    def _on_signal(*_args: object) -> None:
        os.write(signal_write, b"\0")

    def _forward_shutdown() -> None:
        os.read(signal_read, 1)
        logger.info("Shutdown signal received")
        stop_event.set()

    threading.Thread(target=_forward_shutdown, daemon=True, name="shutdown-signal").start()
    signal.signal(signal.SIGINT, _on_signal)
    signal.signal(signal.SIGTERM, _on_signal)

    stream_count = int(streams_cfg["count"])
    # Never spread detection across more devices than the container actually has: under
    # Kubernetes the allocation, not the host, decides how many exist.
    visible_gpus = visible_gpu_count(default=2)
    detector_start_gpu, gpu_count = resolve_detector_gpus(
        int(detector_cfg.get("start_gpu_id", 0)),
        int(streams_cfg["gpu_count"]),
        visible_gpus,
    )
    input_base = str(streams_cfg["input_base_rtsp"])
    detection_suffix = str(streams_cfg.get("detection_output_suffix", "_detection"))
    paired_suffix = str(streams_cfg.get("paired_output_suffix", "_paired"))

    full_w = int(output_cfg["full_width"])
    full_h = int(output_cfg["full_height"])
    infer_w = int(detector_cfg["infer_width"])
    infer_h = int(detector_cfg["infer_height"])
    slots_per_stream = int(shmem_cfg.get("slots_per_stream", 4))
    num_slots = stream_count * slots_per_stream

    model_path = str(detector_cfg["model_path"])
    batch_size = int(detector_cfg["batch_size"])
    batch_timeout_ms = float(detector_cfg["batch_timeout_ms"])
    conf_th = float(detector_cfg.get("conf_threshold", 0.3))
    iou_th = float(detector_cfg.get("iou_threshold", 0.5))
    max_det = int(detector_cfg.get("max_detections", 100))
    migraphx_options = detector_cfg.get("migraphx_options", {}) or {}
    replicas_per_gpu = max(1, int(detector_cfg["replicas_per_gpu"]))

    decode_mode = str(ingest_cfg["decode_mode"])
    # The GPU that serves VA-API decode, counted among the GPUs this container holds. It
    # defaults off the detector's device so decode and inference do not contend.
    vaapi_device_path = gpu_render_node(int(ingest_cfg.get("hw_decode_vaapi_gpu", 1)))
    # Streams from this index on decode in software.
    hw_decode_max = int(ingest_cfg.get("hw_decode_max_streams", stream_count))
    hw_decode_stagger_ms = int(ingest_cfg.get("hw_decode_stagger_ms", 200))
    output_fps = int(output_cfg.get("fps", 30))

    density_enabled = bool(density_cfg.get("enabled", True))
    display_streams = min(int(density_cfg["display_streams"]), stream_count)
    density_onnx_path = str(density_cfg["onnx_path"])
    density_gpu_id = int(density_cfg.get("gpu_id", 0))  # 0 = first visible GPU inside isolated process
    # Index into the devices this container can see; an out-of-range value is reported and
    # replaced with the last usable device. Not checked when density is off.
    density_physical_gpu = int(density_cfg["physical_gpu"])
    if density_enabled:
        density_physical_gpu = resolve_density_gpu(density_physical_gpu, visible_gpus)
    density_batch = int(density_cfg["batch_size"])
    density_timeout_ms = float(density_cfg["batch_timeout_ms"])
    density_infer_w = int(density_cfg["infer_width"])
    density_infer_h = int(density_cfg["infer_height"])
    density_frame_interval = max(1, int(density_cfg["frame_interval"]))
    density_migraphx_options = density_cfg.get("migraphx_options", {}) or {}

    host = str(mtx_cfg["host"])
    rtsp_port = int(mtx_cfg["rtsp_port"])
    infer_dtype = "uint8"
    out_base = cfg.get("_env", {}).get("output_base_rtsp") or f"rtsp://{host}:{rtsp_port}/cam"

    pipeline_stats_path = stats_file()
    gpu_identity_path = os.path.join(os.path.dirname(pipeline_stats_path), GPU_IDENTITY_FILE)
    try:
        write_json_file(gpu_identity_path, read_gpu_identity())
    except OSError as exc:
        logger.warning("Cannot write the GPU identity to %s: %s", gpu_identity_path, exc)

    if density_enabled and not Path(density_onnx_path).exists():
        logger.warning("DM-Count ONNX not found at %s; crowd density is off", density_onnx_path)
        density_enabled = False

    # Each replica independently batches from the shared job_queue, so
    # per-replica batch size = total batch_size / replicas_per_gpu.
    replica_batch_size = max(1, batch_size // replicas_per_gpu)

    logger.info(
        "Pipeline: streams=%d detector_gpus=%d replicas/gpu=%d batch=%d(per-replica=%d) "
        "density=%s(%d streams, phys-gpu%d, every=%d) decode=%s encode=openh264",
        stream_count,
        gpu_count,
        replicas_per_gpu,
        batch_size,
        replica_batch_size,
        "onnx-gpu" if density_enabled else "off",
        display_streams if density_enabled else 0,
        density_physical_gpu,
        density_frame_interval,
        decode_mode,
    )
    if decode_mode == "hardware":
        logger.info("VA-API decode on %s", vaapi_device_path or "the default render node")

    procs: list[Process] = []
    store: Optional[FrameStore] = None
    # Stream workers write their stats here and the thread below copies them to
    # pipeline_stats_path for the API and the health probe. It starts before anything slow,
    # so the file reports every stream as STARTING while the models compile.
    manager = Manager()
    shared_stats = manager.dict()
    worker_started_at: dict[int, float] = {}

    def _write_stats(stopping: bool = False) -> None:
        snapshot = stream_snapshot(dict(shared_stats), stream_count, worker_started_at, time.time(), stopping)
        write_json_file(pipeline_stats_path, snapshot)

    def _stats_dump_loop() -> None:
        last_error = ""
        while not stop_event.is_set():
            try:
                _write_stats()
                last_error = ""
            except Exception as exc:
                if str(exc) != last_error:
                    logger.warning("Cannot write pipeline stats to %s: %s", pipeline_stats_path, exc)
                    last_error = str(exc)
            stop_event.wait(2.0)

    stats_thread = threading.Thread(target=_stats_dump_loop, daemon=True, name="stats-dump")
    stats_thread.start()
    logger.info("Writing stream stats to %s", pipeline_stats_path)

    try:
        mediamtx_reachable = wait_tcp(host, rtsp_port, timeout_s=90.0, stop_event=stop_event)
        if stop_event.is_set():
            return
        if not mediamtx_reachable:
            raise RuntimeError(f"MediaMTX RTSP not reachable at {host}:{rtsp_port}")

        store = FrameStore(
            num_slots=num_slots,
            infer_height=infer_h,
            infer_width=infer_w,
            infer_dtype=np.dtype(infer_dtype),
        )

        # MIGraphX compilation needs a lot of GPU memory, so detector replicas and the density
        # server create their sessions one at a time.
        compile_lock = Lock()

        ready_events: list[EventType] = [Event() for _ in range(gpu_count * replicas_per_gpu)]
        job_qs: list[Queue] = [Queue() for _ in range(gpu_count)]
        result_qs: list[Queue] = [Queue() for _ in range(stream_count)]

        density_in_q: Optional[Queue] = None
        density_out_qs: dict[int, Queue] = {}
        if density_enabled and display_streams > 0:
            density_in_q = Queue(maxsize=display_streams * 2)
            for sid in range(display_streams):
                density_out_qs[sid] = Queue(maxsize=2)

        # Detector servers, replicas_per_gpu on each GPU. The replicas on a GPU share its job
        # queue: while one copies inputs and decodes detections on the CPU, another can be
        # running on the GPU.
        detector_base_args = dict(
            model_path=model_path,
            infer_w=infer_w,
            infer_h=infer_h,
            infer_dtype_str=infer_dtype,
            num_slots=num_slots,
            full_h=full_h,
            full_w=full_w,
            infer_shm_name=store.infer_shm_name,
            stop_event=stop_event,
            compile_lock=compile_lock,
            batch_size=replica_batch_size,
            batch_timeout_ms=batch_timeout_ms,
            conf_threshold=conf_th,
            iou_threshold=iou_th,
            max_detections=max_det,
            migraphx_options=migraphx_options,
        )

        detector_procs: list[Process] = []
        replica_idx = 0
        for gid in range(gpu_count):
            phys_gid = gid + detector_start_gpu
            for rid in range(replicas_per_gpu):
                p = Process(
                    target=_run_detector_server,
                    kwargs={
                        **detector_base_args,
                        "device_index": phys_gid,
                        "in_queue": job_qs[gid],
                        "result_queues": result_qs,
                        "ready_event": ready_events[replica_idx],
                    },
                    name=f"detector-gpu{phys_gid}-r{rid}",
                    daemon=True,
                )
                p.start()
                procs.append(p)
                detector_procs.append(p)
                logger.info(
                    "Detector gpu=%d replica=%d started (pid=%d, batch=%d)",
                    phys_gid,
                    rid,
                    p.pid,
                    replica_batch_size,
                )
                replica_idx += 1

        for idx, ready in enumerate(ready_events):
            proc = detector_procs[idx]
            while not ready.wait(0.2):
                if stop_event.is_set():
                    return
                if not proc.is_alive():
                    raise RuntimeError(
                        f"Detector replica {idx} ({proc.name}) exited before ready (exitcode={proc.exitcode})"
                    )
            logger.info("Detector replica %d (%s) ready", idx, proc.name)

        density_proc: Optional[Process] = None
        if density_enabled and display_streams > 0 and density_in_q is not None:
            # A compile of the density model starts after every stream worker has (they start
            # 1 s apart), plus a settling margin.
            density_compile_delay = stream_count * 1.0 + 60.0
            density_proc = Process(
                target=_run_density_server_onnx,
                kwargs=dict(
                    gpu_id=density_gpu_id,
                    device_index=density_physical_gpu,
                    model_path=density_onnx_path,
                    infer_w=density_infer_w,
                    infer_h=density_infer_h,
                    batch_size=density_batch,
                    batch_timeout_ms=density_timeout_ms,
                    in_queue=density_in_q,
                    result_queues=density_out_qs,
                    stop_event=stop_event,
                    compile_lock=compile_lock,
                    compile_delay_s=density_compile_delay,
                    migraphx_options=density_migraphx_options,
                ),
                name="density-onnx",
                daemon=True,
            )
            density_proc.start()
            procs.append(density_proc)
            logger.info(
                "DensityServer-ONNX started (pid=%d gpu=%d display_streams=%d)",
                density_proc.pid,
                density_physical_gpu,
                display_streams,
            )

        # Stream workers, started 1 s apart.
        for sid in range(stream_count):
            if stop_event.is_set():
                return
            gid = gpu_for_stream(sid, gpu_count)
            cam_i = sid + 1
            in_url = f"{input_base}{cam_i}"
            detection_url = output_rtsp_url(out_base, cam_i, detection_suffix)
            paired_url = output_rtsp_url(out_base, cam_i, paired_suffix)

            # Per-stream decode mode: only first hw_decode_max streams get hardware decode.
            stream_decode_mode = decode_mode if (decode_mode == "hardware" and sid < hw_decode_max) else "software"

            p = Process(
                target=_run_stream_worker,
                kwargs=dict(
                    stream_id=sid,
                    input_rtsp=in_url,
                    detection_rtsp=detection_url,
                    paired_rtsp=paired_url,
                    # gid indexes the detector job queues; this is the device those servers run
                    # on, which is what the dashboard attributes the stream to.
                    physical_gpu_id=gid + detector_start_gpu,
                    slots_per_stream=slots_per_stream,
                    num_global_slots=num_slots,
                    infer_shm_name=store.infer_shm_name,
                    full_w=full_w,
                    full_h=full_h,
                    infer_w=infer_w,
                    infer_h=infer_h,
                    infer_dtype_str=infer_dtype,
                    job_queue=job_qs[gid],
                    result_queue=result_qs[sid],
                    stop_event=stop_event,
                    output_fps=output_fps,
                    decode_mode=stream_decode_mode,
                    vaapi_device=vaapi_device_path if stream_decode_mode == "hardware" else None,
                    hw_decode_stagger_ms=hw_decode_stagger_ms if stream_decode_mode == "hardware" else 0,
                    density_in_queue=density_in_q if sid < display_streams else None,
                    density_out_queue=density_out_qs.get(sid),
                    density_frame_interval=density_frame_interval,
                    density_infer_w=density_infer_w,
                    density_infer_h=density_infer_h,
                    shared_stats=shared_stats,
                ),
                name=f"stream-{sid}",
                daemon=True,
            )
            p.start()
            worker_started_at[sid] = time.time()
            procs.append(p)
            logger.info(
                "StreamWorker-%d started (pid=%d gpu=%d density=%s decode=%s)",
                sid,
                p.pid,
                gid + detector_start_gpu,
                "yes" if density_in_q is not None and sid < display_streams else "no",
                stream_decode_mode,
            )
            stop_event.wait(1.0)

        while not stop_event.is_set():
            for p in procs:
                if not p.is_alive() and p.exitcode not in (0, None):
                    # Raised, so that the container exits with an error after the clean-up below.
                    raise RuntimeError(f"{p.name} exited unexpectedly (exit code {p.exitcode})")
            stop_event.wait(0.5)
    finally:
        stop_event.set()
        # One deadline for all children, then terminate whatever is still running, so shutdown
        # takes a bounded time however many children hang.
        deadline = time.monotonic() + 8.0
        for p in procs:
            p.join(timeout=max(0.0, deadline - time.monotonic()))
        for p in procs:
            if p.is_alive():
                p.terminate()
        stats_thread.join(timeout=3.0)
        # Records the OFFLINE entries the stream workers write as they stop, and reports the
        # streams that never started as OFFLINE too.
        try:
            _write_stats(stopping=True)
        except Exception as exc:
            logger.warning("Cannot write final pipeline stats to %s: %s", pipeline_stats_path, exc)
        if store is not None:
            store.close()
            store.unlink()
        try:
            manager.shutdown()
        except Exception as exc:
            logger.debug("Manager shutdown failed: %s", exc)
        logger.info("Pipeline stopped")
