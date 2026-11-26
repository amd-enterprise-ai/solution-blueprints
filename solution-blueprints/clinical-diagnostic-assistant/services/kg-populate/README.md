<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# kg-populate

A one-shot job that populates Neo4j with a curated SNOMED CT concept + relationship graph,
entirely automatically — no manually-staged data, since the blueprint doesn't ship licensed
SNOMED/UMLS content. Knowledge-graph profile only
(`deploymentProfile: knowledge-graph`).

## What it does

1. **`download_snomed.py`** — downloads the current SNOMED CT US Edition release directly from
   NLM's own non-interactive UMLS Terminology Services (UTS) Download API, using `UMLS_API_KEY`
   (the same key used for the MedCAT model download — a standard UMLS Metathesaurus license
   already covers SNOMED CT US Edition access). Idempotent by file presence on disk: skips the
   download if the destination file already exists.
2. **`extract_concepts.py`** — loads the MedCAT model pack's concept database (CDB) directly (the
   same model pack already downloaded for `medcat-service`) — not through the medcat-service REST
   API, which has no bulk-export endpoint — and filters its vocabulary down to a curated concept
   subset (semantic type + training-frequency floor, hard-capped by `KG_MAX_CONCEPTS`). This
   guarantees the graph's concept IDs (CUIs) match what the live pipeline's MedCAT service actually
   produces at runtime. Also exposes `inspect_type_ids`, a diagnostic helper that logs the real
   `type_id` distribution found in a given model pack (SNOMED-built CDBs assign `type_id`s as
   opaque per-build hashes, not stable UMLS TUIs, so this is how the semantic-type filter's
   name-to-id resolution is verified against a real pack).
3. **`load_graph.py`** — streams the SNOMED relationship file (never loaded fully into memory —
   full SNOMED relationship releases run to millions of rows), keeps only relationships where
   both endpoints are in the curated concept subset, restricted to nine relationship types
   (`IS_A`, `ASSOCIATED_WITH`, `DUE_TO`, `CAUSATIVE_AGENT`, `FINDING_SITE`,
   `ASSOCIATED_MORPHOLOGY`, `PATHOLOGICAL_PROCESS`, `CLINICAL_COURSE`, `SEVERITY`), and
   batch-loads both concepts and relationships into Neo4j.
4. **`main.py`** — orchestrates all three in order, after an idempotency check.

## Idempotency

A `:Meta {graph_version: ...}` sentinel node is written to Neo4j on successful completion.
`GRAPH_VERSION` (a constant in `main.py`, currently `"3"`) is checked first on every run — if a
sentinel with that version already exists, the entire pipeline is skipped, including both
downloads. Re-running this after a successful population (`docker compose run --rm kg-populate`, or the
Helm Job on a redeploy) is a fast no-op, not a repeat of the full download+parse+load cycle. Bump
`GRAPH_VERSION` in `main.py` to force a rebuild on the next run.

## Configuration

| Variable | Required | Description |
|---|---|---|
| `NEO4J_URI` | yes | Bolt connection URI |
| `NEO4J_USERNAME` | no (default `neo4j`) | |
| `NEO4J_PASSWORD` | yes | |
| `UMLS_API_KEY` | yes | NLM UTS API key — same one used by the MedCAT model download |
| `MEDCAT_MODEL_PACK_PATH` | yes | Path to the already-downloaded MedCAT model pack (concept vocabulary source) |
| `SNOMED_RELEASE_DIR` | no (default `/artifacts/snomed_release`) | Cache directory for the downloaded SNOMED release |
| `KG_MIN_TRAINING_COUNT` | no (default `2`, same across docker-compose and Helm) | Frequency floor for which concepts enter the graph — the scaling knob toward the full vocabulary |
| `KG_MAX_CONCEPTS` | no (default `75000`, same across docker-compose and Helm) | Hard ceiling applied after the frequency filter, keeping the most training-frequent concepts if exceeded |

## Running it

- **Docker Compose:** `docker compose run --build --rm kg-populate`.
- **Kubernetes:** the `kg-populate` Helm `Job`, gated on `deploymentProfile: knowledge-graph`
  (via `neo4j.enabled`, which defaults from `deploymentProfile`). See `docs/DEPLOYMENT.md`'s
  Troubleshooting section for what to check if it fails, including the `field is immutable` fix
  if a redeploy changes this Job's image tag.

## Note on `medcat==2.8.6`

Pinned deliberately to the 2.x line, not 1.x — the model packs this project downloads are MedCAT
v2 format (a `cdb/` directory with `.schema.json`/`.serialised_by` markers, not 1.x's flat
`cdb.dat` file). v2's base install also has no `pkg_resources` dependency. Don't "helpfully" bump
this without re-verifying against a real downloaded model pack.
