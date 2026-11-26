<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# Clinical Diagnostic Assistant Frontend

The web UI for the Clinical Diagnostic Assistant. It is a React + TypeScript + Vite
single-page app that calls the orchestrator's HTTP API and renders the results.

This README is written for someone connecting the backend, not necessarily a
frontend developer. You do **not** need to understand the React code to wire this
up — you only need to know which endpoints it calls and where to point it.

---

## What the UI expects from the backend

The app calls a handful of backend HTTP endpoints, all as relative paths (no
hardcoded host). Something in front of it — nginx in production, the Vite dev
proxy in development — forwards those paths to the orchestrator.

| Method & path                     | When                                         | Request body               | Response                                |
| ---------------------------------- | ---------------------------------------------- | ---------------------------- | ------------------------------------------ |
| `POST /Composition/$analyze-note` | User clicks Analyze                          | FHIR `Parameters` (below)  | FHIR `Bundle`, or an `OperationOutcome` |
| `GET /sys/health`                 | On load + every 30s                          | —                           | `SysHealthResponse` (below)             |
| `GET /pipeline`                   | Once, cached at module scope                 | —                           | `PipelineInfoResponse` (below)          |
| `GET /concepts/{cui}`             | User clicks a node in a diagnosis's KG panel | —                           | `ConceptMetadata`                       |

These shapes mirror the orchestrator's `app/schemas.py`, `app/fhir/`, and
`app/main.py` exactly. If those change on the backend, the matching
TypeScript types live in `src/types/api.ts` and must be updated to match.
**That file is the contract.**

### `POST /Composition/$analyze-note` (the important one)

This is a FHIR Operation — it supersedes the 0.1.x bare-JSON `POST /analyze`
endpoint (a plain `{ "text": "<note>" }` POST body), which is no longer served.
The request body is a FHIR
`Parameters` resource wrapping the note text (1-50,000 chars):

```jsonc
{
  "resourceType": "Parameters",
  "parameter": [ { "name": "note", "valueString": "<note text>" } ]
}
```

On success the orchestrator returns a FHIR document **Bundle**
(`Composition`/`Observation`/`Condition`/`Procedure`/`RiskAssessment`/
`DiagnosticReport` resources, with the pipeline's entities, diagnoses, and
knowledge-graph subgraph encoded as FHIR extensions). If the backend's Step 0
intake-sufficiency gate rejects the note, the response is a FHIR
`OperationOutcome` instead of a Bundle (see "Things the UI fakes" below).

**The frontend never parses the raw Bundle in the places that render it.**
`src/hooks/useAnalyze.ts` fetches this endpoint, then passes the JSON body to
`parseAnalysisBundle()` in `src/utils/fhirBundle.ts` — plain client-side
TypeScript (no proxy or server-side step involved) that walks the Bundle's
`entry` array and its extensions and reconstructs the flatter shape the rest
of the component tree consumes. `useAnalyze.ts` then
re-shapes that result into `AnalyzeResponse`:

```jsonc
{
  "entities_raw":        [ { "text", "label", "start", "end", "source", "negated", "cui"?, "cui_url"? } ],
  "entities_normalized": [ { "canonical", "label", "variants", "mention_count", "negated", "cui"?, "cui_url"? } ],
  "categorized_entities": { "symptoms": [], "diseases": [], "findings": [], "procedures": [], "other": [] },
  "diagnoses": [
    {
      "name", "confidence", "evidence", "reasoning"?, "consistency_note"?,
      "cui"?, "cui_url"?,
      "supporting_subgraph"?: {
        "in_graph", "layer1_nodes", "layer1_edges", "layer2_nodes", "layer2_edges", "note_grounded"
      }
    }
  ],
  "pipeline_meta": null
}
```

`cui`/`cui_url` appear only when an entity or diagnosis was matched to a
UMLS/SNOMED concept (medcat-sourced only, for raw entities). `pipeline_meta`
is always `null` on this path — the Bundle carries no representation of stage
timings, so `useAnalyze.ts` can't reconstruct it. `supporting_subgraph` is
`null` when the knowledge-graph feature is disabled or the diagnosis's
concept isn't coded; its `note_grounded` field is an internal-only signal the
frontend never renders and is always reconstructed as `false` on this path
(it isn't a real value round-tripped from the backend).

Errors — a pipeline exception or a malformed request, not just the
intake-gate rejection — also arrive as a FHIR `OperationOutcome`; the
frontend reads the diagnostic text at `issue[0].details.text`. The legacy
`{ "detail": ... }` / `{ "error": ... }` keys are also checked as a fallback
in `useAnalyze.ts`, for any non-FHIR responder that might sit in front of the
orchestrator, but this endpoint itself does not return that shape.

### `GET /sys/health`

Drives the status pills in the header:

```jsonc
{
  "status": "ok", // or "degraded"
  "services": {
    "orchestrator": { "status": "ok", "latency_ms": 0 },
    "ner": { "status": "ok", "latency_ms": 12.3 },
    "embedding": { "status": "ok", "latency_ms": 8.1 },
    "llm": { "status": "ok", "latency_ms": 41.7 },
    "neo4j": { "status": "ok", "latency_ms": 3.2 }
  }
}
```

Per-service `status` is `"ok"` / `"degraded"` / `"down"` / `"disabled"` —
`"disabled"` only ever appears on `neo4j`, meaning the knowledge-graph feature
is turned off by config, not that it failed a probe.

### `GET /pipeline`

Fetched once and cached at module scope (`src/hooks/usePipelineStages.ts`) to
drive the progress checklist described under "Things the UI fakes" below:

```jsonc
{ "stages": [ { "step": 0, "name": "intake_gate", "type": "llm", "service": "medgemma" }, "…" ] }
```

`type` is `"deterministic"` or `"llm"`; `step`/`name`/`service` are whatever
the orchestrator's pipeline currently defines — this list is not hardcoded on
the frontend (see below).

### `GET /concepts/{cui}`

Fetched on demand when the user clicks a node in a diagnosis's
knowledge-graph panel, to populate the metadata popup: `ConceptMetadata` is
`{ "cui", "preferred_name", "synonyms": [], "cui_url"? }`.

---

## Running it locally

Prerequisites: **Node.js 20.19+ or 22.12+** (Vite 8 requires it). Check with
`node --version`.

```bash
cd services/ui/frontend
npm install
npm run dev          # serves on http://localhost:5173
```

With nothing else running, the app loads but the header pills stay amber
("Connecting…") and Analyze will fail — because there's no backend behind the
proxy yet. You have two ways to give it one.

### Option A — point it at the real orchestrator

The Vite dev proxy forwards `/Composition`, `/sys`, `/pipeline`, and
`/concepts` to whatever `VITE_PROXY_TARGET` is set to (default
`http://localhost:8003`; see `vite.config.ts`). So if the real
orchestrator is running on `:8003`, the default already works — just start the
stack and run `npm run dev`. To point elsewhere:

```bash
cp .env.example .env.local
# edit .env.local: VITE_PROXY_TARGET=http://your-host:8003
npm run dev
```

No code change is needed to switch between mock and real — only this env var.

### Option B — run against the mock (no backend / no GPU needed)

A standalone mock orchestrator lives at `services/ui/mock/mock_orchestrator.py`.
It serves the same endpoints with hand-authored, schema-accurate responses so the
whole UI can be exercised without the real services — useful when the GPU the
real pipeline needs isn't available.

```bash
cd services/ui/mock
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install fastapi uvicorn
python mock_orchestrator.py        # serves on http://localhost:8003
```

Then `npm run dev` in `frontend/` in another terminal — the default proxy hits
it. The mock is **dev-only** and is not part of any production build.

---

## Things the UI fakes (read this before wiring up)

A few UI behaviors are not backed by the backend. They are implemented on the
frontend as clearly-marked seams.

1. **"Insufficient data" gating is computed client-side, pre-flight.** Before
   allowing Analyze — before any request is even sent — the UI runs a text
   heuristic (`src/utils/sufficiency.ts`) that looks for Vital Signs / Physical
   Exam / Labs-ECG sections and blocks the button if they're missing. This is a
   best-effort regex and **can wrongly flag a valid note**. `SUFFICIENCY_BLOCKS`
   (top of that file) flips between hard-block and advisory in one line.

   The backend also has its own, independent sufficiency check: Step 0 of
   the pipeline (`app/pipeline/step0_intake_gate.py`) runs an LLM-based
   intake-sufficiency gate *after* a request is actually sent. If it rejects
   the note, `POST /Composition/$analyze-note` returns a FHIR
   `OperationOutcome` instead of a normal Bundle — this is not a field on
   `AnalyzeResponse`, and it isn't wired into `sufficiency.ts` at all. The two
   checks are independent and can disagree: the frontend heuristic can block a
   note the backend gate would have accepted, or let one through that the
   backend later rejects.

2. **The progress checklist reflects the real pipeline, but fakes how it
   advances.** `StageProgress.tsx` (via `src/hooks/usePipelineStages.ts`)
   fetches `GET /pipeline` and renders one row per stage the backend currently
   reports — so the checklist's item count and stage names are not
   hardcoded; they track whatever the orchestrator's pipeline currently
   defines. What's faked: each row is ticked off after a fixed
   per-stage timeout (`llm`-typed stages get a longer simulated dwell than
   `deterministic` ones — `TYPE_WEIGHT` in `StageProgress.tsx`), not real
   streamed backend progress. `POST /Composition/$analyze-note` returns
   one response at the end; there is no SSE/WebSocket/polling channel
   reporting the pipeline's actual position. Real per-stage progress would
   require the backend to stream; the ticking is illustrative only.

3. **The "Schedule" button does nothing.** In the Add-Note modal it logs to the
   console. There is no scheduling endpoint. Wire it to a real call or remove it.

4. **The 3 sample notes are hardcoded** in `src/utils/sampleNotes.ts` so the app
   shows content on first load. Notes added via "New" live only in memory and are
   lost on refresh — there is no persistence layer. Add one if needed.

5. **Entity character offsets are unused by the UI.** `entities_raw` includes
   `start`/`end`, shown verbatim in the Raw Entities table. The UI does not use
   them to highlight the note text, so their accuracy doesn't affect rendering.

---

## Production build

```bash
npm run build        # type-checks then builds to dist/
```

Run `npm test` to run the unit test suite (vitest).

`dist/` is static files (an `index.html` + hashed JS/CSS). In production these
are served by nginx, which also proxies `/Composition/$analyze-note`,
`/sys/health`, `/pipeline`, and `/concepts/{cui}` to the orchestrator — the
same relative-path setup the dev proxy mimics. `services/ui/Dockerfile`
builds this app in a Node stage and copies its `dist/` into the nginx image
(see `services/ui/nginx.conf`); `services/ui/static/index.html` (the
pre-React UI from 0.1.x) is vestigial and not referenced by either file.

---

## Project layout

```
services/ui/
├── frontend/                 ← this app
│   ├── src/
│   │   ├── types/api.ts       ← the API contract (mirrors schemas.py)
│   │   ├── hooks/             ← useAnalyze (POST /Composition/$analyze-note),
│   │   │                        useSystemHealth, usePipelineStages, useGraphPanelState
│   │   ├── utils/             ← sufficiency, sample notes, fhirBundle (Bundle → AnalyzeResponse), status helpers
│   │   └── components/        ← one folder per component (.tsx + .module.css)
│   ├── .env.example           ← proxy-target config
│   └── vite.config.ts         ← dev proxy lives here
├── mock/
│   └── mock_orchestrator.py   ← dev-only fake backend
├── static/                    ← legacy pre-React UI; vestigial, not used by Dockerfile/nginx.conf
├── Dockerfile                 ← builds this app and serves its dist/ via nginx
└── nginx.conf                 ← proxies /Composition/$analyze-note, /sys/health, /pipeline, /concepts
```
