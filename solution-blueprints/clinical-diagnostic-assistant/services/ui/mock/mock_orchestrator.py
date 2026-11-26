# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Mock orchestrator for UI development.

Why this exists
---------------
The real pipeline behind POST /Composition/$analyze-note drives four LLM steps
through MedGemma, which needs far more VRAM than a dev workstation typically has.
To build and test the UI we only need responses in the right *shape* — the FHIR
document Bundle services/orchestrator/app/fhir/bundle_builder.py produces. This
script serves /Composition/$analyze-note and /sys/health with hand-authored,
shape-accurate payloads so every UI state can be exercised deterministically and
instantly, with no GPU.

It is NOT part of the production build. It is a dev-only convenience that the
Vite proxy points at by default. The day you want to test against the real
orchestrator, repoint VITE_PROXY_TARGET (see vite.config.ts) — no UI changes.

Run
---
    pip install fastapi uvicorn
    python mock/mock_orchestrator.py
    # serves on http://localhost:8003 (same port the real orchestrator uses)

The responses below are SYNTHESIZED to match schemas.py. They are not recorded
from the real pipeline. If you drop a real example_request_response.json next to
this file, load it instead of CASES for byte-accurate fidelity.
"""

from __future__ import annotations

import asyncio

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

app = FastAPI(title="MOCK Orchestrator (dev only)")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# Artificial latency so the multi-stage loading animation is visible.
# Set to 0 for instant responses while iterating on static layout.
FAKE_LATENCY_S = 3.0


def _matric(text: str) -> str:
    """Pick which canned case to return, by sniffing the note text."""
    t = text.lower()
    if "bull" in t or "erythema migrans" in t or "ranger" in t:
        return "lyme"
    if "cough" in t or "dyspnea" in t or "sputum" in t:
        return "pneumonia"
    if "chest pain" in t or "troponin" in t or "st elevation" in t:
        return "mi"
    if "stress test" in t or "stress-test" in t:
        return "stress"
    return "lyme"


# ── Canned, schema-accurate responses ────────────────────────────────────────
# Each matches AnalyzeResponse: entities_raw, entities_normalized,
# categorized_entities, diagnoses, pipeline_meta.

LYME = {
    "entities_raw": [
        {
            "text": "bull's-eye shaped rash",
            "label": "FINDING",
            "start": 0,
            "end": 22,
            "source": "gliner-biomed",
            "negated": False,
        },
        {
            "text": "erythema migrans",
            "label": "DISEASE",
            "start": 30,
            "end": 46,
            "source": "gliner-biomed",
            "negated": False,
            "cui": "200936003",
        },
        {
            "text": "bilateral knee joint pain",
            "label": "SYMPTOM",
            "start": 60,
            "end": 85,
            "source": "gliner-biomed",
            "negated": False,
        },
        {
            "text": "low-grade fever",
            "label": "SYMPTOM",
            "start": 100,
            "end": 115,
            "source": "gliner-biomed",
            "negated": False,
        },
        {"text": "fatigue", "label": "SYMPTOM", "start": 130, "end": 137, "source": "gliner-biomed", "negated": False},
        {
            "text": "tick bite",
            "label": "FINDING",
            "start": 150,
            "end": 159,
            "source": "gliner-biomed",
            "negated": True,
            "cui": "262555001",
        },
        {
            "text": "knee effusion",
            "label": "FINDING",
            "start": 170,
            "end": 183,
            "source": "gliner-biomed",
            "negated": False,
            "cui": "239762001",
        },
        {
            "text": "knee x-ray",
            "label": "PROCEDURE",
            "start": 190,
            "end": 200,
            "source": "gliner-biomed",
            "negated": False,
        },
    ],
    "entities_normalized": [
        {
            "canonical": "Erythema migrans",
            "label": "DISEASE",
            "variants": ["bull's-eye shaped rash", "erythema migrans", "annular rash"],
            "mention_count": 3,
            "negated": False,
            "cui": "200936003",
        },
        {
            "canonical": "Bilateral knee pain",
            "label": "SYMPTOM",
            "variants": ["bilateral knee joint pain", "knee joint pain"],
            "mention_count": 2,
            "negated": False,
        },
        {
            "canonical": "Low-grade fever",
            "label": "SYMPTOM",
            "variants": ["low-grade fever"],
            "mention_count": 1,
            "negated": False,
        },
        {"canonical": "Fatigue", "label": "SYMPTOM", "variants": ["fatigue"], "mention_count": 1, "negated": False},
        {
            "canonical": "Tick bite",
            "label": "FINDING",
            "variants": ["tick bite"],
            "mention_count": 1,
            "negated": True,
            "cui": "262555001",
        },
        {
            "canonical": "Knee X-ray",
            "label": "PROCEDURE",
            "variants": ["knee x-ray"],
            "mention_count": 1,
            "negated": False,
        },
    ],
    "categorized_entities": {
        "symptoms": ["Bilateral knee pain", "Low-grade fever", "Fatigue", "Morning stiffness"],
        "diseases": ["Erythema migrans", "Lyme disease"],
        "findings": ["Bull's-eye rash", "Knee effusion", "Elevated ESR", "Elevated CRP"],
        "procedures": ["Lyme ELISA", "Knee X-ray"],
        "other": ["Connecticut hiking exposure"],
    },
    "diagnoses": [
        {
            "name": "Infectious Arthritis / Lyme Disease",
            "confidence": 0.80,
            "evidence": [
                "bull's-eye rash",
                "erythema migrans",
                "bilateral knee pain",
                "low-grade fever",
                "fatigue",
                "Connecticut hiking exposure",
                "mild knee effusion",
                "elevated ESR / CRP",
                "Lyme ELISA pending",
            ],
            "reasoning": "The classic erythema migrans rash, recent outdoor exposure in Connecticut, bilateral knee pain, low-grade fever, fatigue, and elevated inflammatory markers strongly suggest Lyme disease with joint involvement.",
            "consistency_note": None,
            "cui": "23502006",
            "supporting_subgraph": {
                "in_graph": True,
                "layer1_nodes": [
                    {"cui": "23502006", "name": "Infectious Arthritis / Lyme Disease"},
                    {"cui": "200936003", "name": "erythema migrans"},
                    {"cui": "56717001", "name": "Borrelia burgdorferi"},
                    {"cui": "234176006", "name": "Spirochetal infection"},
                    {"cui": "441862004", "name": "Infectious process"},
                    {"cui": "262555001", "name": "Tick bite"},
                    {"cui": "72696002", "name": "Knee joint structure"},
                    {"cui": "409774005", "name": "Inflammation"},
                    {"cui": "76169007", "name": "Facial nerve palsy"},
                    {"cui": "233917008", "name": "Atrioventricular block"},
                    {"cui": "90734009", "name": "Chronic"},
                    {"cui": "255604002", "name": "Mild"},
                ],
                "layer1_edges": [
                    {"source_cui": "23502006", "target_cui": "200936003", "relationship_type": "ASSOCIATED_WITH"},
                    {"source_cui": "23502006", "target_cui": "56717001", "relationship_type": "CAUSATIVE_AGENT"},
                    {"source_cui": "23502006", "target_cui": "234176006", "relationship_type": "IS_A"},
                    {"source_cui": "23502006", "target_cui": "441862004", "relationship_type": "PATHOLOGICAL_PROCESS"},
                    {"source_cui": "23502006", "target_cui": "262555001", "relationship_type": "DUE_TO"},
                    {"source_cui": "23502006", "target_cui": "72696002", "relationship_type": "FINDING_SITE"},
                    {"source_cui": "23502006", "target_cui": "409774005", "relationship_type": "ASSOCIATED_MORPHOLOGY"},
                    {"source_cui": "23502006", "target_cui": "76169007", "relationship_type": "ASSOCIATED_WITH"},
                    {"source_cui": "23502006", "target_cui": "233917008", "relationship_type": "ASSOCIATED_WITH"},
                    {"source_cui": "23502006", "target_cui": "90734009", "relationship_type": "CLINICAL_COURSE"},
                    {"source_cui": "23502006", "target_cui": "255604002", "relationship_type": "SEVERITY"},
                ],
                "layer2_nodes": [
                    {"cui": "271807003", "name": "Skin lesion"},
                    {"cui": "402234005", "name": "Annular lesion"},
                    {"cui": "247472004", "name": "Macule"},
                    {"cui": "419723006", "name": "Target lesion"},
                    {"cui": "39937001", "name": "Skin structure"},
                    {"cui": "68367000", "name": "Thigh structure"},
                    {"cui": "274664007", "name": "Expanding skin lesion"},
                    {"cui": "6736007", "name": "Tenderness"},
                    {"cui": "300973008", "name": "Central clearing"},
                ],
                "layer2_edges": [
                    {"source_cui": "200936003", "target_cui": "271807003", "relationship_type": "IS_A"},
                    {"source_cui": "200936003", "target_cui": "402234005", "relationship_type": "IS_A"},
                    {
                        "source_cui": "200936003",
                        "target_cui": "247472004",
                        "relationship_type": "ASSOCIATED_MORPHOLOGY",
                    },
                    {
                        "source_cui": "200936003",
                        "target_cui": "419723006",
                        "relationship_type": "ASSOCIATED_MORPHOLOGY",
                    },
                    {"source_cui": "200936003", "target_cui": "39937001", "relationship_type": "FINDING_SITE"},
                    {"source_cui": "200936003", "target_cui": "68367000", "relationship_type": "FINDING_SITE"},
                    {"source_cui": "200936003", "target_cui": "274664007", "relationship_type": "CLINICAL_COURSE"},
                    {"source_cui": "200936003", "target_cui": "6736007", "relationship_type": "ASSOCIATED_WITH"},
                    {
                        "source_cui": "200936003",
                        "target_cui": "300973008",
                        "relationship_type": "ASSOCIATED_MORPHOLOGY",
                    },
                    {"source_cui": "72696002", "target_cui": "6736007", "relationship_type": "ASSOCIATED_WITH"},
                ],
                "note_grounded": True,
            },
        },
        {
            "name": "Rheumatoid Arthritis (RA)",
            "confidence": 0.10,
            "evidence": [
                "bilateral knee joint pain",
                "morning stiffness",
                "fatigue",
                "elevated ESR",
                "elevated CRP",
                "mild bilateral knee effusion",
            ],
            "reasoning": "RA can explain bilateral joint pain and morning stiffness, but the acute rash pattern, recent outdoor exposure, fever, and elevated inflammatory markers make Lyme-related arthritis more likely.",
            "consistency_note": "The bull's-eye rash and recent Connecticut hiking exposure strongly point away from primary RA.",
            "cui": "69896004",
            "supporting_subgraph": {
                # Direct graph connectivity, zero note-entity overlap -- exercises the
                # "graph shows even without note corroboration" case (note_grounded is
                # only used internally by step14, never by the panel).
                "in_graph": True,
                "layer1_nodes": [
                    {"cui": "69896004", "name": "Rheumatoid Arthritis (RA)"},
                    {"cui": "3723001", "name": "Arthritis"},
                ],
                "layer1_edges": [
                    {"source_cui": "69896004", "target_cui": "3723001", "relationship_type": "IS_A"},
                ],
                "layer2_nodes": [],
                "layer2_edges": [],
                "note_grounded": False,
            },
        },
        {
            "name": "Systemic Lupus Erythematosus (SLE)",
            "confidence": 0.05,
            "evidence": [
                "bilateral joint pain",
                "low-grade fever",
                "skin rash",
                "fatigue",
                "elevated inflammatory markers",
            ],
            "reasoning": "SLE can present with rash, fatigue, fever, and joint symptoms, but the bull's-eye morphology, localized thigh rash, and outdoor exposure history are not characteristic of SLE.",
            "consistency_note": "No typical lupus features are documented, such as malar rash, photosensitivity, oral ulcers, renal findings, or cytopenias.",
            "cui": "55464009",
        },
    ],
    "pipeline_meta": {
        "stage_timings": [
            {"stage": "preprocess", "duration_ms": 120.5},
            {"stage": "ner", "duration_ms": 1840.2},
            {"stage": "aggregate", "duration_ms": 45.1},
            {"stage": "embed", "duration_ms": 2210.8},
            {"stage": "categorize", "duration_ms": 6820.0},
            {"stage": "graph_context", "duration_ms": 180.0},
            {"stage": "candidates", "duration_ms": 9450.3},
            {"stage": "reasoning", "duration_ms": 12030.7},
            {"stage": "ranking", "duration_ms": 30.2},
            {"stage": "consistency", "duration_ms": 6980.5},
            {"stage": "diagnosis_coding", "duration_ms": 210.4},
            {"stage": "diagnosis_subgraph", "duration_ms": 95.0},
            {"stage": "diagnosis_grounding", "duration_ms": 3.2},
        ],
        "total_duration_ms": 39528.3,
        "entity_count_raw": 105,
        "entity_count_normalized": 55,
    },
}

# Minimal second/third cases — same shape, lighter content.
PNEUMONIA = {
    "entities_raw": [
        {
            "text": "productive cough",
            "label": "SYMPTOM",
            "start": 0,
            "end": 16,
            "source": "gliner-biomed",
            "negated": False,
        },
        {"text": "dyspnea", "label": "SYMPTOM", "start": 20, "end": 27, "source": "gliner-biomed", "negated": False},
        {
            "text": "pleuritic chest pain",
            "label": "SYMPTOM",
            "start": 30,
            "end": 50,
            "source": "gliner-biomed",
            "negated": False,
        },
        {"text": "hemoptysis", "label": "SYMPTOM", "start": 60, "end": 70, "source": "gliner-biomed", "negated": True},
        {
            "text": "right lower lobe consolidation",
            "label": "FINDING",
            "start": 80,
            "end": 110,
            "source": "gliner-biomed",
            "negated": False,
        },
    ],
    "entities_normalized": [
        {
            "canonical": "Productive cough",
            "label": "SYMPTOM",
            "variants": ["productive cough", "cough with sputum"],
            "mention_count": 2,
            "negated": False,
        },
        {
            "canonical": "Dyspnea",
            "label": "SYMPTOM",
            "variants": ["dyspnea", "shortness of breath"],
            "mention_count": 2,
            "negated": False,
        },
        {
            "canonical": "RLL consolidation",
            "label": "FINDING",
            "variants": ["right lower lobe consolidation"],
            "mention_count": 1,
            "negated": False,
        },
        {
            "canonical": "Hemoptysis",
            "label": "SYMPTOM",
            "variants": ["hemoptysis"],
            "mention_count": 1,
            "negated": True,
        },
    ],
    "categorized_entities": {
        "symptoms": ["Productive cough", "Dyspnea", "Pleuritic chest pain", "Fever"],
        "diseases": ["Community-acquired pneumonia"],
        "findings": ["RLL consolidation", "Neutrophilia", "Elevated CRP", "Elevated procalcitonin"],
        "procedures": ["Chest X-ray", "Blood cultures"],
        "other": ["Type 2 diabetes", "Hypertension"],
    },
    "diagnoses": [
        {
            "name": "Community-Acquired Pneumonia",
            "confidence": 0.85,
            "evidence": ["productive cough", "RLL consolidation", "fever", "neutrophilia", "elevated procalcitonin"],
            "reasoning": "Focal consolidation on imaging with productive cough, fever, and markedly elevated inflammatory markers is classic for bacterial CAP.",
            "consistency_note": None,
            "cui": "385093006",
            "supporting_subgraph": {
                "in_graph": False,
                "layer1_nodes": [],
                "layer1_edges": [],
                "layer2_nodes": [],
                "layer2_edges": [],
                "note_grounded": False,
            },
        },
        {
            "name": "Pulmonary Embolism",
            "confidence": 0.08,
            "evidence": ["pleuritic chest pain", "dyspnea", "tachycardia"],
            "reasoning": "PE can cause pleuritic pain and dyspnea, but the consolidation, purulent sputum, and procalcitonin favor infection.",
            "consistency_note": "No hypoxia out of proportion and no risk factors documented.",
            "cui": "59282003",
        },
    ],
    "pipeline_meta": {
        "stage_timings": [
            {"stage": "preprocess", "duration_ms": 110.0},
            {"stage": "ner", "duration_ms": 1700.0},
            {"stage": "aggregate", "duration_ms": 40.0},
            {"stage": "embed", "duration_ms": 2100.0},
            {"stage": "categorize", "duration_ms": 6500.0},
            {"stage": "graph_context", "duration_ms": 160.0},
            {"stage": "candidates", "duration_ms": 9000.0},
            {"stage": "reasoning", "duration_ms": 11000.0},
            {"stage": "ranking", "duration_ms": 28.0},
            {"stage": "consistency", "duration_ms": 6500.0},
            {"stage": "diagnosis_coding", "duration_ms": 380.0},
            {"stage": "diagnosis_subgraph", "duration_ms": 85.0},
            {"stage": "diagnosis_grounding", "duration_ms": 2.8},
        ],
        "total_duration_ms": 36978.0,
        "entity_count_raw": 88,
        "entity_count_normalized": 47,
    },
}

MI = {
    "entities_raw": [
        {
            "text": "crushing substernal chest pain",
            "label": "SYMPTOM",
            "start": 0,
            "end": 30,
            "source": "gliner-biomed",
            "negated": False,
        },
        {
            "text": "diaphoresis",
            "label": "SYMPTOM",
            "start": 40,
            "end": 51,
            "source": "gliner-biomed",
            "negated": False,
        },
        {
            "text": "ST elevation",
            "label": "FINDING",
            "start": 60,
            "end": 72,
            "source": "gliner-biomed",
            "negated": False,
        },
        {
            "text": "shortness of breath",
            "label": "SYMPTOM",
            "start": 80,
            "end": 99,
            "source": "gliner-biomed",
            "negated": True,
        },
    ],
    "entities_normalized": [
        {
            "canonical": "Substernal chest pain",
            "label": "SYMPTOM",
            "variants": ["crushing substernal chest pain"],
            "mention_count": 1,
            "negated": False,
        },
        {
            "canonical": "Diaphoresis",
            "label": "SYMPTOM",
            "variants": ["diaphoresis"],
            "mention_count": 1,
            "negated": False,
        },
        {
            "canonical": "ST elevation",
            "label": "FINDING",
            "variants": ["ST elevation"],
            "mention_count": 1,
            "negated": False,
        },
    ],
    "categorized_entities": {
        "symptoms": ["Substernal chest pain", "Diaphoresis", "Nausea", "Radiation to left arm"],
        "diseases": ["STEMI"],
        "findings": ["ST elevation (II/III/aVF)", "Elevated troponin", "Elevated CK-MB"],
        "procedures": ["ECG", "Troponin assay"],
        "other": ["Hypertension", "Hyperlipidemia"],
    },
    "diagnoses": [
        {
            "name": "Inferior STEMI",
            "confidence": 0.92,
            "evidence": [
                "ST elevation (II/III/aVF)",
                "elevated troponin",
                "crushing chest pain",
                "radiation to jaw/arm",
                "diaphoresis",
            ],
            "reasoning": "ST elevation in the inferior leads with reciprocal changes plus markedly elevated troponin is diagnostic of acute inferior STEMI.",
            "consistency_note": None,
            "cui": "401303003",
        },
        {
            "name": "Aortic Dissection",
            "confidence": 0.04,
            "evidence": ["sudden-onset chest pain"],
            "reasoning": "Considered for sudden severe chest pain, but ST elevation with biomarker rise points to coronary occlusion.",
            "consistency_note": "No tearing/radiating-to-back pain or pulse deficit documented.",
            "cui": "65710008",
        },
    ],
    "pipeline_meta": {
        "stage_timings": [
            {"stage": "preprocess", "duration_ms": 95.0},
            {"stage": "ner", "duration_ms": 1500.0},
            {"stage": "aggregate", "duration_ms": 35.0},
            {"stage": "embed", "duration_ms": 1900.0},
            {"stage": "categorize", "duration_ms": 6000.0},
            {"stage": "graph_context", "duration_ms": 140.0},
            {"stage": "candidates", "duration_ms": 8500.0},
            {"stage": "reasoning", "duration_ms": 10000.0},
            {"stage": "ranking", "duration_ms": 25.0},
            {"stage": "consistency", "duration_ms": 6000.0},
            {"stage": "diagnosis_coding", "duration_ms": 340.0},
            {"stage": "diagnosis_subgraph", "duration_ms": 75.0},
            {"stage": "diagnosis_grounding", "duration_ms": 2.1},
        ],
        "total_duration_ms": 34055.0,
        "entity_count_raw": 64,
        "entity_count_normalized": 38,
    },
}


def _build_stress_test_case():
    """A dedicated, deliberately synthetic dev fixture for exercising the graph's
    layout at real-world worst-case scale (50-100 direct neighbors) -- not a
    medical narrative. Deterministic (no randomness) so results are reproducible
    across runs."""
    diagnosis_cui = "999999999"
    direct_count = 80
    relationship_types = [
        "IS_A",
        "ASSOCIATED_WITH",
        "DUE_TO",
        "CAUSATIVE_AGENT",
        "FINDING_SITE",
        "ASSOCIATED_MORPHOLOGY",
        "PATHOLOGICAL_PROCESS",
        "CLINICAL_COURSE",
        "SEVERITY",
    ]
    layer1_nodes = [
        {"cui": diagnosis_cui, "name": "Synthetic Stress-Test Diagnosis"},
    ]
    layer1_edges = []
    concept_metadata = {
        diagnosis_cui: {"preferred_name": "Synthetic Stress-Test Diagnosis", "synonyms": []},
    }
    for i in range(direct_count):
        cui = f"9000{i:05d}"
        name = f"Synthetic Direct Finding {i + 1}"
        layer1_nodes.append({"cui": cui, "name": name})
        layer1_edges.append(
            {
                "source_cui": diagnosis_cui,
                "target_cui": cui,
                "relationship_type": relationship_types[i % len(relationship_types)],
            }
        )
        concept_metadata[cui] = {"preferred_name": name, "synonyms": []}

    return {
        "entities_raw": [],
        "entities_normalized": [],
        "categorized_entities": {
            "symptoms": [],
            "diseases": ["Synthetic Stress-Test Diagnosis"],
            "findings": [],
            "procedures": [],
            "other": [],
        },
        "diagnoses": [
            {
                "name": "Synthetic Stress-Test Diagnosis",
                "confidence": 0.5,
                "evidence": [],
                "reasoning": "Synthetic fixture for graph layout stress-testing -- not a real case.",
                "consistency_note": None,
                "cui": diagnosis_cui,
                "supporting_subgraph": {
                    "in_graph": True,
                    "layer1_nodes": layer1_nodes,
                    "layer1_edges": layer1_edges,
                    "layer2_nodes": [],
                    "layer2_edges": [],
                    "note_grounded": False,
                },
            },
        ],
        "pipeline_meta": {
            "stage_timings": [],
            "total_duration_ms": 0.0,
            "entity_count_raw": 0,
            "entity_count_normalized": 0,
        },
    }, concept_metadata


STRESS_TEST, _STRESS_TEST_METADATA = _build_stress_test_case()

CASES = {"lyme": LYME, "pneumonia": PNEUMONIA, "mi": MI, "stress": STRESS_TEST}


# Must match app/fhir/terminology.py's KG_SUBGRAPH_EXTENSION_URL exactly -- the
# UI parses by this string, so a divergence here silently breaks the dev-mode graph.
_KG_SUBGRAPH_EXTENSION_URL = (
    "http://aimsb-clinical-diagnostic-assistant.example/fhir/StructureDefinition/supporting-knowledge-graph"
)
_KG_RELATIONSHIP_TYPE_SYSTEM = "http://aimsb-clinical-diagnostic-assistant.example/fhir/CodeSystem/kg-relationship-type"


def _entity_code(entity: dict) -> dict:
    """Mirrors app/fhir/entities.py's _code."""
    code = {"text": entity.get("canonical", "")}
    if entity.get("cui"):
        code["coding"] = [
            {
                "system": "http://snomed.info/sct",
                "code": entity["cui"],
                "display": entity.get("canonical", ""),
            }
        ]
    return code


_ENTITY_METADATA_EXTENSION_URL = (
    "http://aimsb-clinical-diagnostic-assistant.example/fhir/StructureDefinition/entity-nlp-metadata"
)
_RAW_MENTION_EXTENSION_URL = (
    "http://aimsb-clinical-diagnostic-assistant.example/fhir/StructureDefinition/raw-entity-mention"
)


def _entity_metadata_extension(entity: dict, bucket: str) -> dict:
    """Mirrors app/fhir/entities.py's _metadata_extension."""
    sub = [
        {"url": "label", "valueString": entity.get("label", "")},
        {"url": "mentionCount", "valueInteger": entity.get("mention_count", 0)},
        {"url": "bucket", "valueString": bucket},
    ]
    sub += [{"url": "variant", "valueString": v} for v in entity.get("variants", [])]
    return {"url": _ENTITY_METADATA_EXTENSION_URL, "extension": sub}


def _raw_entity_extensions(raw_entities: list) -> list | None:
    """Mirrors app/fhir/composition.py's _raw_entity_extensions."""
    if not raw_entities:
        return None
    extensions = []
    for e in raw_entities:
        sub = [
            {"url": "text", "valueString": e.get("text", "")},
            {"url": "label", "valueString": e.get("label", "")},
            {"url": "start", "valueInteger": e.get("start", 0)},
            {"url": "end", "valueInteger": e.get("end", 0)},
            {"url": "source", "valueString": e.get("source", "")},
            {"url": "negated", "valueBoolean": e.get("negated", False)},
        ]
        if e.get("cui"):
            sub.append(
                {
                    "url": "concept",
                    "valueCodeableConcept": {
                        "coding": [
                            {"system": "http://snomed.info/sct", "code": e["cui"], "display": e.get("text", "")}
                        ],
                    },
                }
            )
        extensions.append({"url": _RAW_MENTION_EXTENSION_URL, "extension": sub})
    return extensions


def _mock_kg_extension(subgraph: dict | None) -> list | None:
    """Mirrors app/fhir/diagnoses.py's _build_kg_extension: one parent
    extension holding an explicit inGraph flag plus independent node/edge lists
    -- see that function's docstring for why (in_graph=true-with-zero-edges must
    stay distinguishable from not-in-graph, and orphan nodes must stay
    representable even though this mock's own fixture data never produces one)."""
    if subgraph is None:
        return None

    layer1_nodes = subgraph.get("layer1_nodes", [])
    layer2_nodes = subgraph.get("layer2_nodes", [])
    name_by_cui = {n["cui"]: n["name"] for n in [*layer1_nodes, *layer2_nodes]}

    def concept(cui: str) -> dict:
        return {"coding": [{"system": "http://snomed.info/sct", "code": cui, "display": name_by_cui.get(cui, cui)}]}

    def node_extension(node: dict, layer: int) -> dict:
        return {
            "url": "node",
            "extension": [
                {"url": "concept", "valueCodeableConcept": concept(node["cui"])},
                {"url": "layer", "valueInteger": layer},
            ],
        }

    def edge_extension(edge: dict, hop: int) -> dict:
        return {
            "url": "edge",
            "extension": [
                {"url": "sourceCui", "valueString": edge["source_cui"]},
                {"url": "targetCui", "valueString": edge["target_cui"]},
                {
                    "url": "relationshipType",
                    "valueCoding": {
                        "system": _KG_RELATIONSHIP_TYPE_SYSTEM,
                        "code": edge["relationship_type"],
                    },
                },
                {"url": "hop", "valueInteger": hop},
            ],
        }

    # Mirrors step13_diagnosis_subgraph.py's contract: layer1_nodes[0] is always
    # the diagnosis's own node when in_graph=True -- never re-encoded here.
    non_self_layer1_nodes = layer1_nodes[1:] if layer1_nodes else []

    children = [{"url": "inGraph", "valueBoolean": subgraph.get("in_graph", False)}]
    children += [node_extension(n, 1) for n in non_self_layer1_nodes]
    children += [node_extension(n, 2) for n in layer2_nodes]
    children += [edge_extension(e, 1) for e in subgraph.get("layer1_edges", [])]
    children += [edge_extension(e, 2) for e in subgraph.get("layer2_edges", [])]

    return [{"url": _KG_SUBGRAPH_EXTENSION_URL, "extension": children}]


def _build_document_bundle(case: dict, patient_reference: str | None) -> dict:
    """Wraps one of this file's CASES dicts in the same FHIR document
    Bundle shape services/orchestrator/app/fhir/bundle_builder.py produces --
    field-for-field, not merely similar, so the UI's Bundle parser and the
    evaluator's exercise the exact same code path against either backend.
    Deliberately reuses this file's case data unchanged -- only the OUTER
    envelope is FHIR, matching this whole project's "translate at the
    boundary" principle."""
    import uuid
    from datetime import datetime, timezone

    patient_id = str(uuid.uuid4())
    patient_ref = patient_reference or f"urn:uuid:{patient_id}"
    device_id = str(uuid.uuid4())
    device_ref = f"urn:uuid:{device_id}"
    now = datetime.now(timezone.utc).isoformat()

    entries = []

    def add(resource_id: str, resource: dict) -> str:
        full_url = f"urn:uuid:{resource_id}"
        entries.append({"fullUrl": full_url, "resource": resource})
        return full_url

    categorized = case.get("categorized_entities", {})

    # Same dispatch as app/fhir/entities.py's build_entity_resources: the entity's
    # bucket in categorized_entities decides which FHIR resource it becomes.
    observation_refs = []
    disease_condition_refs = []
    procedure_refs = []
    for entity in case.get("entities_normalized", []):
        canonical = entity.get("canonical", "")
        bucket = next(
            (
                b
                for b in ("diseases", "procedures", "symptoms", "findings", "other")
                if canonical in categorized.get(b, [])
            ),
            "other",
        )
        code = _entity_code(entity)
        res_id = str(uuid.uuid4())
        if bucket == "diseases":
            ref = add(
                res_id,
                {
                    "resourceType": "Condition",
                    "id": res_id,
                    "code": code,
                    "subject": {"reference": patient_ref},
                    "category": [
                        {
                            "coding": [
                                {
                                    "system": "http://terminology.hl7.org/CodeSystem/condition-category",
                                    "code": "problem-list-item",
                                }
                            ]
                        }
                    ],
                    "verificationStatus": {
                        "coding": [
                            {
                                "system": "http://terminology.hl7.org/CodeSystem/condition-ver-status",
                                "code": "refuted" if entity.get("negated") else "unconfirmed",
                            }
                        ]
                    },
                    "extension": [_entity_metadata_extension(entity, bucket)],
                },
            )
            disease_condition_refs.append({"reference": ref})
        elif bucket == "procedures":
            ref = add(
                res_id,
                {
                    "resourceType": "Procedure",
                    "id": res_id,
                    "status": "not-done" if entity.get("negated") else "unknown",
                    "code": code,
                    "subject": {"reference": patient_ref},
                    "extension": [_entity_metadata_extension(entity, bucket)],
                },
            )
            procedure_refs.append({"reference": ref})
        else:
            observation = {
                "resourceType": "Observation",
                "id": res_id,
                "status": "final",
                "code": code,
                "subject": {"reference": patient_ref},
                "extension": [_entity_metadata_extension(entity, bucket)],
            }
            if entity.get("negated"):
                observation["interpretation"] = [
                    {
                        "coding": [
                            {
                                "system": "http://terminology.hl7.org/CodeSystem/v3-ObservationInterpretation",
                                "code": "NEG",
                            }
                        ]
                    }
                ]
            ref = add(res_id, observation)
            observation_refs.append({"reference": ref})

    diagnoses = case.get("diagnoses", [])
    top_diagnosis = diagnoses[0] if diagnoses else None
    condition_refs = []
    risk_refs = []
    for d in diagnoses:
        cond_id = str(uuid.uuid4())
        code = {"text": d["name"]}
        if d.get("cui"):
            code["coding"] = [{"system": "http://snomed.info/sct", "code": d["cui"], "display": d["name"]}]
        kg_extension = _mock_kg_extension(d.get("supporting_subgraph"))
        cond_ref = add(
            cond_id,
            {
                "resourceType": "Condition",
                "id": cond_id,
                "code": code,
                "subject": {"reference": patient_ref},
                "category": [
                    {
                        "coding": [
                            {
                                "system": "http://terminology.hl7.org/CodeSystem/condition-category",
                                "code": "encounter-diagnosis",
                            }
                        ]
                    }
                ],
                "verificationStatus": {
                    "coding": [
                        {"system": "http://terminology.hl7.org/CodeSystem/condition-ver-status", "code": "differential"}
                    ]
                },
                "clinicalStatus": {
                    "coding": [{"system": "http://terminology.hl7.org/CodeSystem/condition-clinical", "code": "active"}]
                },
                **({"evidence": [{"code": [{"text": e}]} for e in d["evidence"]]} if d.get("evidence") else {}),
                **({"extension": kg_extension} if kg_extension else {}),
            },
        )
        condition_refs.append({"reference": cond_ref})

        risk_id = str(uuid.uuid4())
        risk_ref = add(
            risk_id,
            {
                "resourceType": "RiskAssessment",
                "id": risk_id,
                "status": "final",
                "subject": {"reference": patient_ref},
                "condition": {"reference": cond_ref},
                "prediction": [
                    {
                        "probabilityDecimal": d["confidence"],
                        **({"rationale": d["reasoning"]} if d.get("reasoning") else {}),
                    }
                ],
                **({"note": [{"text": d["consistency_note"]}]} if d.get("consistency_note") else {}),
            },
        )
        risk_refs.append({"reference": risk_ref})

    device_entry_id = device_id
    add(
        device_entry_id,
        {
            "resourceType": "Device",
            "id": device_entry_id,
            "deviceName": [{"name": "Clinical Diagnostic Assistant Orchestrator (mock)", "type": "manufacturer-name"}],
        },
    )

    report_id = str(uuid.uuid4())
    report = {
        "resourceType": "DiagnosticReport",
        "id": report_id,
        "status": "final",
        "code": {"text": "Differential diagnosis analysis"},
        "subject": {"reference": patient_ref},
        "performer": [{"reference": device_ref}],
        **({"result": observation_refs} if observation_refs else {}),
    }
    if top_diagnosis:
        report["conclusion"] = f"Most likely: {top_diagnosis['name']}"
        report["conclusionCode"] = [{"text": top_diagnosis["name"]}]
    report_ref = add(report_id, report)

    comp_id = str(uuid.uuid4())
    # Mirrors build_composition: "Findings" indexes EVERY entity resource and
    # "Diagnoses" indexes the differential Conditions, their RiskAssessments and the
    # DiagnosticReport, so nothing in the Bundle is unreachable from the Composition.
    sections = []
    finding_refs = observation_refs + disease_condition_refs + procedure_refs
    diagnosis_refs = condition_refs + risk_refs + [{"reference": report_ref}]
    if finding_refs:
        sections.append({"title": "Findings", "entry": finding_refs})
    if diagnosis_refs:
        sections.append({"title": "Diagnoses", "entry": diagnosis_refs})
    comp_ref = f"urn:uuid:{comp_id}"
    raw_ext = _raw_entity_extensions(case.get("entities_raw", []))
    # Build the Composition's entry dict directly rather than routing it through
    # add() (which always appends) and then moving it -- it must land at
    # entry[0] per the FHIR document-Bundle rule, so we insert this local
    # variable straight into position 0 instead of appending-then-searching.
    composition_entry = {
        "fullUrl": comp_ref,
        "resource": {
            "resourceType": "Composition",
            "id": comp_id,
            "status": "final",
            "type": {
                "text": "Clinical Note",
                "coding": [{"system": "http://loinc.org", "code": "11506-3", "display": "Progress note"}],
            },
            "subject": {"reference": patient_ref},
            "date": now,
            "author": [{"reference": device_ref}],
            "title": "Clinical Note Analysis",
            "section": sections,
            **({"extension": raw_ext} if raw_ext else {}),
        },
    }
    entries.insert(0, composition_entry)

    if not patient_reference:
        entries.append({"fullUrl": patient_ref, "resource": {"resourceType": "Patient", "id": patient_id}})

    prov_id = str(uuid.uuid4())
    entries.append(
        {
            "fullUrl": f"urn:uuid:{prov_id}",
            "resource": {
                "resourceType": "Provenance",
                "id": prov_id,
                "target": [{"reference": comp_ref}, {"reference": report_ref}],
                "recorded": now,
                "agent": [
                    {
                        "type": {
                            "coding": [
                                {
                                    "system": "http://terminology.hl7.org/CodeSystem/provenance-participant-type",
                                    "code": "author",
                                }
                            ]
                        },
                        "who": {"reference": device_ref},
                    }
                ],
            },
        }
    )

    return {
        "resourceType": "Bundle",
        "type": "document",
        # bdl-9: a document Bundle must carry an identifier with a system and a value.
        "identifier": {
            "system": "http://aimsb-clinical-diagnostic-assistant.example/fhir/bundle-id",
            "value": str(uuid.uuid4()),
        },
        "timestamp": now,
        "entry": entries,
    }


def _snomed_cui_url(cui):
    # Mirrors app.schemas._snomed_cui_url in the real orchestrator -- kept as a
    # single small helper here too, rather than hand-editing every cui-bearing
    # dict literal in CASES/CONCEPT_METADATA above.
    return f"http://purl.bioontology.org/ontology/SNOMEDCT/{cui}" if cui else None


def _inject_cui_urls(obj: dict) -> dict:
    obj["cui_url"] = _snomed_cui_url(obj.get("cui"))
    return obj


@app.post("/Composition/$analyze-note")
async def analyze_note(parameters: dict):
    await asyncio.sleep(FAKE_LATENCY_S)
    note = next((p.get("valueString") for p in parameters.get("parameter", []) if p.get("name") == "note"), None)
    patient_reference = next(
        (
            p.get("valueReference", {}).get("reference")
            for p in parameters.get("parameter", [])
            if p.get("name") == "patient"
        ),
        None,
    )
    if not note:
        return JSONResponse(
            status_code=422,
            content={
                "resourceType": "OperationOutcome",
                "issue": [{"severity": "error", "code": "invalid", "details": {"text": "note is required"}}],
            },
        )
    case = CASES[_matric(note)]
    return _build_document_bundle(case, patient_reference)


# Hand-authored metadata for the cuis appearing in the supporting_subgraph payloads
# above -- exercises the graph overlay's click-a-node-for-metadata feature without
# needing a real Neo4j instance.
CONCEPT_METADATA = {
    "23502006": {"preferred_name": "Infectious Arthritis / Lyme Disease", "synonyms": ["Lyme arthritis"]},
    "200936003": {"preferred_name": "erythema migrans", "synonyms": ["Bull's-eye rash"]},
    "56717001": {"preferred_name": "Borrelia burgdorferi", "synonyms": []},
    "271807003": {"preferred_name": "Skin lesion", "synonyms": ["Skin disorder"]},
    "69896004": {"preferred_name": "Rheumatoid Arthritis (RA)", "synonyms": ["RA"]},
    "3723001": {"preferred_name": "Arthritis", "synonyms": ["Joint inflammation"]},
    "234176006": {"preferred_name": "Spirochetal infection", "synonyms": ["Spirochetosis"]},
    "441862004": {"preferred_name": "Infectious process", "synonyms": []},
    "262555001": {"preferred_name": "Tick bite", "synonyms": ["Insect bite - tick"]},
    "72696002": {"preferred_name": "Knee joint structure", "synonyms": ["Knee joint"]},
    "409774005": {"preferred_name": "Inflammation", "synonyms": []},
    "76169007": {"preferred_name": "Facial nerve palsy", "synonyms": ["Facial palsy", "Bell's palsy"]},
    "233917008": {"preferred_name": "Atrioventricular block", "synonyms": ["AV block", "Heart block"]},
    "90734009": {"preferred_name": "Chronic", "synonyms": ["Chronic disease course"]},
    "255604002": {"preferred_name": "Mild", "synonyms": ["Mild severity"]},
    "402234005": {"preferred_name": "Annular lesion", "synonyms": ["Ring-shaped lesion"]},
    "247472004": {"preferred_name": "Macule", "synonyms": []},
    "419723006": {"preferred_name": "Target lesion", "synonyms": ["Bull's-eye lesion"]},
    "39937001": {"preferred_name": "Skin structure", "synonyms": ["Skin"]},
    "68367000": {"preferred_name": "Thigh structure", "synonyms": ["Thigh"]},
    "274664007": {"preferred_name": "Expanding skin lesion", "synonyms": ["Centrifugally expanding rash"]},
    "6736007": {"preferred_name": "Tenderness", "synonyms": ["Tender to palpation"]},
    "300973008": {"preferred_name": "Central clearing", "synonyms": ["Central pallor"]},
}

CONCEPT_METADATA.update(_STRESS_TEST_METADATA)


@app.get("/concepts/{cui}")
async def get_concept(cui: str):
    concept = CONCEPT_METADATA.get(cui)
    if concept is None:
        return JSONResponse(
            status_code=404,
            content={"error": f"Concept {cui} not found in the curated graph.", "stage": "concepts"},
        )
    return _inject_cui_urls({"cui": cui, **concept})


@app.get("/health")
async def health():
    return {"status": "ok", "orchestrator_ready": True}


@app.get("/sys/health")
async def sys_health():
    # All green by default. Flip any "status" to "down" / "degraded" to test
    # the header pills against failure states.
    return {
        "status": "ok",
        "services": {
            "orchestrator": {"status": "ok", "latency_ms": 0},
            "ner": {"status": "ok", "latency_ms": 12.3, "http_status": 200},
            "embedding": {"status": "ok", "latency_ms": 8.1, "http_status": 200},
            "llm": {"status": "ok", "latency_ms": 41.7, "http_status": 200},
            "neo4j": {"status": "ok", "latency_ms": 5.2},
        },
    }


@app.get("/pipeline")
async def pipeline_info():
    # Mirrors services/orchestrator/app/main.py's real /pipeline response --
    # exercises StageProgress's dynamic, backend-driven step list without a real
    # orchestrator running.
    return {
        "stages": [
            {"step": 1, "name": "preprocess", "type": "deterministic", "service": "local"},
            {"step": 2, "name": "ner", "type": "deterministic", "service": "ner-service"},
            {"step": 3, "name": "aggregate", "type": "deterministic", "service": "local"},
            {"step": 4, "name": "embed", "type": "deterministic", "service": "embedding-service"},
            {"step": 5, "name": "categorize", "type": "llm", "service": "medgemma"},
            {"step": 6, "name": "graph_context", "type": "deterministic", "service": "neo4j (optional)"},
            {"step": 7, "name": "candidates", "type": "llm", "service": "medgemma"},
            {"step": 8, "name": "reasoning", "type": "llm", "service": "medgemma"},
            {"step": 9, "name": "ranking", "type": "deterministic", "service": "local"},
            {"step": 10, "name": "consistency", "type": "llm", "service": "medgemma"},
            {"step": 11, "name": "diagnosis_filter", "type": "deterministic", "service": "local"},
            {"step": 12, "name": "diagnosis_coding", "type": "deterministic", "service": "medcat-service"},
            {"step": 13, "name": "diagnosis_subgraph", "type": "deterministic", "service": "neo4j (optional)"},
            {"step": 14, "name": "diagnosis_grounding", "type": "deterministic", "service": "local"},
        ]
    }


if __name__ == "__main__":
    import uvicorn

    print("MOCK orchestrator on http://localhost:8003 — dev only, not production.")
    uvicorn.run(app, host="0.0.0.0", port=8003)
