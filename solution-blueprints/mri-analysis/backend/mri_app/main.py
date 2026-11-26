# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""FastAPI app: serves the built React UI and the MRI analysis API.

Handlers that call into the analysis pipeline are declared `def`, not `async def`,
so Starlette runs them in its threadpool. Blocking the event loop here would stop
/healthz answering and get the pod restarted mid-analysis.
"""

import shutil
import tempfile
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import jobs
from .analysis import doctor_chat_with_history, readiness_check

ALLOWED_SUFFIXES = (".dcm", ".nii", ".nii.gz", ".png", ".jpg", ".jpeg")

app = FastAPI(title="MRI Analysis")

# The Vite dev server runs on a different origin; in production the UI is same-origin.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class ChatRequest(BaseModel):
    message: str
    report: str = ""
    history: list[dict[str, str]] = []
    # The UI echoes back the scan the analysis returned, so the model can look at it
    # again without the backend holding per-session state.
    scan: str | None = None


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    """Kubernetes probe target. Deliberately does no work."""
    return {"status": "ok"}


@app.get("/api/health")
def api_health() -> dict[str, object]:
    """Whether the LLM behind LLM_API_BASE_URL is reachable, for the UI status badge."""
    detail, status_code = readiness_check()
    return {"status": "ok" if status_code == 200 else "unavailable", "model": detail}


def _suffix_of(filename: str) -> str:
    lowered = filename.lower()
    return ".nii.gz" if lowered.endswith(".nii.gz") else Path(lowered).suffix


@app.post("/api/analyze")
def start_analysis(
    file: UploadFile = File(...),
    patient_info: str = Form("Not provided"),
    image_type: str = Form("MRI Brain"),
) -> dict[str, str]:
    """Save the upload, start the pipeline on a worker thread, return a job id."""
    suffix = _suffix_of(file.filename or "")
    if suffix not in ALLOWED_SUFFIXES:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type '{suffix or file.filename}'. Expected one of: {', '.join(ALLOWED_SUFFIXES)}.",
        )

    # The worker outlives this request and the pipeline reads from a path, so spool
    # to a named temp file; the job deletes it.
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as destination:
        shutil.copyfileobj(file.file, destination)
        path = destination.name

    return {"job_id": jobs.start(path, patient_info, image_type)}


@app.get("/api/analyze/{job_id}")
async def analysis_status(job_id: str) -> dict[str, object]:
    job = jobs.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Unknown or expired analysis job.")
    return job.snapshot()


@app.post("/api/analyze/{job_id}/cancel")
async def cancel_analysis(job_id: str) -> dict[str, str]:
    if not jobs.cancel(job_id):
        raise HTTPException(status_code=404, detail="Unknown or expired analysis job.")
    return {"status": "cancelling"}


@app.post("/api/chat")
def chat(request: ChatRequest) -> dict[str, str]:
    if not request.message.strip():
        raise HTTPException(status_code=400, detail="Message cannot be empty.")
    try:
        reply = doctor_chat_with_history(
            history=request.history,
            report_markdown=request.report,
            user_message=request.message,
            scan_data_uri=request.scan,
        )
    except Exception as exc:  # noqa: BLE001 - surfaced to the user as an error banner
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {"reply": reply}


# Mounted last so /healthz and /api/* win; html=True serves index.html for the SPA.
_dist = Path(__file__).resolve().parent.parent / "client_dist"
if _dist.exists():
    app.mount("/", StaticFiles(directory=str(_dist), html=True), name="static")
