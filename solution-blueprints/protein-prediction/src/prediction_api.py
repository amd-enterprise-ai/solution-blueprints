# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""OpenFold3 UI API. Serves the React app and queues predictions against the AIM."""

import json
import logging
import os
import re
import shutil
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from jobs import JobStore
from queries import assign_chain_ids, predict_body, prediction_config, run_settings
from starlette.datastructures import UploadFile

COOKIE = "of3_session"
SESSION_ID_RE = re.compile(r"^[0-9a-f]{32}$")
logger = logging.getLogger(__name__)
MSA_DIR = Path(os.environ.get("MSA_DIR", "/msa"))
INFERENCE_URL = os.environ.get("INFERENCE_URL", "http://127.0.0.1:8000")
PREDICT_TIMEOUT = float(os.environ.get("PREDICT_TIMEOUT_SECONDS", "660"))
MAX_UPLOAD_BYTES = int(os.environ.get("MAX_UPLOAD_BYTES", "33554432"))
STATIC_DIR = Path(os.environ.get("STATIC_DIR", ""))

STORE = JobStore(INFERENCE_URL, PREDICT_TIMEOUT)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    STORE.start()
    yield
    STORE.stop()


app = FastAPI(title="Protein Structure Prediction", lifespan=lifespan)


def _session(request: Request) -> tuple[str, str | None]:
    existing = request.cookies.get(COOKIE)
    if existing and SESSION_ID_RE.fullmatch(existing):
        return existing, None
    new_cookie_id = uuid.uuid4().hex
    return new_cookie_id, new_cookie_id


def _with_session(response: Response, new_cookie_id: str | None) -> Response:
    if new_cookie_id is not None:
        response.set_cookie(COOKIE, new_cookie_id, httponly=True, samesite="lax", secure=False)
    return response


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/api/config")
def config() -> JSONResponse:
    try:
        return JSONResponse(prediction_config())
    except ValueError:
        logger.exception("Failed to load prediction config")
        return JSONResponse({"error": "Failed to load configuration"}, status_code=500)


@app.get("/api/jobs")
def list_jobs(request: Request) -> Response:
    session_id, new_cookie_id = _session(request)
    return _with_session(JSONResponse(STORE.list_jobs(session_id)), new_cookie_id)


@app.delete("/api/jobs/finished")
def clear_finished_jobs(request: Request) -> Response:
    session_id, new_cookie_id = _session(request)
    return _with_session(JSONResponse({"cleared": STORE.clear_finished(session_id)}), new_cookie_id)


@app.post("/api/generate")
async def generate(request: Request) -> Response:
    session_id, new_cookie_id = _session(request)
    form = await request.form()
    msa_mode = str(form.get("msa_mode") or "none")
    if msa_mode not in ("none", "colabfold"):
        return _with_session(JSONResponse({"error": "Unknown MSA mode"}, status_code=400), new_cookie_id)
    try:
        parsed = json.loads(str(form.get("chains") or ""))
    except json.JSONDecodeError:
        logger.exception("Rejected chains payload")
        return _with_session(JSONResponse({"error": "Invalid chains JSON"}, status_code=400), new_cookie_id)
    if not isinstance(parsed, list):
        return _with_session(JSONResponse({"error": "chains must be a list"}, status_code=400), new_cookie_id)
    try:
        of_chains = assign_chain_ids(parsed)
        seed, diffusion_samples = run_settings(form.get("seed"), form.get("num_diffusion_samples"))
    except (ValueError, TypeError):
        logger.exception("Invalid request parameters for /api/generate")
        return _with_session(JSONResponse({"error": "Invalid request parameters"}, status_code=400), new_cookie_id)

    job_id = str(uuid.uuid4())
    msa_dir: Path | None = None
    try:
        msa_dir = await _attach_msas(of_chains, msa_mode, form, job_id)
    except ValueError:
        logger.exception("Rejected MSA upload for job %s", job_id)
        shutil.rmtree(MSA_DIR / job_id, ignore_errors=True)
        return _with_session(JSONResponse({"error": "Invalid MSA upload input"}, status_code=400), new_cookie_id)

    body = predict_body(
        of_chains,
        use_msa_server=msa_mode == "colabfold",
        seed=seed,
        num_diffusion_samples=diffusion_samples,
    )
    STORE.submit(session_id, body, of_chains, msa_dir, job_id=job_id)
    return _with_session(JSONResponse({"job_id": job_id}), new_cookie_id)


@app.get("/api/status/{job_id}")
def status(job_id: str, request: Request) -> Response:
    session_id, new_cookie_id = _session(request)
    job = STORE.get(session_id, job_id)
    if job is None:
        return _with_session(JSONResponse({"error": "Job not found"}, status_code=404), new_cookie_id)
    return _with_session(JSONResponse(STORE.status(job)), new_cookie_id)


@app.get("/api/file/{job_id}/{name}")
def get_file(job_id: str, name: str, request: Request) -> Response:
    session_id, new_cookie_id = _session(request)
    job = STORE.get(session_id, job_id)
    if job is None:
        return _with_session(JSONResponse({"error": "Job not found"}, status_code=404), new_cookie_id)
    payload = STORE.file_bytes(job, name)
    if payload is None:
        return _with_session(JSONResponse({"error": "File not found"}, status_code=404), new_cookie_id)
    media = "application/json" if name.endswith(".json") else "chemical/x-mmcif"
    response = Response(content=payload, media_type=media)
    return _with_session(response, new_cookie_id)


async def _attach_msas(chains: list[dict], msa_mode: str, form, job_id: str) -> Path | None:
    if msa_mode == "colabfold":
        return None
    msa_root: Path | None = None
    for index, chain in enumerate(chains):
        if chain["molecule_type"] in ("protein", "rna"):
            msa_root = await _store_msa(chain, form.get(f"msa_file_{index}"), job_id, index) or msa_root
    return msa_root


async def _store_msa(chain: dict, upload: object, job_id: str, index: int) -> Path | None:
    if not isinstance(upload, UploadFile) or not upload.filename:
        return None
    suffix = Path(upload.filename).suffix.lower()
    data = await upload.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValueError("MSA file is too large")
    if suffix == ".a3m":
        text = data.decode("utf-8")
        if not text.strip():
            raise ValueError("MSA file is empty")
        chain["main_msa"] = text
        return None
    if suffix == ".npz":
        dest = MSA_DIR / job_id / f"c{index}"
        dest.mkdir(parents=True, exist_ok=True)
        path = dest / "colabfold_main.npz"
        path.write_bytes(data)
        chain["main_msa_file_paths"] = [str(path)]
        return MSA_DIR / job_id
    raise ValueError("Upload .a3m or .npz files only")


if STATIC_DIR.is_dir():
    app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="ui")
