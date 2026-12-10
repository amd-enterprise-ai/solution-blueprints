# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Boltz2 adapter: serves /score and /health in front of the Boltz2 AIM (POST /v1/inference)."""

from __future__ import annotations

import asyncio
import fcntl
import hashlib
import json
import logging
import os
import shutil
import statistics
import time
import uuid
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator, Literal, Optional

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from mmseqs2 import run_mmseqs2
from pydantic import BaseModel, Field
from rdkit import Chem
from rdkit.rdBase import DisableLog

DisableLog("rdApp.error")

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
logger = logging.getLogger("boltz2_adapter")

SHARED_DIR = Path("/shared")
# Persisted, cross-request MSA cache. The first time a given protein sequence
# is seen with ``use_msa_server: true`` we query the MSA server exactly once,
# write the alignment here as a ``.a3m``, and every subsequent request (i.e.
# every later RL step) reads from this file instead of hitting the server.
MSA_CACHE_DIR = SHARED_DIR / "msa_cache"
DEFAULT_MSA_SERVER_URL = "https://api.colabfold.com"

AIM_URL = os.getenv("AIM_URL", "http://127.0.0.1:8000").rstrip("/")
# The AIM caps a whole request at 1800 s; the client must not give up first.
AIM_REQUEST_TIMEOUT_SECONDS = 1860.0
AIM_HEALTH_TIMEOUT_SECONDS = 2.0
# 429 (queue full) and 503 (MSA/queue deadline) are retried after Retry-After.
AIM_RETRY_FALLBACK_SECONDS = 5.0
AIM_RETRY_MAX_DELAY_SECONDS = 60.0
AIM_RETRY_BUDGET_SECONDS = 900.0
# How often a running batch checks whether the caller is still connected.
DISCONNECT_POLL_SECONDS = 2.0

MAX_HEAVY_ATOMS = 56
MAX_TOTAL_ATOMS = 128
STANDARD_AA = set("ACDEFGHIKLMNPQRSTVWY")

# Batches are served one at a time (FIFO) and each sends one AIM call at a time:
# the AIM owns GPU memory and runs one prediction per GPU, so parallel calls
# would only move the wait into the AIM and draw 429s. Env-tunable.
BOLTZ_MAX_CONCURRENCY = int(os.getenv("BOLTZ_MAX_CONCURRENCY", "1"))
_predict_sem = asyncio.Semaphore(BOLTZ_MAX_CONCURRENCY)

app = FastAPI(title="Boltz2 Scoring Adapter")


# ---------------------------------------------------------------------------
# Request / Response models
# ---------------------------------------------------------------------------


class ScoreParams(BaseModel):
    protein_sequence: str
    msa_path: Optional[str] = None
    use_msa_server: bool = False
    msa_server_url: str = DEFAULT_MSA_SERVER_URL
    msa_free_fallback: bool = False
    # When an explicit MSA is supplied but its query sequence differs from
    # protein_sequence, derive the sequence from the MSA (the MSA's first
    # record is the reference the alignment was built for) so the two stay
    # consistent. If False, a mismatch is reported as an explicit error.
    derive_sequence_from_msa: bool = True
    recycling_steps: int = 3
    diffusion_samples: int = 1
    sampling_steps: int = 200
    sampling_steps_affinity: int = 200
    diffusion_samples_affinity: int = 5
    affinity_mode: Literal["pred_value", "probability_binary"] = "pred_value"
    output_format: Literal["pdb", "mmcif"] = "pdb"
    affinity_mw_correction: bool = False


class ScoreRequest(BaseModel):
    smiles: list[str]
    params: ScoreParams


class ScoreResponse(BaseModel):
    scores: list[Optional[float]]
    metadata: dict[str, Any] = Field(default_factory=dict)
    artifacts: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# Input validation
# ---------------------------------------------------------------------------


def _validate_smiles(smi: str) -> tuple[bool, str]:
    """Check a single SMILES for Boltz compatibility.

    Returns (is_valid, reason) — reason is empty when valid.
    """
    mol = Chem.MolFromSmiles(smi)
    if mol is None:
        return False, f"not parseable/sanitizable by RDKit ({smi!r})"
    try:
        Chem.SanitizeMol(mol)
        Chem.Kekulize(mol, clearAromaticFlags=False)
    except Exception as exc:
        return False, f"failed extended sanitization ({exc})"
    if mol.GetNumHeavyAtoms() > MAX_HEAVY_ATOMS:
        return False, (f"{mol.GetNumHeavyAtoms()} heavy atoms exceeds Boltz limit ({MAX_HEAVY_ATOMS})")
    if mol.GetNumAtoms() > MAX_TOTAL_ATOMS:
        return False, (f"{mol.GetNumAtoms()} total atoms exceeds Boltz limit ({MAX_TOTAL_ATOMS})")
    return True, ""


def _validate_protein(req: ScoreRequest) -> list[str]:
    """Validate protein sequence — these errors reject the whole request."""
    errors: list[str] = []
    seq = req.params.protein_sequence.upper().strip()
    bad = set(seq) - STANDARD_AA
    if bad:
        errors.append(
            f"protein_sequence contains non-standard residues {sorted(bad)!r}; "
            f"Boltz affinity is protein-only (no DNA/RNA)"
        )
    return errors


def _partition_smiles(smiles: list[str]) -> tuple[list[int], list[str]]:
    """Return (valid_indices, reasons) — reasons[i] is non-empty for invalid SMILES."""
    valid_indices: list[int] = []
    reasons: list[str] = [""] * len(smiles)
    for i, smi in enumerate(smiles):
        ok, reason = _validate_smiles(smi)
        if ok:
            valid_indices.append(i)
        else:
            reasons[i] = reason
            logger.warning("smiles[%d] skipped: %s", i, reason)
    return valid_indices, reasons


# ---------------------------------------------------------------------------
# Caller-supplied path confinement
# ---------------------------------------------------------------------------


def _resolve_caller_path(raw: str) -> Path:
    """Resolve a caller-supplied path and confine it to ``SHARED_DIR``.

    This service is reachable from anywhere in the cluster and runs as root, so
    a path taken from a request body must never be used verbatim. Relative
    paths resolve under the shared volume; the fully resolved path must then
    land inside it. Both an absolute path outside it and ``../../..`` traversal
    are rejected.

    Raises ``ValueError`` with an explanatory message when the path escapes;
    callers turn that into an HTTP 400.
    """
    root = os.path.realpath(SHARED_DIR)
    try:
        resolved = os.path.realpath(os.path.join(root, raw))
    except (OSError, ValueError) as exc:
        raise ValueError(f"invalid path {raw!r}: {exc}") from exc
    if resolved == root or resolved.startswith(root.rstrip(os.sep) + os.sep):
        return Path(resolved)
    raise ValueError(f"path {raw!r} escapes the allowed directories ({SHARED_DIR})")


# ---------------------------------------------------------------------------
# MSA resolution / caching
# ---------------------------------------------------------------------------


@contextmanager
def _file_lock(lock_path: Path) -> Iterator[None]:
    """Exclusive cross-process lock so concurrent first-calls compute once."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(lock_path, "w")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(handle, fcntl.LOCK_UN)
        handle.close()


def _msa_cache_path(protein_sequence: str) -> tuple[str, Path]:
    """Return ``(digest, a3m_path)`` for a protein sequence's cached MSA."""
    seq = protein_sequence.upper().strip()
    digest = hashlib.sha1(seq.encode("utf-8")).hexdigest()  # noqa: S324
    return digest, MSA_CACHE_DIR / f"{digest}.a3m"


def _read_a3m_query_sequence(msa_path: str) -> Optional[str]:
    """Return the query (first) sequence of an a3m/fasta MSA, or None.

    The first record in an a3m is the reference/query sequence the alignment
    was built for -- exactly the sequence Boltz must fold. Relative paths
    resolve under the shared dir and the path is confined to it. Gaps are
    stripped and residues upper-cased.
    """
    try:
        p = _resolve_caller_path(msa_path)
        seq_lines: list[str] = []
        seen_header = False
        with open(p) as fh:
            for raw in fh:
                line = raw.strip()
                if not line:
                    continue
                if line.startswith(">"):
                    if seen_header:
                        break  # reached the second record; query is complete
                    seen_header = True
                    continue
                if seen_header:
                    seq_lines.append(line)
        seq = "".join(seq_lines).replace("-", "").upper()
        return seq or None
    except Exception:
        logger.debug("Could not read MSA query sequence from %r", msa_path, exc_info=True)
        return None


def _call_msa_server(protein_sequence: str, msa_server_url: str) -> str:
    """Query the MSA server once for a single sequence and return a3m text.

    Isolated into its own function so the network call is easy to stub in tests.
    """
    seq = protein_sequence.upper().strip()
    work_dir = MSA_CACHE_DIR / f"{hashlib.sha1(seq.encode()).hexdigest()}_work"  # noqa: S324
    work_dir.mkdir(parents=True, exist_ok=True)
    try:
        a3m_list = run_mmseqs2(
            [seq],
            str(work_dir / "msa"),
            use_env=True,
            use_pairing=False,
            host_url=msa_server_url,
        )
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)

    if not a3m_list or not a3m_list[0].strip():
        raise RuntimeError("MSA server returned an empty alignment")
    return a3m_list[0]


def _ensure_cached_msa(protein_sequence: str, msa_server_url: str) -> str:
    """Return a path to a ``.a3m`` for *protein_sequence*, querying the MSA
    server at most once per unique sequence.

    On a cache hit the existing file is returned immediately. On a miss the
    MSA server is queried a single time, the alignment is written to the
    shared cache as a genuine ``.a3m``, and that path is returned so all
    subsequent calls read from disk.
    """
    digest, a3m_path = _msa_cache_path(protein_sequence)
    if a3m_path.is_file() and a3m_path.stat().st_size > 0:
        logger.info("MSA cache hit for target %s -> %s", digest, a3m_path)
        return str(a3m_path)

    lock_path = MSA_CACHE_DIR / f"{digest}.lock"
    with _file_lock(lock_path):
        # Re-check under the lock: another worker may have just written it.
        if a3m_path.is_file() and a3m_path.stat().st_size > 0:
            logger.info("MSA cache hit (post-lock) for target %s", digest)
            return str(a3m_path)

        logger.info(
            "MSA cache miss for target %s; querying MSA server %s (one-time)",
            digest,
            msa_server_url,
        )
        a3m_text = _call_msa_server(protein_sequence, msa_server_url)

        tmp_path = a3m_path.with_name(f"{digest}.a3m.tmp")
        tmp_path.write_text(a3m_text)
        tmp_path.replace(a3m_path)
        logger.info("Cached MSA for target %s -> %s", digest, a3m_path)
        return str(a3m_path)


def _resolve_msa(params: ScoreParams) -> tuple[Optional[str], Optional[str]]:
    """Decide the MSA source for a request.

    Returns ``(msa_path, msa_error)``:

    * An explicit ``msa_path`` always wins (e.g. an ``.a3m`` named in the
      agent prompt) -> ``(path, None)``.
    * Otherwise (``/score`` guarantees ``use_msa_server``) we try to resolve/populate the
      shared cache so the alignment is read from a file -> ``(cached_path, None)``.
    * If the one-time server query fails we report the reason so the caller can
      surface an explicit, actionable error instead of an opaque NaN
      -> ``(None, "<reason>")``. (The AIM's own MSA server would hit the
      same unreachable host, so we do not silently retry it.)
    """
    if params.msa_path:
        # A bare relative name like "brd4_bd1.a3m" lives on the shared volume.
        # The path is confined to it (see _resolve_caller_path) so a caller
        # cannot read an arbitrary file out of the container.
        try:
            p = _resolve_caller_path(params.msa_path)
        except ValueError as exc:
            return None, str(exc)
        if not p.is_file():
            return (
                None,
                (
                    f"msa_path {params.msa_path!r} not found on the shared volume "
                    f"(looked at {p}). Use a path from list_shared_assets."
                ),
            )
        return str(p), None

    try:
        cached = _ensure_cached_msa(params.protein_sequence, params.msa_server_url)
        return cached, None
    except Exception as exc:
        logger.exception("MSA precompute/cache failed")
        return None, (f"MSA generation via the MSA server ({params.msa_server_url}) " f"failed: {exc}")


# ---------------------------------------------------------------------------
# AIM client
# ---------------------------------------------------------------------------


class AimError(Exception):
    """The AIM could not be used; the whole batch fails."""


def _make_client(timeout: float) -> httpx.AsyncClient:
    return httpx.AsyncClient(base_url=AIM_URL, timeout=httpx.Timeout(timeout, connect=10.0))


_sleep = asyncio.sleep


def _build_inference_body(
    name: str,
    smiles: str,
    protein_sequence: str,
    msa_text: Optional[str],
    params: ScoreParams,
) -> dict[str, Any]:
    """Build the ``POST /v1/inference`` body for one protein-ligand pair.

    ``msa_text`` is inline A3M; ``None`` runs the protein single-sequence
    (``msa: "empty"``).
    """
    return {
        "data": {
            "name": name,
            "sequences": [
                {"protein": {"id": "A", "sequence": protein_sequence, "msa": msa_text or "empty"}},
                {"ligand": {"id": "B", "smiles": smiles}},
            ],
            "properties": [{"affinity": {"binder": "B"}}],
            "output_format": params.output_format,
            "recycling_steps": params.recycling_steps,
            "sampling_steps": params.sampling_steps,
            "diffusion_samples": params.diffusion_samples,
            "sampling_steps_affinity": params.sampling_steps_affinity,
            "diffusion_samples_affinity": params.diffusion_samples_affinity,
            "affinity_mw_correction": params.affinity_mw_correction,
        }
    }


def _retry_delay(response: httpx.Response) -> float:
    """Seconds to wait before retrying a 429/503, from ``Retry-After``."""
    try:
        delay = float(response.headers["Retry-After"])
    except (KeyError, ValueError):
        return AIM_RETRY_FALLBACK_SECONDS
    return min(max(delay, 1.0), AIM_RETRY_MAX_DELAY_SECONDS)


def _error_text(response: httpx.Response) -> str:
    try:
        body = response.json()
        if isinstance(body, dict) and "error" in body:
            return str(body["error"])[:500]
    except ValueError:
        pass
    return response.text[:500]


async def _post_inference(client: httpx.AsyncClient, body: dict[str, Any]) -> httpx.Response:
    """POST one complex, retrying 429/503 within ``AIM_RETRY_BUDGET_SECONDS``."""
    deadline = time.monotonic() + AIM_RETRY_BUDGET_SECONDS
    while True:
        try:
            response = await client.post("/v1/inference", json=body)
        except httpx.HTTPError as exc:
            raise AimError(f"AIM request failed: {type(exc).__name__}: {exc}") from exc
        if response.status_code not in (429, 503):
            return response
        delay = _retry_delay(response)
        if time.monotonic() + delay > deadline:
            raise AimError(
                f"AIM stayed busy (HTTP {response.status_code}) for {AIM_RETRY_BUDGET_SECONDS:.0f}s: "
                f"{_error_text(response)}"
            )
        logger.info("AIM answered %d; retrying in %.0fs", response.status_code, delay)
        await _sleep(delay)


# ---------------------------------------------------------------------------
# Output files
# ---------------------------------------------------------------------------


def _write_molecule_outputs(mol_dir: Path, mol_id: str, result: dict[str, Any], output_format: str) -> None:
    """Write the best sample and its scores in the layout downstream tools read."""
    structure = result["structures"][0]
    mol_dir.mkdir(parents=True, exist_ok=True)
    (mol_dir / f"{mol_id}_model_0.{_structure_ext(output_format)}").write_text(structure["content"])

    confidence = result.get("confidence") or {}
    best: dict[str, Any] = confidence.get(structure.get("record_id")) or next(iter(confidence.values()), {})
    (mol_dir / f"confidence_{mol_id}_model_0.json").write_text(json.dumps(best))

    affinity = result.get("affinity")
    if affinity:
        (mol_dir / f"affinity_{mol_id}.json").write_text(json.dumps(affinity))


def _structure_ext(output_format: str) -> str:
    return "cif" if output_format == "mmcif" else "pdb"


# ---------------------------------------------------------------------------
# Output parsing
# ---------------------------------------------------------------------------


def _parse_molecule_outputs(
    predictions_dir: Path,
    mol_idx: int,
    affinity_mode: str,
    output_format: str,
) -> tuple[Optional[float], dict[str, Any], Optional[str]]:
    """Parse affinity, confidence, and structure path for one molecule.

    Returns ``(score, metadata_fragment, structure_path)``.
    """
    mol_id = f"mol_{mol_idx}"
    mol_dir = predictions_dir / mol_id

    if not mol_dir.is_dir():
        return None, {}, None

    # --- affinity ---
    affinity_file = mol_dir / f"affinity_{mol_id}.json"
    affinity_data: dict[str, Any] = {}
    score: Optional[float] = None
    if affinity_file.is_file():
        with open(affinity_file) as fh:
            affinity_data = json.load(fh)
        score = affinity_data.get(f"affinity_{affinity_mode}")

    # --- confidence ---
    confidence_file = mol_dir / f"confidence_{mol_id}_model_0.json"
    confidence_data: dict[str, Any] = {}
    if confidence_file.is_file():
        with open(confidence_file) as fh:
            confidence_data = json.load(fh)

    meta: dict[str, Any] = {}
    for key in (
        "affinity_pred_value",
        "affinity_probability_binary",
        "affinity_pred_value1",
        "affinity_pred_value2",
        "affinity_probability_binary1",
        "affinity_probability_binary2",
    ):
        if key in affinity_data:
            meta[key] = affinity_data[key]
    for key in ("confidence_score", "ligand_iptm"):
        if key in confidence_data:
            meta[key] = confidence_data[key]

    # --- structure ---
    structure_file = mol_dir / f"{mol_id}_model_0.{_structure_ext(output_format)}"
    structure_path: Optional[str] = None
    if structure_file.is_file():
        structure_path = str(structure_file)

    return score, meta, structure_path


def _assemble_response(
    predictions_dir: Path,
    n_molecules: int,
    affinity_mode: str,
    output_format: str,
) -> ScoreResponse:
    scores: list[Optional[float]] = []
    metadata: dict[str, list] = {}
    structures: list[Optional[str]] = []

    for idx in range(n_molecules):
        score, meta, struct_path = _parse_molecule_outputs(
            predictions_dir,
            idx,
            affinity_mode,
            output_format,
        )
        scores.append(score)
        structures.append(struct_path)
        for key, value in meta.items():
            metadata.setdefault(key, [None] * idx)
            metadata[key].append(value)
        for key in metadata:
            if key not in meta:
                metadata[key].append(None)

    return ScoreResponse(
        scores=scores,
        metadata=metadata,
        artifacts={"structures": structures},
    )


# ---------------------------------------------------------------------------
# Requests in progress and AIM state (reported on /health)
# ---------------------------------------------------------------------------


@dataclass
class _TrackedRequest:
    id: str
    molecules: int
    started: float
    started_at: float
    # waiting (for the queue slot) | preparing (MSA) | running
    stage: str = "waiting"
    done: int = 0
    molecule_started: Optional[float] = None


_requests: dict[str, _TrackedRequest] = {}
_durations: deque[float] = deque(maxlen=20)
_completed = 0
_aim_seen_ready = False


def _active_requests() -> list[dict[str, Any]]:
    now = time.monotonic()
    active = []
    for entry in _requests.values():
        left = max(0, entry.molecules - entry.done)
        running = 1 if entry.stage == "running" and left else 0
        queued = left - running if entry.stage in ("waiting", "running") else 0
        if entry.stage == "preparing":
            state = "preparing"
        elif queued and not running:
            state = "queued"
        else:
            state = "running"
        active.append(
            {
                "id": entry.id,
                "molecules": entry.molecules,
                "done": entry.done,
                "queued": queued,
                "running": running,
                "state": state,
                "started_at": round(entry.started_at, 3),
                "elapsed_s": round(now - entry.started, 1),
                "running_s": [round(now - entry.molecule_started, 1)] if running and entry.molecule_started else [],
            }
        )
    return active


async def _aim_health() -> tuple[bool, str]:
    """Ask the AIM whether it is ready; ``(ready, reason_when_not)``."""
    try:
        async with _make_client(AIM_HEALTH_TIMEOUT_SECONDS) as client:
            response = await client.get("/health")
    except httpx.HTTPError as exc:
        return False, f"AIM /health unreachable: {type(exc).__name__}"
    if response.status_code == 200:
        return True, ""
    return False, f"AIM /health answered HTTP {response.status_code}"


@app.get("/livez")
async def livez() -> dict[str, str]:
    """Process liveness only; never calls the AIM."""
    return {"status": "ok"}


@app.get("/health")
async def health() -> JSONResponse:
    """Adapter and AIM state. HTTP 503 until the AIM is ready, so callers wait."""
    global _aim_seen_ready
    requests = _active_requests()
    busy = any(r["running"] for r in requests)
    ready, reason = await _aim_health()
    # A busy AIM may be slow to answer /health; a running prediction proves it is up.
    if not ready and busy and _aim_seen_ready:
        ready = True
    if ready:
        _aim_seen_ready = True

    worker: dict[str, Any] = {"id": "aim", "device": "aim", "completed": _completed}
    if ready:
        worker["state"] = "busy" if busy else "ready"
    else:
        worker["state"] = "failed" if _aim_seen_ready else "loading"
        worker["error"] = reason
    body = {
        "status": "ok" if ready else ("unavailable" if _aim_seen_ready else "loading"),
        "mode": "aim",
        "workers": [worker],
        "queue_length": sum(r["queued"] for r in requests),
        "molecule_s": round(statistics.median(_durations), 1) if _durations else None,
        "requests": requests,
    }
    return JSONResponse(body, status_code=200 if ready else 503)


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@app.post("/score", response_model=ScoreResponse)
async def score(request: ScoreRequest, http_request: Request) -> ScoreResponse:
    params = request.params

    # --- Fast validation ---
    if not params.msa_path and not params.use_msa_server:
        raise HTTPException(
            status_code=400,
            detail=("Either 'msa_path' or 'use_msa_server: true' must be provided. " "Boltz2 requires an MSA source."),
        )

    # Reject an out-of-bounds msa_path here, so the caller gets an explicit 400.
    if params.msa_path:
        try:
            _resolve_caller_path(params.msa_path)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    protein_errors = _validate_protein(request)
    if protein_errors:
        raise HTTPException(status_code=422, detail=protein_errors)

    valid_indices, skip_reasons = _partition_smiles(request.smiles)
    n_total = len(request.smiles)

    if not valid_indices:
        logger.warning("All %d SMILES failed validation — returning None scores", n_total)
        return ScoreResponse(
            scores=[None] * n_total,
            metadata={"skip_reason": skip_reasons},
        )

    valid_smiles = [request.smiles[i] for i in valid_indices]
    logger.info(
        "Batch: %d/%d SMILES valid, %d skipped",
        len(valid_smiles),
        n_total,
        n_total - len(valid_smiles),
    )

    tracked = _TrackedRequest(
        id=uuid.uuid4().hex[:12],
        molecules=len(valid_smiles),
        started=time.monotonic(),
        started_at=time.time(),
    )
    _requests[tracked.id] = tracked
    try:
        # Batches are serialized (FIFO) so one GPU never gets overlapping calls.
        async with _predict_sem:
            tracked.stage = "preparing"
            task = asyncio.create_task(
                _run_prediction(params, valid_smiles, valid_indices, skip_reasons, n_total, tracked)
            )
            try:
                # If the client goes away (agent exits / job killed), stop
                # sending molecules. The slot is held until the task unwinds.
                while True:
                    done, _ = await asyncio.wait({task}, timeout=DISCONNECT_POLL_SECONDS)
                    if done:
                        break
                    if await http_request.is_disconnected():
                        logger.warning("Client disconnected — cancelling prediction")
                        task.cancel()
                        await asyncio.gather(task, return_exceptions=True)
                        raise HTTPException(status_code=499, detail="Client disconnected")
            finally:
                if not task.done():
                    task.cancel()
            return task.result()
    finally:
        _requests.pop(tracked.id, None)


async def _run_prediction(
    params: ScoreParams,
    valid_smiles: list[str],
    valid_indices: list[int],
    skip_reasons: list[str],
    n_total: int,
    tracked: _TrackedRequest,
) -> ScoreResponse:
    """MSA resolution, one AIM call per molecule and response assembly."""
    global _completed
    batch_id = uuid.uuid4().hex[:12]
    predictions_dir = SHARED_DIR / "predictions" / f"out_{batch_id}" / f"boltz_results_batch_{batch_id}" / "predictions"

    try:
        # Resolve the MSA source once per request: explicit a3m > shared cache
        # (populated from a single MSA-server query).
        effective_msa_path, msa_error = await asyncio.to_thread(_resolve_msa, params)

        # No usable MSA and generation failed. Two options:
        #   * If msa_free_fallback is enabled, degrade to single-sequence
        #     (msa: empty) so a structure is still produced (reduced
        #     confidence) rather than losing the run entirely.
        #   * Otherwise abort with an explicit, actionable reason instead of a
        #     doomed run that surfaces as an opaque NaN.
        msa_free = False
        msa_note: Optional[str] = None
        if msa_error:
            if params.msa_free_fallback:
                msa_free = True
                msa_note = (
                    f"MSA-free (single-sequence) mode used: the MSA server was "
                    f"unavailable ({msa_error}). Structure and affinity "
                    "confidence are reduced; provide a local .a3m "
                    "(target.msa_path) for a full-quality cofold."
                )
                logger.warning("Batch %s: %s", batch_id, msa_note)
            else:
                reason = (
                    f"Cofold aborted: {msa_error}. No precomputed MSA was "
                    "available for this target. Provide a local .a3m (set "
                    "target.msa_path, e.g. a file on the shared volume) or use "
                    "a target that already has an MSA."
                )
                logger.error("Batch %s: %s", batch_id, reason)
                return ScoreResponse(
                    scores=[None] * n_total,
                    metadata={
                        "skip_reason": [reason] * n_total,
                        "msa_error": [msa_error] * n_total,
                    },
                    artifacts={"structures": [None] * n_total},
                )

        # Reconcile the target sequence with the MSA's query sequence. The AIM
        # rejects an A3M whose rows differ in length from the sequence; a
        # mismatch (e.g. full-length target + domain-only MSA) is resolved by
        # deriving the sequence from the MSA (default) or aborting explicitly.
        protein_sequence = params.protein_sequence.upper().strip()
        seq_note: Optional[str] = None
        msa_text: Optional[str] = None
        if effective_msa_path and not msa_free:
            msa_seq = _read_a3m_query_sequence(effective_msa_path)
            target_seq = protein_sequence
            if msa_seq and msa_seq != target_seq:
                if params.derive_sequence_from_msa:
                    seq_note = (
                        f"protein_sequence ({len(target_seq)} aa) did not match "
                        f"the MSA query ({len(msa_seq)} aa); used the MSA's query "
                        "sequence so the alignment and folded structure are "
                        "consistent."
                    )
                    logger.warning("Batch %s: %s", batch_id, seq_note)
                    protein_sequence = msa_seq
                else:
                    reason = (
                        f"MSA/sequence mismatch: the MSA is for a "
                        f"{len(msa_seq)}-aa sequence but protein_sequence is "
                        f"{len(target_seq)} aa. Provide the matching (domain) "
                        "sequence, or enable derive_sequence_from_msa."
                    )
                    logger.error("Batch %s: %s", batch_id, reason)
                    return ScoreResponse(
                        scores=[None] * n_total,
                        metadata={"skip_reason": [reason] * n_total},
                        artifacts={"structures": [None] * n_total},
                    )
            msa_text = Path(effective_msa_path).read_text()
            logger.info("MSA source for batch %s: file %s", batch_id, effective_msa_path)
        else:
            logger.info("MSA source for batch %s: none (single-sequence)", batch_id)

        # One AIM call at a time: a GPU runs one prediction, and parallel calls
        # would only draw 429s.
        tracked.stage = "running"
        async with _make_client(AIM_REQUEST_TIMEOUT_SECONDS) as client:
            for batch_idx, smiles in enumerate(valid_smiles):
                mol_id = f"mol_{batch_idx}"
                tracked.molecule_started = time.monotonic()
                body = _build_inference_body(mol_id, smiles, protein_sequence, msa_text, params)
                response = await _post_inference(client, body)
                failure = _store_result(
                    response, predictions_dir / mol_id, mol_id, params.output_format, params.affinity_mode
                )
                if failure:
                    skip_reasons[valid_indices[batch_idx]] = failure
                    logger.warning("smiles[%d] skipped: %s", valid_indices[batch_idx], failure)
                else:
                    _durations.append(time.monotonic() - tracked.molecule_started)
                    _completed += 1
                tracked.done += 1

        valid_response = _assemble_response(
            predictions_dir,
            len(valid_smiles),
            params.affinity_mode,
            params.output_format,
        )

        scores: list[Optional[float]] = [None] * n_total
        for batch_idx, orig_idx in enumerate(valid_indices):
            scores[orig_idx] = valid_response.scores[batch_idx]

        metadata: dict[str, Any] = {"skip_reason": skip_reasons}
        for key, values in valid_response.metadata.items():
            full: list[Any] = [None] * n_total
            for batch_idx, orig_idx in enumerate(valid_indices):
                full[orig_idx] = values[batch_idx]
            metadata[key] = full

        # Flag reduced-confidence MSA-free runs and sequence-alignment fixes so
        # the reason is visible downstream (scorer surfaces it; agent can warn
        # the user). These two notes are mutually exclusive (msa_note only when
        # running MSA-free; seq_note only when an MSA file is used).
        note = msa_note or seq_note
        if note:
            metadata["msa_note"] = [note] * n_total

        artifacts: dict[str, Any] = {}
        if "structures" in valid_response.artifacts:
            structs: list[Optional[str]] = [None] * n_total
            for batch_idx, orig_idx in enumerate(valid_indices):
                structs[orig_idx] = valid_response.artifacts["structures"][batch_idx]
            artifacts["structures"] = structs

        return ScoreResponse(scores=scores, metadata=metadata, artifacts=artifacts)

    except HTTPException:
        raise
    except asyncio.CancelledError:
        logger.info("Prediction for batch %s cancelled (client disconnected)", batch_id)
        raise
    except AimError as exc:
        logger.error("Batch %s failed: %s", batch_id, exc)
        raise HTTPException(status_code=500, detail={"error": "Boltz2 AIM request failed", "detail": str(exc)})
    except Exception as exc:
        logger.exception("Unexpected error during scoring")
        raise HTTPException(
            status_code=500,
            detail={"error": str(exc)},
        )


def _store_result(
    response: httpx.Response, mol_dir: Path, mol_id: str, output_format: str, affinity_mode: str
) -> Optional[str]:
    """Write a successful AIM answer to disk; return a skip reason otherwise.

    A reply without the requested affinity value (missing or null) is a skip, so
    the empty score has a reason. The structure and confidence files are still
    written: the fold is valid and downstream tools can use it.
    """
    status = response.status_code
    if status == 200:
        try:
            result = response.json()
            _write_molecule_outputs(mol_dir, mol_id, result, output_format)
            affinity = result.get("affinity")
            key = f"affinity_{affinity_mode}"
            if not isinstance(affinity, dict) or affinity.get(key) is None:
                have = sorted(affinity) if isinstance(affinity, dict) else None
                return (
                    f"Boltz2 AIM reply has no value for {key!r} (missing or null); affinity keys in the reply: {have}"
                )
            return None
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            return f"Boltz2 AIM returned an unusable result ({type(exc).__name__}: {exc})"
    if status in (400, 422):
        return f"Boltz2 AIM rejected the request (HTTP {status}): {_error_text(response)}"
    if status in (500, 504):
        return f"Boltz2 AIM prediction failed (HTTP {status}): {_error_text(response)}"
    raise AimError(f"unexpected AIM answer HTTP {status}: {_error_text(response)}")
