# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Tests for the Boltz2 AIM adapter (services/boltz/app.py) against a fake AIM."""

from __future__ import annotations

import asyncio
import importlib.util
import io
import json
import sys
import tarfile
import threading
from pathlib import Path
from typing import Any, Callable

import httpx
import pytest
from fastapi.testclient import TestClient

SERVICE_DIR = Path(__file__).resolve().parents[2] / "services" / "boltz"

PROTEIN = "ACDEFGHIKLMNPQRSTVWY"
A3M = f">query\n{PROTEIN}\n>hit1\nACDEFG-IKLMNPQRSTVWY\n"
ETHANOL = "CCO"
TOLUENE = "Cc1ccccc1"
TOO_BIG = "C" * 60


def _load_adapter():
    sys.path.insert(0, str(SERVICE_DIR))
    try:
        spec = importlib.util.spec_from_file_location("boltz_adapter_app", SERVICE_DIR / "app.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(SERVICE_DIR))
    return module


adapter = _load_adapter()


def _ok_result(data: dict[str, Any]) -> dict[str, Any]:
    record_id = f"{data['name']}_model_0"
    return {
        "structures": [
            {"record_id": record_id, "format": data["output_format"], "content": f"STRUCTURE {data['name']}\n"},
            {"record_id": f"{data['name']}_model_1", "format": data["output_format"], "content": "OTHER\n"},
        ],
        "confidence": {
            f"{data['name']}_model_1": {"confidence_score": 0.1},
            record_id: {"confidence_score": 0.9, "ligand_iptm": 0.8, "ptm": 0.7},
        },
        "affinity": {"affinity_pred_value": 0.5, "affinity_probability_binary": 0.75},
        "timing": {"runtime_s": 1.0},
    }


class FakeAim:
    """In-process AIM. ``script[name]`` lists responses to give before the default success."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.script: dict[str, list[Callable[[], httpx.Response]]] = {}
        self.health_status = 200
        self.health_error = False
        self.health_calls = 0
        self.in_flight = 0
        self.max_in_flight = 0

    async def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            self.health_calls += 1
            if self.health_error:
                raise httpx.ConnectError("refused", request=request)
            return httpx.Response(self.health_status)
        assert request.url.path == "/v1/inference"
        data = json.loads(request.content)["data"]
        self.calls.append(data)
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            await asyncio.sleep(0)
            queue = self.script.get(data["name"])
            if queue:
                return queue.pop(0)()
            return httpx.Response(200, json=_ok_result(data))
        finally:
            self.in_flight -= 1


def _error(status: int, message: str = "boom", headers: dict[str, str] | None = None) -> Callable[[], httpx.Response]:
    return lambda: httpx.Response(status, json={"error": message}, headers=headers)


@pytest.fixture
def aim(monkeypatch, tmp_path):
    fake = FakeAim()
    shared = tmp_path / "shared"
    shared.mkdir()
    (shared / "target.a3m").write_text(A3M)
    sleeps: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    monkeypatch.setattr(adapter, "SHARED_DIR", shared)
    monkeypatch.setattr(adapter, "MSA_CACHE_DIR", shared / "msa_cache")
    monkeypatch.setattr(adapter, "_sleep", fake_sleep)
    monkeypatch.setattr(
        adapter,
        "_make_client",
        lambda timeout: httpx.AsyncClient(base_url="http://aim", transport=httpx.MockTransport(fake.handle)),
    )
    monkeypatch.setattr(adapter, "_predict_sem", asyncio.Semaphore(1))
    monkeypatch.setattr(adapter, "_requests", {})
    monkeypatch.setattr(adapter, "_durations", adapter.deque(maxlen=20))
    monkeypatch.setattr(adapter, "_completed", 0)
    monkeypatch.setattr(adapter, "_aim_seen_ready", False)
    fake.shared = shared
    fake.sleeps = sleeps
    return fake


def _score(client: TestClient, smiles: list[str], **params: Any) -> httpx.Response:
    body = {"protein_sequence": PROTEIN, "msa_path": "target.a3m", **params}
    return client.post("/score", json={"smiles": smiles, "params": body})


@pytest.fixture
def client(aim):
    return TestClient(adapter.app)


def _mol_dir(aim: FakeAim, idx: int) -> Path:
    (batch,) = (aim.shared / "predictions").glob("out_*")
    (results,) = batch.glob("boltz_results_batch_*")
    return results / "predictions" / f"mol_{idx}"


# ---------------------------------------------------------------------------
# Request body and MSA handling
# ---------------------------------------------------------------------------


def test_request_body_has_inline_msa_and_affinity(aim, client):
    resp = _score(
        client,
        [TOLUENE],
        recycling_steps=4,
        sampling_steps=123,
        diffusion_samples=2,
        sampling_steps_affinity=77,
        diffusion_samples_affinity=3,
        affinity_mw_correction=True,
    )
    assert resp.status_code == 200
    (data,) = aim.calls
    assert data["name"] == "mol_0"
    assert data["sequences"] == [
        {"protein": {"id": "A", "sequence": PROTEIN, "msa": A3M}},
        {"ligand": {"id": "B", "smiles": TOLUENE}},
    ]
    assert data["properties"] == [{"affinity": {"binder": "B"}}]
    assert data["output_format"] == "pdb"
    assert data["recycling_steps"] == 4
    assert data["sampling_steps"] == 123
    assert data["diffusion_samples"] == 2
    assert data["sampling_steps_affinity"] == 77
    assert data["diffusion_samples_affinity"] == 3
    assert data["affinity_mw_correction"] is True
    assert "use_msa_server" not in data


def test_msa_free_fallback_sends_empty_msa(aim, client, monkeypatch):
    def fail(sequence: str, url: str) -> str:
        raise RuntimeError("server down")

    monkeypatch.setattr(adapter, "_call_msa_server", fail)
    resp = _score(client, [TOLUENE], msa_path=None, use_msa_server=True, msa_free_fallback=True)
    assert resp.status_code == 200
    assert aim.calls[0]["sequences"][0]["protein"]["msa"] == "empty"
    assert "MSA-free" in resp.json()["metadata"]["msa_note"][0]


def test_msa_server_failure_without_fallback_skips_everything(aim, client, monkeypatch):
    def fail(sequence: str, url: str) -> str:
        raise RuntimeError("server down")

    monkeypatch.setattr(adapter, "_call_msa_server", fail)
    resp = _score(client, [TOLUENE, ETHANOL], msa_path=None, use_msa_server=True)
    body = resp.json()
    assert body["scores"] == [None, None]
    assert "Cofold aborted" in body["metadata"]["skip_reason"][0]
    assert aim.calls == []


def test_msa_server_result_is_cached_once(aim, client, monkeypatch):
    queries: list[str] = []

    def fake_server(sequence: str, url: str) -> str:
        queries.append(sequence)
        return A3M

    monkeypatch.setattr(adapter, "_call_msa_server", fake_server)
    for _ in range(2):
        assert _score(client, [TOLUENE], msa_path=None, use_msa_server=True).status_code == 200
    assert queries == [PROTEIN]
    assert aim.calls[1]["sequences"][0]["protein"]["msa"] == A3M
    assert len(list((aim.shared / "msa_cache").glob("*.a3m"))) == 1


def test_sequence_is_derived_from_msa_query(aim, client):
    resp = _score(client, [TOLUENE], protein_sequence="ACDEFGHIKLMNPQRSTVWYAAAA")
    assert resp.status_code == 200
    assert aim.calls[0]["sequences"][0]["protein"]["sequence"] == PROTEIN
    assert "did not match" in resp.json()["metadata"]["msa_note"][0]


def test_sequence_mismatch_without_derive_is_reported(aim, client):
    resp = _score(client, [TOLUENE], protein_sequence="ACDEFGHIKLMNPQRSTVWYAAAA", derive_sequence_from_msa=False)
    body = resp.json()
    assert body["scores"] == [None]
    assert "MSA/sequence mismatch" in body["metadata"]["skip_reason"][0]
    assert aim.calls == []


# ---------------------------------------------------------------------------
# Output layout and response
# ---------------------------------------------------------------------------


def test_files_and_response_layout(aim, client):
    resp = _score(client, [TOLUENE, ETHANOL])
    body = resp.json()
    assert body["scores"] == [0.5, 0.5]
    assert body["metadata"]["confidence_score"] == [0.9, 0.9]
    assert body["metadata"]["ligand_iptm"] == [0.8, 0.8]
    assert body["metadata"]["affinity_probability_binary"] == [0.75, 0.75]
    assert body["metadata"]["skip_reason"] == ["", ""]

    for idx in (0, 1):
        mol_dir = _mol_dir(aim, idx)
        assert (mol_dir / f"mol_{idx}_model_0.pdb").read_text() == f"STRUCTURE mol_{idx}\n"
        assert json.loads((mol_dir / f"confidence_mol_{idx}_model_0.json").read_text())["confidence_score"] == 0.9
        assert json.loads((mol_dir / f"affinity_mol_{idx}.json").read_text())["affinity_pred_value"] == 0.5
        assert body["artifacts"]["structures"][idx] == str(mol_dir / f"mol_{idx}_model_0.pdb")


def test_mmcif_structure_is_written_as_cif(aim, client):
    resp = _score(client, [TOLUENE], output_format="mmcif")
    assert aim.calls[0]["output_format"] == "mmcif"
    assert resp.json()["artifacts"]["structures"][0].endswith("mol_0_model_0.cif")


def test_too_large_molecule_is_skipped_and_indices_are_remapped(aim, client):
    resp = _score(client, [TOO_BIG, TOLUENE])
    body = resp.json()
    assert body["scores"] == [None, 0.5]
    assert "heavy atoms exceeds" in body["metadata"]["skip_reason"][0]
    assert body["metadata"]["skip_reason"][1] == ""
    assert body["metadata"]["confidence_score"] == [None, 0.9]
    assert body["artifacts"]["structures"][0] is None
    assert body["artifacts"]["structures"][1].endswith("mol_0_model_0.pdb")
    assert [call["name"] for call in aim.calls] == ["mol_0"]


def test_only_too_large_molecules_make_no_aim_call(aim, client):
    body = _score(client, [TOO_BIG]).json()
    assert body["scores"] == [None]
    assert "heavy atoms" in body["metadata"]["skip_reason"][0]
    assert aim.calls == []


# ---------------------------------------------------------------------------
# AIM errors and retries
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("status", [400, 422])
def test_rejected_request_becomes_skip_reason(aim, client, status):
    aim.script["mol_1"] = [_error(status, "Invalid request. sequences: bad")]
    body = _score(client, [TOLUENE, ETHANOL, "CCN"]).json()
    assert body["scores"] == [0.5, None, 0.5]
    assert f"HTTP {status}" in body["metadata"]["skip_reason"][1]
    assert "Invalid request" in body["metadata"]["skip_reason"][1]
    assert body["artifacts"]["structures"][1] is None


def test_failed_prediction_becomes_skip_reason(aim, client):
    aim.script["mol_0"] = [_error(500, "Prediction failed")]
    body = _score(client, [TOLUENE, ETHANOL]).json()
    assert body["scores"] == [None, 0.5]
    assert "HTTP 500" in body["metadata"]["skip_reason"][0]


@pytest.mark.parametrize(
    "payload",
    [
        {"structures": []},
        {"structures": [{"record_id": "mol_0_model_0"}]},
        {"structures": ["text"]},
        {"structures": None},
        [],
    ],
)
def test_unusable_result_becomes_skip_reason(aim, client, payload):
    aim.script["mol_0"] = [lambda: httpx.Response(200, json=payload)]
    body = _score(client, [TOLUENE, ETHANOL]).json()
    assert body["scores"] == [None, 0.5]
    assert "unusable result" in body["metadata"]["skip_reason"][0]
    assert body["metadata"]["skip_reason"][1] == ""


def test_gateway_timeout_becomes_skip_reason(aim, client):
    aim.script["mol_0"] = [_error(504, "timed out")]
    body = _score(client, [TOLUENE, ETHANOL]).json()
    assert body["scores"] == [None, 0.5]
    assert "HTTP 504" in body["metadata"]["skip_reason"][0]


def test_aim_rejection_maps_to_the_original_index(aim, client):
    aim.script["mol_1"] = [_error(400, "bad ligand")]
    body = _score(client, [TOO_BIG, TOLUENE, ETHANOL]).json()
    assert body["scores"] == [None, 0.5, None]
    reasons = body["metadata"]["skip_reason"]
    assert "heavy atoms" in reasons[0]
    assert reasons[1] == ""
    assert "bad ligand" in reasons[2]
    assert [c["name"] for c in aim.calls] == ["mol_0", "mol_1"]
    assert body["artifacts"]["structures"][2] is None


def test_unexpected_exception_fails_the_batch(aim, client, monkeypatch):
    def broken(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("disk full")

    monkeypatch.setattr(adapter, "_assemble_response", broken)
    resp = _score(client, [TOLUENE])
    assert resp.status_code == 500
    assert resp.json()["detail"] == {"error": "disk full"}
    assert adapter._requests == {}


def test_unexpected_status_fails_the_batch(aim, client):
    aim.script["mol_0"] = [_error(502, "bad gateway")]
    resp = _score(client, [TOLUENE])
    assert resp.status_code == 500
    assert "502" in resp.json()["detail"]["detail"]


def test_unreachable_aim_fails_the_batch(aim, client, monkeypatch):
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    monkeypatch.setattr(
        adapter,
        "_make_client",
        lambda timeout: httpx.AsyncClient(base_url="http://aim", transport=httpx.MockTransport(refuse)),
    )
    resp = _score(client, [TOLUENE])
    assert resp.status_code == 500
    assert "ConnectError" in resp.json()["detail"]["detail"]


def test_batch_of_eight_finishes_through_busy_answers(aim, client):
    for idx in (1, 4):
        aim.script[f"mol_{idx}"] = [_error(429, "queue full", {"Retry-After": "7"})]
    aim.script["mol_6"] = [_error(503, "deadline", {"Retry-After": "3"}), _error(429, "queue full")]
    smiles = ["C" * (n + 1) for n in range(8)]
    body = _score(client, smiles).json()
    assert body["scores"] == [0.5] * 8
    assert body["metadata"]["skip_reason"] == [""] * 8
    assert aim.sleeps == [7, 7, 3, adapter.AIM_RETRY_FALLBACK_SECONDS]
    assert aim.max_in_flight == 1
    assert [c["name"] for c in aim.calls].count("mol_6") == 3


@pytest.mark.parametrize(
    "headers, expected",
    [
        ({"Retry-After": "12"}, 12.0),
        ({"Retry-After": "100000"}, 60.0),
        ({"Retry-After": "0"}, 1.0),
        ({"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"}, 5.0),
        ({}, 5.0),
    ],
)
def test_retry_delay(headers, expected):
    assert adapter._retry_delay(httpx.Response(429, headers=headers)) == expected


def test_busy_aim_past_the_budget_fails_the_batch(aim, client, monkeypatch):
    aim.script["mol_0"] = [_error(429, "queue full")] * 3
    monkeypatch.setattr(adapter, "AIM_RETRY_BUDGET_SECONDS", 0.0)
    resp = _score(client, [TOLUENE])
    assert resp.status_code == 500
    assert "stayed busy" in resp.json()["detail"]["detail"]
    assert aim.sleeps == []


class _Connected:
    async def is_disconnected(self) -> bool:
        return False


def _score_request(smiles: list[str]) -> Any:
    params = adapter.ScoreParams(protein_sequence=PROTEIN, msa_path="target.a3m")
    return adapter.ScoreRequest(smiles=smiles, params=params)


def _use_transport(monkeypatch, handler: Callable[..., Any]) -> None:
    monkeypatch.setattr(
        adapter,
        "_make_client",
        lambda timeout: httpx.AsyncClient(base_url="http://aim", transport=httpx.MockTransport(handler)),
    )


async def _until(condition: Callable[[], bool]) -> None:
    async def poll() -> None:
        while not condition():
            await asyncio.sleep(0)

    await asyncio.wait_for(poll(), timeout=5)


def test_client_disconnect_stops_the_batch(aim, monkeypatch):
    monkeypatch.setattr(adapter, "DISCONNECT_POLL_SECONDS", 0.01)
    started: list[str] = []
    in_flight = asyncio.Event()
    cancelled: list[str] = []

    async def hang(request: httpx.Request) -> httpx.Response:
        started.append(json.loads(request.content)["data"]["name"])
        in_flight.set()
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            cancelled.append(started[-1])
            raise
        return httpx.Response(200)

    class GoneOnceInFlight:
        async def is_disconnected(self) -> bool:
            return in_flight.is_set()

    _use_transport(monkeypatch, hang)

    async def scenario() -> adapter.ScoreResponse:
        with pytest.raises(adapter.HTTPException) as exc_info:
            await asyncio.wait_for(adapter.score(_score_request([TOLUENE, ETHANOL]), GoneOnceInFlight()), timeout=5)
        assert exc_info.value.status_code == 499
        assert cancelled == ["mol_0"]  # the in-flight AIM request coroutine was cancelled
        await asyncio.sleep(0.05)
        assert started == ["mol_0"]
        assert adapter._requests == {}

        # The slot is free: a following request reaches the AIM and succeeds.
        _use_transport(monkeypatch, aim.handle)
        return await asyncio.wait_for(adapter.score(_score_request([TOLUENE]), _Connected()), timeout=5)

    assert asyncio.run(scenario()).scores == [0.5]


def test_concurrent_batches_run_one_after_the_other(aim, monkeypatch):
    log: list[str] = []
    first_started = asyncio.Event()
    release = asyncio.Event()

    async def gated(request: httpx.Request) -> httpx.Response:
        name = json.loads(request.content)["data"]["name"]
        log.append(f"start {name}")
        if len(log) == 1:
            first_started.set()
            await release.wait()
        log.append(f"end {name}")
        return await aim.handle(request)

    _use_transport(monkeypatch, gated)

    async def scenario() -> list[adapter.ScoreResponse]:
        first = asyncio.create_task(adapter.score(_score_request([TOLUENE]), _Connected()))
        await asyncio.wait_for(first_started.wait(), timeout=5)
        second = asyncio.create_task(adapter.score(_score_request([ETHANOL]), _Connected()))
        await _until(lambda: len(adapter._requests) == 2)
        assert adapter._predict_sem.locked()
        assert sorted(r.stage for r in adapter._requests.values()) == ["running", "waiting"]
        assert log == ["start mol_0"]  # the second batch has not reached the AIM
        release.set()
        return await asyncio.wait_for(asyncio.gather(first, second), timeout=5)

    results = asyncio.run(scenario())
    assert [r.scores for r in results] == [[0.5], [0.5]]
    assert log == ["start mol_0", "end mol_0", "start mol_0", "end mol_0"]


def test_health_tracks_a_real_score_request(aim, monkeypatch):
    first_started = asyncio.Event()
    release = asyncio.Event()

    async def gated(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/inference" and json.loads(request.content)["data"]["name"] == "mol_1":
            first_started.set()
            await release.wait()
        return await aim.handle(request)

    _use_transport(monkeypatch, gated)

    async def snapshot() -> dict[str, Any]:
        return json.loads((await adapter.health()).body)

    async def scenario() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        running = asyncio.create_task(adapter.score(_score_request([TOLUENE, ETHANOL, "CCN"]), _Connected()))
        await asyncio.wait_for(first_started.wait(), timeout=5)
        mid_batch = await snapshot()
        waiting = asyncio.create_task(adapter.score(_score_request([TOLUENE]), _Connected()))
        await asyncio.sleep(0.05)
        with_waiting = await snapshot()
        release.set()
        await asyncio.wait_for(asyncio.gather(running, waiting), timeout=5)
        return mid_batch, with_waiting, await snapshot()

    mid_batch, with_waiting, after = asyncio.run(scenario())
    (req,) = mid_batch["requests"]
    assert (req["molecules"], req["done"], req["running"], req["queued"], req["state"]) == (3, 1, 1, 1, "running")
    assert mid_batch["workers"][0]["state"] == "busy"
    assert mid_batch["queue_length"] == 1
    states = {r["molecules"]: r for r in with_waiting["requests"]}
    assert states[1]["state"] == "queued" and states[1]["queued"] == 1
    assert with_waiting["queue_length"] == 2
    assert after["requests"] == []
    assert after["workers"][0]["completed"] == 4


def test_msa_download_cannot_write_outside_its_work_dir(tmp_path, monkeypatch):
    mmseqs2 = sys.modules["mmseqs2"]
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        evil = b"owned"
        info = tarfile.TarInfo("../escape.txt")
        info.size = len(evil)
        tar.addfile(info, io.BytesIO(evil))
        a3m = f">101\n{PROTEIN}\n".encode()
        info = tarfile.TarInfo("uniref.a3m")
        info.size = len(a3m)
        tar.addfile(info, io.BytesIO(a3m))

    class Reply:
        status_code = 200
        content = buf.getvalue()

        def raise_for_status(self) -> None:
            pass

        def json(self) -> dict[str, str]:
            return {"status": "COMPLETE", "id": "job"}

    monkeypatch.setattr(mmseqs2.requests, "post", lambda *a, **k: Reply())
    monkeypatch.setattr(mmseqs2.requests, "get", lambda *a, **k: Reply())
    work = tmp_path / "work"
    work.mkdir()
    with pytest.raises(tarfile.FilterError):
        mmseqs2.run_mmseqs2([PROTEIN], str(work / "msa"), use_env=False)
    assert not (work / "escape.txt").exists()
    assert not list(tmp_path.rglob("escape.txt"))


# ---------------------------------------------------------------------------
# /health
# ---------------------------------------------------------------------------


def test_health_when_aim_is_ready(aim, client):
    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["workers"] == [{"id": "aim", "device": "aim", "completed": 0, "state": "ready"}]
    assert body["queue_length"] == 0
    assert body["molecule_s"] is None
    assert body["requests"] == []


def test_health_while_aim_is_loading(aim, client):
    aim.health_status = 503
    resp = client.get("/health")
    assert resp.status_code == 503
    body = resp.json()
    assert body["status"] == "loading"
    assert body["workers"][0]["state"] == "loading"
    assert "503" in body["workers"][0]["error"]
    assert body["requests"] == []


def test_health_when_aim_is_unreachable_after_it_was_ready(aim, client):
    assert client.get("/health").status_code == 200
    aim.health_error = True
    resp = client.get("/health")
    assert resp.status_code == 503
    assert resp.json()["status"] == "unavailable"
    assert resp.json()["workers"][0]["state"] == "failed"


def test_health_reports_queue_and_running_requests(aim, client):
    assert client.get("/health").status_code == 200
    aim.health_error = True
    running = adapter._TrackedRequest(id="r1", molecules=4, started=0.0, started_at=0.0, stage="running", done=1)
    running.molecule_started = adapter.time.monotonic()
    waiting = adapter._TrackedRequest(id="r2", molecules=3, started=0.0, started_at=0.0)
    adapter._requests.update({"r1": running, "r2": waiting})
    adapter._durations.extend([2.0, 3.0, 10.0])

    resp = client.get("/health")
    body = resp.json()
    assert resp.status_code == 200  # a running prediction proves the AIM is up
    assert body["workers"][0]["state"] == "busy"
    assert body["queue_length"] == 2 + 3
    assert body["molecule_s"] == 3.0  # median, not the mean of 5.0
    by_id = {r["id"]: r for r in body["requests"]}
    assert (by_id["r1"]["state"], by_id["r1"]["running"], by_id["r1"]["queued"], by_id["r1"]["done"]) == (
        "running",
        1,
        2,
        1,
    )
    assert len(by_id["r1"]["running_s"]) == 1
    assert (by_id["r2"]["state"], by_id["r2"]["running"], by_id["r2"]["queued"]) == ("queued", 0, 3)


def test_health_counts_finished_molecules(aim, client):
    _score(client, [TOLUENE, ETHANOL])
    body = client.get("/health").json()
    assert body["workers"][0]["completed"] == 2
    assert body["molecule_s"] is not None
    assert body["requests"] == []


# ---------------------------------------------------------------------------
# Path guard
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("msa_path", ["/etc/passwd", "../../etc/passwd", "/cache/target.a3m"])
def test_msa_path_outside_shared_is_rejected(aim, client, msa_path):
    resp = _score(client, [TOLUENE], msa_path=msa_path)
    assert resp.status_code == 400
    assert "escapes the allowed directories" in resp.json()["detail"]
    assert aim.calls == []


def test_msa_symlink_leaving_shared_is_rejected(aim, client, tmp_path):
    (tmp_path / "secret.a3m").write_text(A3M)
    (adapter.SHARED_DIR / "link.a3m").symlink_to(tmp_path / "secret.a3m")
    resp = _score(client, [TOLUENE], msa_path="link.a3m")
    assert resp.status_code == 400
    assert aim.calls == []


def test_missing_msa_source_is_rejected(aim, client):
    resp = _score(client, [TOLUENE], msa_path=None)
    assert resp.status_code == 400


def test_non_standard_residues_are_rejected(aim, client):
    resp = _score(client, [TOLUENE], protein_sequence="ACDXZ")
    assert resp.status_code == 422


def test_livez_never_asks_the_aim(aim, client):
    aim.health_error = True
    resp = client.get("/livez")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}
    assert aim.health_calls == 0


def test_unknown_output_format_is_rejected(aim, client):
    resp = _score(client, [TOLUENE], output_format="xyz")
    assert resp.status_code == 422
    assert aim.calls == []


def test_msa_server_glue_passes_the_expected_arguments(aim, monkeypatch):
    seen: dict[str, Any] = {}

    def fake_run(seqs: list[str], prefix: str, **kwargs: Any) -> list[str]:
        seen.update(seqs=seqs, prefix=prefix, kwargs=kwargs, work_dir_existed=Path(prefix).parent.is_dir())
        return [A3M]

    monkeypatch.setattr(adapter, "run_mmseqs2", fake_run)
    assert adapter._call_msa_server(f" {PROTEIN.lower()} ", "http://msa.example") == A3M
    assert seen["seqs"] == [PROTEIN]
    assert seen["kwargs"] == {"use_env": True, "use_pairing": False, "host_url": "http://msa.example"}
    assert seen["work_dir_existed"]
    assert not list((aim.shared / "msa_cache").glob("*_work"))


@pytest.mark.parametrize("answer", [[], ["  \n"]])
def test_empty_msa_server_answer_is_an_error(aim, monkeypatch, answer):
    monkeypatch.setattr(adapter, "run_mmseqs2", lambda *a, **k: answer)
    with pytest.raises(RuntimeError, match="empty alignment"):
        adapter._call_msa_server(PROTEIN, "http://msa.example")


def test_failed_msa_download_is_an_error_not_an_archive(tmp_path, monkeypatch):
    mmseqs2 = sys.modules["mmseqs2"]
    gets: list[dict[str, Any]] = []

    class Submit:
        status_code = 200

        def json(self) -> dict[str, str]:
            return {"status": "COMPLETE", "id": "job"}

    class Broken:
        status_code = 502
        content = b"<html>bad gateway</html>"

        def raise_for_status(self) -> None:
            raise mmseqs2.requests.HTTPError("502")

    def fake_get(*args: Any, **kwargs: Any) -> Broken:
        gets.append(kwargs)
        return Broken()

    monkeypatch.setattr(mmseqs2.requests, "post", lambda *a, **k: Submit())
    monkeypatch.setattr(mmseqs2.requests, "get", fake_get)
    monkeypatch.setattr(mmseqs2.time, "sleep", lambda s: None)
    with pytest.raises(Exception, match="Too many failed attempts"):
        mmseqs2.run_mmseqs2([PROTEIN], str(tmp_path / "msa"), use_env=False)
    assert gets[0]["timeout"][1] > 6.02


def test_health_reports_preparing_during_the_msa_stage(aim, monkeypatch):
    release = threading.Event()
    entered = threading.Event()

    def slow_resolve(params: Any) -> tuple[str, None]:
        entered.set()
        release.wait(5)
        return str(aim.shared / "target.a3m"), None

    monkeypatch.setattr(adapter, "_resolve_msa", slow_resolve)

    async def scenario() -> dict[str, Any]:
        task = asyncio.create_task(adapter.score(_score_request([TOLUENE, ETHANOL]), _Connected()))
        await asyncio.wait_for(asyncio.to_thread(entered.wait, 5), timeout=5)
        snap = json.loads((await adapter.health()).body)
        release.set()
        await asyncio.wait_for(task, timeout=5)
        return snap

    snap = asyncio.run(scenario())
    (req,) = snap["requests"]
    assert (req["state"], req["running"], req["queued"], req["done"]) == ("preparing", 0, 0, 0)
    assert snap["queue_length"] == 0
    assert snap["workers"][0]["state"] == "ready"


def test_running_request_does_not_prove_an_aim_that_was_never_ready(aim, client):
    aim.health_error = True
    running = adapter._TrackedRequest(id="r1", molecules=2, started=0.0, started_at=0.0, stage="running")
    adapter._requests["r1"] = running
    resp = client.get("/health")
    assert resp.status_code == 503
    assert resp.json()["status"] == "loading"
    assert resp.json()["workers"][0]["state"] == "loading"


def test_non_json_success_body_becomes_skip_reason(aim, client):
    aim.script["mol_0"] = [lambda: httpx.Response(200, text="<html>proxy page</html>")]
    body = _score(client, [TOLUENE, ETHANOL]).json()
    assert body["scores"] == [None, 0.5]
    assert "unusable result" in body["metadata"]["skip_reason"][0]


def test_confidence_falls_back_to_the_only_entry_when_record_id_differs(aim, client):
    def reply() -> httpx.Response:
        result = _ok_result({"name": "mol_0", "output_format": "pdb"})
        result["confidence"] = {"renamed_model_0": {"confidence_score": 0.42, "ligand_iptm": 0.31}}
        return httpx.Response(200, json=result)

    aim.script["mol_0"] = [reply]
    body = _score(client, [TOLUENE]).json()
    assert body["metadata"]["confidence_score"] == [0.42]
    assert body["metadata"]["ligand_iptm"] == [0.31]


def test_retry_after_longer_than_the_time_left_does_not_sleep(aim, monkeypatch):
    monkeypatch.setattr(adapter, "AIM_RETRY_BUDGET_SECONDS", 10.0)
    aim.script["mol_0"] = [_error(429, "queue full", {"Retry-After": "30"})]

    async def run() -> None:
        async with adapter._make_client(1.0) as client:
            await adapter._post_inference(client, {"data": {"name": "mol_0"}})

    with pytest.raises(adapter.AimError, match="stayed busy"):
        asyncio.run(run())
    assert aim.sleeps == []


def test_retry_within_the_budget_still_sleeps(aim, monkeypatch):
    monkeypatch.setattr(adapter, "AIM_RETRY_BUDGET_SECONDS", 10.0)
    aim.script["mol_0"] = [_error(429, "queue full", {"Retry-After": "4"})]
    assert _score(TestClient(adapter.app), [TOLUENE]).json()["scores"] == [0.5]
    assert aim.sleeps == [4]


@pytest.mark.parametrize("use_server", [False, True])
def test_normalised_sequence_is_sent_to_the_aim(aim, client, monkeypatch, use_server):
    raw = f" {PROTEIN.lower()}\n"
    if use_server:

        def fail(sequence: str, url: str) -> str:
            raise RuntimeError("server down")

        monkeypatch.setattr(adapter, "_call_msa_server", fail)
        resp = _score(
            client, [TOLUENE], protein_sequence=raw, msa_path=None, use_msa_server=True, msa_free_fallback=True
        )
    else:
        resp = _score(client, [TOLUENE], protein_sequence=raw)
    assert resp.status_code == 200
    assert aim.calls[0]["sequences"][0]["protein"]["sequence"] == PROTEIN
    assert ("msa_note" in resp.json()["metadata"]) is use_server


def test_unknown_affinity_mode_is_rejected_with_the_valid_values(aim, client):
    resp = _score(client, [TOLUENE], affinity_mode="pKi")
    assert resp.status_code == 422
    (error,) = resp.json()["detail"]
    assert error["loc"] == ["body", "params", "affinity_mode"]
    assert "pred_value" in error["msg"] and "probability_binary" in error["msg"]
    assert aim.calls == []


def test_probability_binary_mode_scores_with_the_binding_probability(aim, client):
    body = _score(client, [TOLUENE], affinity_mode="probability_binary").json()
    assert body["scores"] == [0.75]
    assert body["metadata"]["skip_reason"] == [""]


@pytest.mark.parametrize("affinity", [None, {"affinity_probability_binary": 0.6}])
def test_reply_without_the_requested_affinity_key_gives_a_reason(aim, client, affinity):
    def reply() -> httpx.Response:
        result = _ok_result({"name": "mol_0", "output_format": "pdb"})
        if affinity is None:
            del result["affinity"]
        else:
            result["affinity"] = affinity
        return httpx.Response(200, json=result)

    aim.script["mol_0"] = [reply]
    body = _score(client, [TOLUENE, ETHANOL]).json()
    assert body["scores"] == [None, 0.5]
    reason = body["metadata"]["skip_reason"][0]
    assert "'affinity_pred_value'" in reason
    assert ("affinity_probability_binary" in reason) is (affinity is not None)
    assert body["metadata"]["skip_reason"][1] == ""


def test_probability_binary_mode_needs_the_binding_probability(aim, client):
    def reply() -> httpx.Response:
        result = _ok_result({"name": "mol_0", "output_format": "pdb"})
        result["affinity"] = {"affinity_pred_value": 0.5}
        return httpx.Response(200, json=result)

    aim.script["mol_0"] = [reply]
    body = _score(client, [TOLUENE], affinity_mode="probability_binary").json()
    assert body["scores"] == [None]
    assert "'affinity_probability_binary'" in body["metadata"]["skip_reason"][0]
    assert body["artifacts"]["structures"][0] is not None


def test_null_affinity_value_gives_a_reason(aim, client):
    def reply() -> httpx.Response:
        result = _ok_result({"name": "mol_0", "output_format": "pdb"})
        result["affinity"] = {"affinity_pred_value": None, "affinity_probability_binary": 0.6}
        return httpx.Response(200, json=result)

    aim.script["mol_0"] = [reply]
    body = _score(client, [TOLUENE]).json()
    assert body["scores"] == [None]
    reason = body["metadata"]["skip_reason"][0]
    assert "'affinity_pred_value'" in reason and "null" in reason
    assert "affinity_probability_binary" in reason
