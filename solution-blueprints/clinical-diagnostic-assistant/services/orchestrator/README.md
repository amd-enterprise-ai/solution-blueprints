<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# Clinical Diagnostic Assistant Orchestrator

A production-ready orchestrator that turns raw clinical SOAP notes into a structured differential diagnosis.

```
POST /Composition/$analyze-note
       │
       ▼
┌────────────────────────────────────────────────────────────────────┐
│  Step 0   Intake Gate        (LLM)     sufficiency/guardrail check  │
│  Step 1   Preprocessing      (local)   SOAP detect, negation        │
│  Step 2   NER ×2             (HTTP)    parallel gliner + MedCAT     │
│  Step 3   Aggregation        (local)   span merge + dedup           │
│  Step 4   Embeddings         (HTTP)    cosine cluster               │
│  Step 5   Categorize         (LLM)     symptoms/diseases/findings   │
│  Step 6   Graph Context      (Neo4j*)  entity CUIs → LLM hints      │
│  Step 7   Candidates         (LLM)     differential list            │
│  Step 8   Reasoning          (LLM)     evidence-grounded CoT        │
│  Step 9   Ranking            (local)   sort                         │
│  Step 10  Consistency        (LLM)     cross-check + adjust         │
│  Step 11  Diagnosis Filter   (local)   confidence floor             │
│  Step 12  Diagnosis Coding   (HTTP)    attach UMLS/SNOMED cui       │
│  Step 13  Diagnosis Subgraph (Neo4j*)  supporting-evidence subgraph │
│  Step 14  Diagnosis Grounding (local)  boost-only confidence adjust │
└────────────────────────────────────────────────────────────────────┘
       │
       ▼
  AnalyzeResponse → wrapped into a FHIR Bundle by app/fhir/ before returning

* Steps 6 and 13 require GRAPH_ENABLED=true and a reachable Neo4j (see
  services/kg-populate/); both degrade to a no-op when disabled/unreachable —
  no request ever fails because of the knowledge graph. Step 14 only reads what
  step 13 already computed -- no additional Neo4j dependency of its own.
* MedCAT (step 2 concept linking, step 12) is skipped when MEDCAT_ENABLED=false
  (the Helm chart's default standard profile): entities and diagnoses carry no CUI, and
  the knowledge-graph steps have nothing to look up.
```

---

## API

`GET /concepts/{cui}` returns UMLS/SNOMED concept metadata
(`{"cui", "preferred_name", "synonyms", "cui_url"}`) for a concept ID.

For the full FHIR Bundle response shape (extensions, resource layout), see
[`docs/FHIR_API_REFERENCE.md`](../../docs/FHIR_API_REFERENCE.md) rather than re-deriving it from
`app/fhir/*.py` source.

---

## Project Structure

```
services/orchestrator/
├── Dockerfile
├── requirements.txt
├── README.md
└── app/
    ├── main.py            ← FastAPI entry point
    ├── config.py          ← all env-var settings
    ├── schemas.py         ← shared Pydantic models (pre-FHIR-wrap shapes)
    ├── fhir/              ← FHIR Bundle assembly — the ONLY place a Bundle is built
    │   ├── bundle_builder.py    ← top-level assembly: AnalyzeResponse -> Bundle
    │   ├── composition.py       ← Composition resource + raw-entity-mention extensions
    │   ├── entities.py          ← Observation/Condition/Procedure + entity metadata extensions
    │   ├── diagnoses.py         ← Condition/RiskAssessment + KG-subgraph extensions
    │   ├── patient_device.py    ← Patient/Device resolution
    │   ├── terminology.py       ← canonical extension URLs, coding systems
    │   └── errors.py            ← OperationOutcome (errors + intake-gate rejections)
    ├── clients/
    │   ├── base.py        ← async HTTP + retry
    │   ├── ner_client.py
    │   ├── embedding_client.py   ← with in-process cache
    │   ├── medcat_client.py
    │   ├── neo4j_client.py      ← 2-hop concept traversal (optional)
    │   └── llm_client.py        ← JSON-safe chat helper
    ├── prompts/
    │   ├── intake_gate.py
    │   ├── categorization.py
    │   ├── candidates.py
    │   ├── reasoning.py         ← constrained CoT
    │   ├── consistency.py
    │   └── graph_hints.py       ← shared hint-line formatting
    ├── pipeline/
    │   ├── orchestrator.py      ← wires the intake gate and all 14 steps
    │   ├── step0_intake_gate.py
    │   ├── step1_preprocess.py
    │   ├── step2_ner.py
    │   ├── step3_aggregate.py
    │   ├── step4_embeddings.py
    │   ├── step5_categorize.py
    │   ├── step6_graph_context.py
    │   ├── step7_candidates.py
    │   ├── step8_reasoning.py
    │   ├── step9_ranking.py
    │   ├── step10_consistency.py
    │   ├── step11_diagnosis_filter.py
    │   ├── step12_diagnosis_coding.py
    │   ├── step13_diagnosis_subgraph.py
    │   └── step14_diagnosis_grounding.py
    └── utils/
        ├── timing.py
        ├── logging.py
        └── text.py            ← shared text-comparison helpers
```

---

## Prerequisites

The pipeline's downstream services must be running:

| Service | Port |
|---|---|
| MedGemma (LLM) | 8000 |
| NER Service | 8001 |
| Embedding Service | 8002 |
| MedCAT Service | 8004 |

---

## Quick Start

The orchestrator is already wired into this repo's root `docker-compose.yml` and Helm chart — it
is not a standalone add-on. From the repo root:

```bash
docker compose up --build -d
```

### Test it

```bash
curl -X POST 'http://localhost:8003/Composition/$analyze-note' \
  -H "Content-Type: application/json" \
  -d '{"resourceType": "Parameters", "parameter": [{"name": "note", "valueString": "Patient presents with SOB and CP. BP 158/96. ECG shows ST elevation. History of HTN and DM. Rule out PE."}]}' \
  | python3 -m json.tool
```

Check pipeline stage info:

```bash
curl http://localhost:8003/pipeline | python3 -m json.tool
```

---

## Configuration

All settings are env-var driven via `config.py`. Key variables:

| Variable | Default | Description |
|---|---|---|
| `LLM_BASE_URL` | `http://localhost:8000` | MedGemma endpoint |
| `NER_BASE_URL` | `http://localhost:8001` | NER service |
| `EMBEDDING_BASE_URL` | `http://localhost:8002` | Embedding service |
| `ENTITY_SIMILARITY_THRESHOLD` | `0.85` | Cosine sim for clustering |
| `DIAGNOSIS_MIN_CONFIDENCE` | `0.25` | Drop diagnoses below this (applied after the consistency check) |
| `EXPAND_ABBREVIATIONS` | `true` | Expand clinical abbreviations |
| `DEBUG_PIPELINE` | `false` | Log intermediate stage outputs |
| `LLM_TEMPERATURE` | `0.1` | LLM sampling temperature |
| `LOG_LEVEL` | `info` | `debug`/`info`/`warning`/`error` |
| `SUFFICIENCY_GATE_ENABLED` | `true` | Step 0 guardrail/sufficiency gate before the pipeline runs |
| `SUFFICIENCY_GATE_TIMEOUT` | `15` | Per-request timeout (seconds) for the gate's own LLM call |
| `LANGFUSE_TRACING_ENVIRONMENT` | `production` | Tags this service's Langfuse traces; the evaluator overrides this to `evaluation` per-request via an `X-Trace-Environment` header |
| `LANGFUSE_TRACING_ENABLED` | `true` | Kill switch for medgemma usage tracing (LANGFUSE_PUBLIC_KEY/SECRET_KEY/HOST are read directly by the Langfuse SDK, not through this app's own config) |

---

## Error Handling

| Scenario | Behaviour |
|---|---|
| One NER model down | Continues with the other model's results |
| LLM returns invalid JSON | Falls back to safe defaults (raw entity list) |
| Embedding service down | Entities not clustered; each stays independent |
| All downstream services down | Returns 503 with structured error |

---

## Future Extensions

**SNOMED/ICD mapping**: In `step4_embeddings.py`, replace the cosine clustering loop with a UMLS API call. The interface (`List[AggregatedEntity]` → `List[NormalizedEntity]`) doesn't change.

**Caching across requests**: Replace the in-process `EmbeddingClient._cache` dict with Redis.

**API gateway**: Add nginx upstream blocks pointing to `:8001`, `:8002`, `:8003`; no service code changes required.
