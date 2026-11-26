# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Session-scoped job queue. One worker calls the AIM so a second job stays queued."""

import json
import queue
import shutil
import threading
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from aim_client import predict
from queries import chain_summary


@dataclass
class Job:
    job_id: str
    session_id: str
    sequence: str
    body: dict
    msa_dir: Path | None = None
    state: str = "queued"
    error: str = ""
    files: dict = field(default_factory=lambda: {"cif": [], "json": []})
    blobs: dict = field(default_factory=dict)


class JobStore:
    def __init__(self, inference_url: str, timeout: float) -> None:
        self._inference_url = inference_url
        self._timeout = timeout
        self._jobs: dict[str, Job] = {}
        self._sessions: dict[str, list[str]] = {}
        self._lock = threading.Lock()
        self._queue: queue.Queue[str | None] = queue.Queue()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._worker, name="protein-prediction-jobs", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._queue.put(None)

    def submit(
        self, session_id: str, body: dict, chains: list[dict], msa_dir: Path | None, job_id: str | None = None
    ) -> Job:
        job = Job(
            job_id=job_id or str(uuid.uuid4()),
            session_id=session_id,
            sequence=chain_summary(chains),
            body=body,
            msa_dir=msa_dir,
        )
        with self._lock:
            self._jobs[job.job_id] = job
            self._sessions.setdefault(session_id, []).append(job.job_id)
        self._queue.put(job.job_id)
        return job

    def get(self, session_id: str, job_id: str) -> Job | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.session_id != session_id:
                return None
            return job

    def list_jobs(self, session_id: str) -> list[dict]:
        with self._lock:
            job_ids = reversed(self._sessions.get(session_id, []))
            jobs = [self._jobs[job_id] for job_id in job_ids if job_id in self._jobs]
        return [self.status(job) for job in jobs]

    def clear_finished(self, session_id: str) -> int:
        with self._lock:
            job_ids = self._sessions.get(session_id, [])
            finished_ids = [
                job_id for job_id in job_ids if (job := self._jobs.get(job_id)) and job.state in ("completed", "failed")
            ]
            self._sessions[session_id] = [job_id for job_id in job_ids if job_id not in finished_ids]
            for job_id in finished_ids:
                del self._jobs[job_id]
        return len(finished_ids)

    def status(self, job: Job) -> dict:
        return {
            "job_id": job.job_id,
            "state": job.state,
            "sequence": job.sequence,
            "files": {"cif": list(job.files["cif"]), "json": list(job.files["json"])},
            "error": job.error,
        }

    def file_bytes(self, job: Job, name: str) -> bytes | None:
        if "/" in name or name.startswith("."):
            return None
        allowed = set(job.files["cif"]) | set(job.files["json"])
        if name not in allowed:
            return None
        return job.blobs.get(name)

    def _worker(self) -> None:
        while True:
            job_id = self._queue.get()
            try:
                if job_id is None:
                    return
                with self._lock:
                    job = self._jobs.get(job_id)
                    if job is None:
                        continue
                    job.state = "running"
                self._run(job)
            finally:
                self._queue.task_done()

    def _run(self, job: Job) -> None:
        try:
            result = predict(self._inference_url, job.body, timeout=self._timeout)
            if not result["ok"]:
                self._fail(job, result["message"])
                return
            structures = result["payload"].get("structures") or []
            if not structures:
                self._fail(job, result["payload"].get("message") or "No structure produced")
                return
            saved: list[tuple[str, str]] = []
            for index, structure in enumerate(structures):
                content = structure.get("content") or ""
                if not content:
                    continue
                name = _unique_structure_name(structure.get("record_id"), index, job.job_id, set(job.blobs))
                job.blobs[name] = content.encode()
                saved.append((name, content))
            if not saved:
                self._fail(job, "No structure produced")
                return
            confidence = dict(result["payload"].get("confidence") or {})
            if not confidence.get("sequences"):
                sequences = _output_sequences(saved)
                if sequences:
                    confidence["sequences"] = sequences
            job.blobs["confidence.json"] = json.dumps(confidence, indent=2).encode()
            with self._lock:
                job.files = {"cif": [name for name, _content in saved], "json": ["confidence.json"]}
                job.state = "completed"
        except Exception as exc:
            self._fail(job, str(exc))
        finally:
            if job.msa_dir is not None:
                shutil.rmtree(job.msa_dir, ignore_errors=True)

    def _fail(self, job: Job, message: str) -> None:
        with self._lock:
            job.state = "failed"
            job.error = message


_RESIDUE_1 = {
    "ALA": "A",
    "ARG": "R",
    "ASN": "N",
    "ASP": "D",
    "CYS": "C",
    "GLN": "Q",
    "GLU": "E",
    "GLY": "G",
    "HIS": "H",
    "ILE": "I",
    "LEU": "L",
    "LYS": "K",
    "MET": "M",
    "PHE": "F",
    "PRO": "P",
    "SER": "S",
    "THR": "T",
    "TRP": "W",
    "TYR": "Y",
    "VAL": "V",
    "MSE": "M",
    "DA": "A",
    "DT": "T",
    "DG": "G",
    "DC": "C",
    "DU": "U",
    "A": "A",
    "C": "C",
    "G": "G",
    "U": "U",
    "T": "T",
    "RA": "A",
    "RC": "C",
    "RG": "G",
    "RU": "U",
    "ADE": "A",
    "CYT": "C",
    "GUA": "G",
    "THY": "T",
    "URA": "U",
}


def _output_sequences(structures: list[tuple[str, str]]) -> list[dict]:
    """Chain sequences from each predicted mmCIF, for the JSON output."""
    found = []
    for name, content in structures:
        for item in _polymer_sequences(content):
            found.append({"structure": name, **item})
    return found


def _polymer_sequences(cif_text: str) -> list[dict]:
    tokens = list(_cif_tokens(cif_text))
    from_entities = _entity_sequences(tokens)
    if from_entities:
        return from_entities
    return _atom_sequences(tokens)


def _entity_sequences(tokens: list[str]) -> list[dict]:
    records: list[dict] = []
    current: dict | None = None
    columns: list[str] = []
    row: dict[str, str] = {}
    in_loop = False
    reading_columns = False
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token == "loop_":
            _flush_entity_row(records, row, columns)
            row = {}
            columns = []
            in_loop = True
            reading_columns = True
            index += 1
            continue
        if token.startswith("_"):
            if in_loop and reading_columns:
                columns.append(token)
                index += 1
                continue
            if in_loop:
                _flush_entity_row(records, row, columns)
                in_loop = False
                columns = []
                row = {}
            if token.startswith("_entity_poly."):
                if index + 1 >= len(tokens) or tokens[index + 1].startswith("_") or tokens[index + 1] == "loop_":
                    index += 1
                    continue
                value = tokens[index + 1]
                index += 2
                if current is None or token in current:
                    current = {}
                    records.append(current)
                current[token] = value
                continue
            current = None
            index += 1
            continue
        if in_loop and columns:
            reading_columns = False
            row[columns[len(row) % len(columns)]] = token
            if len(row) == len(columns):
                _flush_entity_row(records, row, columns)
                row = {}
        index += 1
    _flush_entity_row(records, row, columns)
    sequences = []
    for record in records:
        sequence = "".join(record.get("_entity_poly.pdbx_seq_one_letter_code", "").split())
        if not sequence or sequence in (".", "?"):
            continue
        chain_id = record.get("_entity_poly.pdbx_strand_id", "")
        if chain_id in (".", "?"):
            chain_id = ""
        item = {"sequence": sequence}
        if chain_id:
            item["chain_id"] = chain_id
        sequences.append(item)
    return sequences


def _flush_entity_row(records: list[dict], row: dict[str, str], columns: list[str]) -> None:
    if row and any(column.startswith("_entity_poly.") for column in columns):
        records.append(dict(row))


def _atom_sequences(tokens: list[str]) -> list[dict]:
    columns: list[str] = []
    row: list[str] = []
    in_atoms = False
    residues: dict[str, dict[int, str]] = {}
    order: list[str] = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token == "loop_":
            columns = []
            row = []
            in_atoms = False
            index += 1
            continue
        if token.startswith("_"):
            if not columns or (columns and not row and columns[-1].startswith("_atom_site.")):
                if token.startswith("_atom_site."):
                    columns.append(token)
                    in_atoms = True
                elif columns:
                    columns = []
                    in_atoms = False
            elif in_atoms and row:
                columns = []
                row = []
                in_atoms = False
            index += 1
            continue
        if in_atoms and columns:
            row.append(token)
            if len(row) == len(columns):
                _take_residue(residues, order, columns, row)
                row = []
        index += 1
    sequences = []
    for chain_id in order:
        letters = [residues[chain_id][seq_id] for seq_id in sorted(residues[chain_id])]
        sequence = "".join(letters)
        if sequence:
            sequences.append({"chain_id": chain_id, "sequence": sequence})
    return sequences


def _take_residue(residues: dict[str, dict[int, str]], order: list[str], columns: list[str], row: list[str]) -> None:
    values = dict(zip(columns, row))
    if values.get("_atom_site.group_PDB") != "ATOM":
        return
    model = values.get("_atom_site.pdbx_PDB_model_num", "1")
    if model not in ("1", ".", "?"):
        return
    chain_id = values.get("_atom_site.label_asym_id", "")
    seq_raw = values.get("_atom_site.label_seq_id", "")
    comp_id = values.get("_atom_site.label_comp_id", "")
    if not chain_id or chain_id in (".", "?") or not seq_raw.isdigit():
        return
    if chain_id not in residues:
        residues[chain_id] = {}
        order.append(chain_id)
    seq_id = int(seq_raw)
    if seq_id not in residues[chain_id]:
        residues[chain_id][seq_id] = _RESIDUE_1.get(comp_id.upper(), "X")


def _cif_tokens(text: str):
    lines = text.splitlines()
    index = 0
    while index < len(lines):
        line = lines[index]
        if not line.strip() or line.startswith("#"):
            index += 1
            continue
        if line.startswith(";"):
            parts = [line[1:]]
            index += 1
            while index < len(lines) and lines[index] != ";":
                parts.append(lines[index])
                index += 1
            index += 1
            yield "".join(parts)
            continue
        yield from _cif_line_tokens(line)
        index += 1


def _cif_line_tokens(line: str):
    index = 0
    size = len(line)
    while index < size:
        if line[index].isspace():
            index += 1
            continue
        if line[index] in "\"'":
            quote = line[index]
            index += 1
            start = index
            while index < size and line[index] != quote:
                index += 1
            yield line[start:index]
            index += 1
            continue
        start = index
        while index < size and not line[index].isspace():
            index += 1
        yield line[start:index]


def _unique_structure_name(record_id: object, index: int, job_id: str, used: set[str]) -> str:
    """Name a structure so two jobs with the same AIM record id do not share a download name."""
    raw = str(record_id or "").strip()
    safe = "".join(char if char.isalnum() or char in "-_" else "_" for char in raw).strip("_")
    stem = safe or f"model_{index}"
    prefix = "".join(char for char in job_id if char.isalnum())[:8] or "job"
    name = f"{prefix}_{stem}.cif"
    counter = 2
    while name in used:
        name = f"{prefix}_{stem}_{counter}.cif"
        counter += 1
    return name
