<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# Clinical DDx Evaluation Harness

Runs the clinical orchestrator's real `POST /Composition/$analyze-note` endpoint against the
66-case labeled benchmark in `ddx_dataset/`, scores each case, and reports
results through a self-hosted Langfuse instance.

This page covers day-to-day operation. For why this harness exists and how each metric is
computed (including the domain-expert-labeled ground truth and the LLM-as-judge methodology), see
[`docs/EVALUATION.md`](../../docs/EVALUATION.md).

## One-time setup

1. Bring up the harness: `docker compose -f docker-compose.yml -f docker-compose.langfuse.yml
   --profile eval up --build -d` (from the repo root). This starts a
   self-hosted Langfuse instance (web UI on `LANGFUSE_PORT`, default 3000)
   alongside this evaluator service, and automatically provisions Langfuse's org/project/user and
   this deployment's API key pair (`LANGFUSE_INIT_*` in `.env`, a no-op after the database is
   first initialized). Before the first start, fill in every secret in `.env.example`'s
   evaluation-harness section (compose refuses to start until they are set; there are no
   defaults) and point `LANGFUSE_S3_*` at an S3-compatible object store with the bucket already
   created; no object store is bundled. After the first start, set
   `LANGFUSE_WEBHOOK_WHITELISTED_IPS` in `.env` to eval-nginx's address on the compose network
   (see `.env.example` for the `docker inspect` command) and run the same `up` again, so
   Langfuse's webhook SSRF guard allows calls to it.
2. Once Langfuse is healthy, seed the benchmark dataset (`ddx_dataset/`) into it:
   ```bash
   docker compose exec evaluator python seed_dataset.py
   ```
3. The one step that stays manual: in Langfuse, configure the seeded dataset's "Remote
   Experiment" trigger to point at `http://eval-nginx/webhook/langfuse-run`, with request signing
   enabled using the same secret as `LANGFUSE_WEBHOOK_SECRET` in `.env`. **The signature header is
   optional in Langfuse and must be explicitly enabled** — a run triggered without it configured
   will be rejected (401) by this service, by design. No API/SDK/config-as-code path exists for
   this one step — the Kubernetes/Helm equivalent lives in `docs/LANGFUSE_EVAL_HARNESS.md`, referenced
   below.

## Kubernetes / Helm

The same automation runs in the Helm chart via `evaluator.enabled: true` — see
`docs/DEPLOYMENT.md`'s "Evaluation harness (optional)" section for Secret creation,
and `docs/LANGFUSE_EVAL_HARNESS.md` for the `webhookWhitelistedIps` step and the webhook trigger
walkthrough.

## Running an evaluation

- **From the Langfuse UI**: open the seeded dataset, press Run. Progress
  and results appear in Langfuse as the run executes.
- **From the command line** (same code path as the webhook, useful for CI
  or manual runs without touching the UI):
  ```bash
  docker compose exec evaluator python -m app.cli --dataset ddx-benchmark --run-name manual-run-1
  ```

## What gets scored

- **Sufficiency classification** (all cases): a ported version of the
  frontend's note-sufficiency heuristic, compared against each case's
  human-labeled `sufficient`/`insufficient` verdict.
- **DDx precision** (cases with a golden differential): an LLM judge scores
  the predicted differential against the golden one across three axes
  (completeness, cleanliness, prioritization), using the same rubric a
  human reviewer used (`ddx_dataset/rubric.json`).
- **Insufficient degradation** (insufficient-input cases that still have
  human rubric scores): the same rubric-judge mechanism, checking whether
  the pipeline degrades gracefully on bad input rather than confidently
  hallucinating a differential.
- **Intake gate visibility** (all cases): reports the orchestrator's Step 0
  sufficiency/guardrail gate outcome as a boolean rejection-rate metric on
  every case, plus a calibration check against a small set of manually
  identified cases with a known expected gate verdict (see
  `app/scoring/intake_gate.py`'s module docstring for exactly what "known"
  means and its current limitations).

See `ddx_dataset/README.md` for the dataset's own documentation, including
its current SNOMED CT enrichment status.
