# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

from unittest.mock import AsyncMock, patch

import pytest


@pytest.mark.asyncio
async def test_pipeline_runs_14_stages_and_skips_graph_when_disabled(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "graph_enabled", False)

    from app.pipeline.orchestrator import PipelineOrchestrator

    orch = PipelineOrchestrator()
    assert orch.neo4j is None

    with (
        patch("app.pipeline.orchestrator.check_intake_sufficiency", new=AsyncMock(return_value=None)),
        patch("app.pipeline.orchestrator.preprocess", new=AsyncMock(return_value=_fake_preprocessed())),
        patch("app.pipeline.orchestrator.extract_entities", new=AsyncMock(return_value=[])),
        patch("app.pipeline.orchestrator.aggregate_entities", return_value=[]),
        patch("app.pipeline.orchestrator.normalize_entities", new=AsyncMock(return_value=[])),
        patch("app.pipeline.orchestrator.categorize_entities", new=AsyncMock(return_value=_fake_categorized())),
        patch("app.pipeline.orchestrator.build_graph_context", new=AsyncMock(return_value=[])) as m_graph_context,
        patch("app.pipeline.orchestrator.generate_candidates", new=AsyncMock(return_value=[])),
        patch("app.pipeline.orchestrator.reason_over_candidates", new=AsyncMock(return_value=[])),
        patch("app.pipeline.orchestrator.rank_diagnoses", return_value=[]),
        patch("app.pipeline.orchestrator.check_consistency", new=AsyncMock(return_value=[])),
        patch("app.pipeline.orchestrator.filter_low_confidence", return_value=[]),
        patch("app.pipeline.orchestrator.attach_diagnosis_codes", new=AsyncMock(return_value=[])),
        patch("app.pipeline.orchestrator.attach_supporting_subgraphs", new=AsyncMock(return_value=[])) as m_subgraph,
        patch("app.pipeline.orchestrator.apply_graph_grounding", return_value=[]) as m_grounding,
    ):
        response = await orch.run("some clinical note")

    m_graph_context.assert_awaited_once()
    assert m_graph_context.call_args.args[2] is None  # client is None when graph_enabled=False
    m_subgraph.assert_awaited_once()
    m_grounding.assert_called_once()
    assert response.intake_gate is None

    # step6_graph_context/step13_diagnosis_subgraph are still invoked (asserted above via
    # m_graph_context/m_subgraph) but run as real no-ops with client=None -- excluded from
    # stage_timings so this section only ever reports steps that actually did something,
    # matching what /pipeline (main.py's pipeline_info) also excludes when graph_enabled=False.
    stage_names = [t.stage for t in response.pipeline_meta.stage_timings]
    assert stage_names == [
        "step0_intake_gate",
        "step1_preprocess",
        "step2_ner",
        "step3_aggregate",
        "step4_embeddings",
        "step5_categorize",
        "step7_candidates",
        "step8_reasoning",
        "step9_ranking",
        "step10_consistency",
        "step11_diagnosis_filter",
        "step12_diagnosis_coding",
        "step14_diagnosis_grounding",
    ]


@pytest.mark.asyncio
async def test_pipeline_skips_medcat_when_disabled(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "graph_enabled", False)
    monkeypatch.setattr(settings, "medcat_enabled", False)

    from app.pipeline.orchestrator import PipelineOrchestrator

    orch = PipelineOrchestrator()
    assert orch.medcat is None

    with (
        patch("app.pipeline.orchestrator.check_intake_sufficiency", new=AsyncMock(return_value=None)),
        patch("app.pipeline.orchestrator.preprocess", new=AsyncMock(return_value=_fake_preprocessed())),
        patch("app.pipeline.orchestrator.extract_entities", new=AsyncMock(return_value=[])) as m_ner,
        patch("app.pipeline.orchestrator.aggregate_entities", return_value=[]),
        patch("app.pipeline.orchestrator.normalize_entities", new=AsyncMock(return_value=[])),
        patch("app.pipeline.orchestrator.categorize_entities", new=AsyncMock(return_value=_fake_categorized())),
        patch("app.pipeline.orchestrator.generate_candidates", new=AsyncMock(return_value=[])),
        patch("app.pipeline.orchestrator.reason_over_candidates", new=AsyncMock(return_value=[])),
        patch("app.pipeline.orchestrator.check_consistency", new=AsyncMock(return_value=[])),
    ):
        response = await orch.run("some clinical note")

    assert m_ner.call_args.kwargs["medcat_client"] is None
    stage_names = [t.stage for t in response.pipeline_meta.stage_timings]
    assert "step12_diagnosis_coding" not in stage_names
    assert stage_names[-1] == "step14_diagnosis_grounding"


@pytest.mark.asyncio
async def test_pipeline_short_circuits_when_intake_gate_rejects(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "graph_enabled", False)

    from app.pipeline.orchestrator import PipelineOrchestrator
    from app.schemas import IntakeGateResult, IntakeGateVerdict

    orch = PipelineOrchestrator()
    rejection = IntakeGateResult(verdict=IntakeGateVerdict.OFF_TOPIC, reason="Not a clinical case.")

    with (
        patch("app.pipeline.orchestrator.check_intake_sufficiency", new=AsyncMock(return_value=rejection)),
        patch("app.pipeline.orchestrator.preprocess", new=AsyncMock(return_value=_fake_preprocessed())) as m_preprocess,
    ):
        response = await orch.run("banana bread recipe")

    m_preprocess.assert_not_awaited()
    assert response.intake_gate == rejection
    assert response.entities_raw == []
    assert response.entities_normalized == []
    assert response.diagnoses == []
    assert response.categorized_entities.symptoms == []

    stage_names = [t.stage for t in response.pipeline_meta.stage_timings]
    assert stage_names == ["step0_intake_gate"]


@pytest.mark.asyncio
async def test_pipeline_runs_normally_when_langfuse_root_span_fails_to_start(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "graph_enabled", False)

    from app.pipeline.orchestrator import PipelineOrchestrator

    orch = PipelineOrchestrator()

    with (
        patch("app.pipeline.orchestrator.get_client", side_effect=RuntimeError("langfuse unreachable")),
        patch("app.pipeline.orchestrator.check_intake_sufficiency", new=AsyncMock(return_value=None)),
        patch("app.pipeline.orchestrator.preprocess", new=AsyncMock(return_value=_fake_preprocessed())),
        patch("app.pipeline.orchestrator.extract_entities", new=AsyncMock(return_value=[])),
        patch("app.pipeline.orchestrator.aggregate_entities", return_value=[]),
        patch("app.pipeline.orchestrator.normalize_entities", new=AsyncMock(return_value=[])),
        patch("app.pipeline.orchestrator.categorize_entities", new=AsyncMock(return_value=_fake_categorized())),
        patch("app.pipeline.orchestrator.build_graph_context", new=AsyncMock(return_value=[])),
        patch("app.pipeline.orchestrator.generate_candidates", new=AsyncMock(return_value=[])),
        patch("app.pipeline.orchestrator.reason_over_candidates", new=AsyncMock(return_value=[])),
        patch("app.pipeline.orchestrator.rank_diagnoses", return_value=[]),
        patch("app.pipeline.orchestrator.check_consistency", new=AsyncMock(return_value=[])),
        patch("app.pipeline.orchestrator.filter_low_confidence", return_value=[]),
        patch("app.pipeline.orchestrator.attach_diagnosis_codes", new=AsyncMock(return_value=[])),
        patch("app.pipeline.orchestrator.attach_supporting_subgraphs", new=AsyncMock(return_value=[])),
        patch("app.pipeline.orchestrator.apply_graph_grounding", return_value=[]),
    ):
        response = await orch.run("some clinical note")

    # The pipeline ran to completion and returned a normal response despite Langfuse
    # being completely unreachable -- tracing failure must never break a real request.
    assert response.intake_gate is None
    stage_names = [t.stage for t in response.pipeline_meta.stage_timings]
    assert stage_names[0] == "step0_intake_gate"
    assert stage_names[-1] == "step14_diagnosis_grounding"


@pytest.fixture
def client():
    from app.main import app
    from fastapi.testclient import TestClient

    return TestClient(app)


def test_analyze_note_returns_a_document_bundle(client):
    with patch("app.main._orchestrator") as mock_orch:
        mock_orch.run = AsyncMock(return_value=_fake_analyze_response())

        response = client.post(
            "/Composition/$analyze-note",
            json={
                "resourceType": "Parameters",
                "parameter": [{"name": "note", "valueString": "S: patient reports fatigue"}],
            },
        )

    assert response.status_code == 200
    body = response.json()
    assert body["resourceType"] == "Bundle"
    assert body["type"] == "document"


def test_analyze_note_rejects_a_non_parameters_body(client):
    response = client.post("/Composition/$analyze-note", json={"resourceType": "Bundle"})

    assert response.status_code == 422
    assert response.json()["resourceType"] == "OperationOutcome"


def test_analyze_note_rejects_an_empty_note(client):
    response = client.post(
        "/Composition/$analyze-note",
        json={"resourceType": "Parameters", "parameter": [{"name": "note", "valueString": ""}]},
    )

    assert response.status_code == 422
    assert response.json()["resourceType"] == "OperationOutcome"


def test_a_non_object_body_still_answers_with_an_operation_outcome(client):
    # A JSON array never reaches analyze_note -- FastAPI's own RequestValidationError
    # fires first. Without the custom handler this returns FastAPI's {"detail": [...]}
    # shape, which would make OperationOutcome non-universal.
    response = client.post("/Composition/$analyze-note", json=["not", "an", "object"])

    assert response.status_code == 422
    body = response.json()
    assert body["resourceType"] == "OperationOutcome"
    assert "detail" not in body
    assert body["issue"][0]["severity"] == "error"


def test_analyze_note_responses_use_the_fhir_json_media_type(client):
    with patch("app.main._orchestrator") as mock_orch:
        mock_orch.run = AsyncMock(return_value=_fake_analyze_response())

        ok = client.post(
            "/Composition/$analyze-note",
            json={"resourceType": "Parameters", "parameter": [{"name": "note", "valueString": "S: fatigue"}]},
        )
    err = client.post("/Composition/$analyze-note", json={"resourceType": "Bundle"})

    assert ok.headers["content-type"].startswith("application/fhir+json")
    assert err.headers["content-type"].startswith("application/fhir+json")


def test_a_bundle_construction_failure_is_a_fhir_operation_outcome_500(client):
    with (
        patch("app.main._orchestrator") as mock_orch,
        patch("app.main.build_analysis_bundle", side_effect=ValueError("CodeableConcept.text must not be empty")),
    ):
        mock_orch.run = AsyncMock(return_value=_fake_analyze_response())

        response = client.post(
            "/Composition/$analyze-note",
            json={"resourceType": "Parameters", "parameter": [{"name": "note", "valueString": "S: fatigue"}]},
        )

    assert response.status_code == 500
    assert response.headers["content-type"].startswith("application/fhir+json")
    body = response.json()
    assert body["resourceType"] == "OperationOutcome"
    assert body["issue"][0]["severity"] == "error"
    assert body["issue"][0]["code"] == "exception"


def test_an_intake_gate_rejection_is_a_200_information_operation_outcome(client):
    from app.schemas import AnalyzeResponse, CategorizedEntities, IntakeGateResult, IntakeGateVerdict

    rejected = AnalyzeResponse(
        entities_raw=[],
        entities_normalized=[],
        categorized_entities=CategorizedEntities(),
        diagnoses=[],
        intake_gate=IntakeGateResult(verdict=IntakeGateVerdict.OFF_TOPIC, reason="Not a clinical case."),
    )

    with patch("app.main._orchestrator") as mock_orch:
        mock_orch.run = AsyncMock(return_value=rejected)

        response = client.post(
            "/Composition/$analyze-note",
            json={"resourceType": "Parameters", "parameter": [{"name": "note", "valueString": "banana bread recipe"}]},
        )

    # A rejected note is a valid, successfully-processed request -- not an error.
    assert response.status_code == 200
    body = response.json()
    assert body["resourceType"] == "OperationOutcome"
    assert body["issue"][0]["severity"] == "information"
    assert "Not a clinical case." in body["issue"][0]["details"]["text"]


def _fake_analyze_response():
    from app.schemas import AnalyzeResponse, CategorizedEntities, Diagnosis, NormalizedEntity

    return AnalyzeResponse(
        entities_raw=[],
        entities_normalized=[NormalizedEntity(canonical="Fatigue", label="SYMPTOM", variants=[], mention_count=1)],
        categorized_entities=CategorizedEntities(symptoms=["Fatigue"]),
        diagnoses=[],
    )


def _fake_preprocessed():
    from app.schemas import PreprocessedText, SectionMap

    return PreprocessedText(
        original="note",
        normalized="note",
        sentences=["note"],
        section_map=SectionMap(),
        negations=[],
        abbreviations_expanded={},
    )


def _fake_categorized():
    from app.schemas import CategorizedEntities

    return CategorizedEntities()
