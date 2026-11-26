# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Background analysis jobs.

The UI starts an analysis with POST /api/analyze and then polls
GET /api/analyze/{job_id} for the current step. Running the pipeline on a worker
thread keeps the asyncio event loop free, so /healthz keeps answering while an
analysis is in flight.
"""

import base64
import contextlib
import io
import os
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

import matplotlib.pyplot as plt

from .analysis import process_mri_scan

# Enough history for a late poll to still find its result, without growing forever.
MAX_RETAINED_JOBS = 8

# matplotlib's pyplot keeps global state, so only one analysis may run at a time.
_pipeline_lock = threading.Lock()

_registry: dict[str, "Job"] = {}
_registry_lock = threading.Lock()


@dataclass
class Job:
    state: str = "running"  # running | done | error | cancelled
    step: str = "Queued..."
    result: dict[str, Any] | None = None
    error: str | None = None
    created: float = field(default_factory=time.time)
    cancelled: bool = False

    def snapshot(self) -> dict[str, Any]:
        return {"state": self.state, "step": self.step, "result": self.result, "error": self.error}


def _figure_to_data_uri(fig: Any) -> str | None:
    """Render a matplotlib figure to a PNG data URI and release it."""
    if fig is None:
        return None
    buffer = io.BytesIO()
    try:
        fig.savefig(buffer, format="png", dpi=110, bbox_inches="tight")
    finally:
        plt.close(fig)
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def _clean_status(status: str) -> str:
    """Drop the status emoji the pipeline prefixes onto its final messages."""
    return status.removeprefix("✅").removeprefix("❌").strip()


def _analyze(job: "Job", file_path: str, patient_info: str, image_type: str) -> None:
    """Walk the pipeline and record the outcome. Holds the pipeline lock."""
    with _pipeline_lock:
        try:
            last: tuple[Any, ...] | None = None
            for update in process_mri_scan(file_path, patient_info, image_type):
                # The pipeline yields between stages, so this is where a cancel lands.
                if job.cancelled:
                    job.state, job.step = "cancelled", "Cancelled"
                    return
                last = update
                job.step = _clean_status(update[1])

            if last is None:
                job.state, job.error = "error", "The analysis produced no output."
                return

            # process_mri_scan yields:
            #   (figure, status, summary_rows, report_markdown, tissue_rows, anomaly_rows,
            #    scan, findings)
            # Every failure path yields an empty report, so a report means success.
            figure, status, summary_rows, report_markdown, tissue_rows, anomaly_rows, scan, findings = last
            if not report_markdown:
                job.state, job.error = "error", _clean_status(status)
                return

            job.result = {
                "visualization": _figure_to_data_uri(figure),
                "scan": scan,
                "findings": findings,
                "report": report_markdown,
                "summary": summary_rows,
                "tissue": tissue_rows,
                "anomaly": anomaly_rows,
            }
            job.state, job.step = "done", _clean_status(status)
        finally:
            # pyplot keeps a global ref to every figure; one abandoned on an error
            # path never gets freed. Safe here: still holding the pipeline lock.
            plt.close("all")


def _run(job: "Job", file_path: str, patient_info: str, image_type: str) -> None:
    try:
        _analyze(job, file_path, patient_info, image_type)
    except Exception as exc:  # noqa: BLE001 - surfaced to the user as job.error
        job.state, job.error = "error", str(exc)
    finally:
        with contextlib.suppress(OSError):
            os.unlink(file_path)


def start(file_path: str, patient_info: str, image_type: str) -> str:
    """Register a job and run it on a worker thread. Returns the job id."""
    job_id = uuid.uuid4().hex
    job = Job()
    with _registry_lock:
        for stale in sorted(_registry, key=lambda key: _registry[key].created)[
            : max(0, len(_registry) + 1 - MAX_RETAINED_JOBS)
        ]:
            del _registry[stale]
        _registry[job_id] = job

    threading.Thread(target=_run, args=(job, file_path, patient_info, image_type), daemon=True).start()
    return job_id


def get(job_id: str) -> Job | None:
    with _registry_lock:
        return _registry.get(job_id)


def cancel(job_id: str) -> bool:
    """Ask a running job to stop at its next stage boundary."""
    job = get(job_id)
    if job is None:
        return False
    job.cancelled = True
    return True
