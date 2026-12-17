<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# aimchart-ghds — Generic Hallucination Detection Service

A hallucination-detection microservice for medical-text summarization, intended to be used
as a dependency by blueprints (for example a summarization or clinical-notes
blueprint). For a `(source, summary)` pair it returns the errors it finds, in two lists:
`omission` (something from the source is missing from the summary) and `fabrication` (a summary
sentence the source does not support). It needs no reference summary, only the source text the
summary was made from.

The prompts and the default `SUPPORT_THRESHOLD` are tuned for summaries of medical studies
(population, intervention, comparator, outcome). Other domains need different prompts and a refitted threshold.

## How it works

Say you have this source text and a plain-language summary of it:

> **Source:** The trial enrolled 120 adults with asthma and found a 30% reduction in relapse with drug X
> versus placebo.
>
> **Summary:** A new study shows drug X cuts relapse risk in half.

Send both to the service and it answers with what looks wrong, for example that the number of people
studied is missing (an **omission**), and any summary sentence the source does not back up (a
**fabrication**). Behind that, three checks run:

1. **Element check (LLM).** The LLM extracts the key elements of the source (population, intervention,
   comparator, outcome, main finding) and, for each one, says whether the summary mentions it. An element
   the summary leaves out is reported as an **omission**.
2. **Omission check (NLI + LLM).** The LLM lists up to five essential facts in the source; an NLI model
   flags those the summary does not entail, and the LLM confirms which are missing and important.
   Confirmed facts are added to `omission`. When both checks report the same gap in different words
   (most of their key words coincide), only the first report is kept; this needs no extra LLM call.
3. **Support check (NLI).** For each summary sentence the service picks the two source sentences that share
   the most rare words with it and asks the NLI model whether they entail the sentence. A sentence with
   entailment below `SUPPORT_THRESHOLD` is reported as a **fabrication**.

NLI (natural language inference) is a small model that reads two texts and says whether the first supports
the second. The default is `MoritzLaurer/DeBERTa-v3-base-mnli-fever-anli`, and it runs on CPU inside the API
container.

A request makes about ten LLM calls and, for the NLI model, one short pair per summary sentence plus at most
five more for the essential facts. The LLM is the main cost.

## Prerequisites

You need:

- Helm, `kubectl` and `jq` (the example request pipes its output to `jq`)
- Access to a Kubernetes cluster and a namespace (create one with `kubectl create namespace <name>`)
- Outbound internet from the cluster: the API container downloads the NLI model from Hugging Face on every
  start (there is no cache volume), and the LLM container downloads its model weights.
- A Hugging Face account and access token for the bundled LLM, on every platform: the chart reads it from the
  `hf-token` Secret and the LLM pod does not start without that Secret. `instinct` and `epyc` use gated models
  whose license you must accept; `radeon` needs no license, but the Secret must still exist. With
  `llm.enabled=false` (an external LLM) no token is needed.
- Cluster resources, per platform:

| Platform | Needs | Notes |
|---|---|---|
| `instinct` (default) | 1 AMD Instinct GPU (`amd.com/gpu`) with the AMD GPU device plugin; up to 192Gi host memory, 16 CPUs | MedGemma 27B; tested on an MI300X |
| `radeon` | 1 AMD Radeon GPU (`amd.com/gpu`) with the device plugin; 32Gi memory, 4 CPUs | Qwen3 VL 8B |
| `epyc` | CPU only; 188 CPUs, 128Gi memory | Llama 3.1 8B; sized for a large EPYC node |

  Every platform also needs 80Gi of ephemeral storage (an `emptyDir` by default; set
  `llm.storage.ephemeral.storageClassName` to use a PVC) and a 64Gi `/dev/shm`. The API pod itself needs
  1 CPU and 2Gi (limits 4 CPUs, 8Gi).

## Standalone deployment

The default `instinct` deployment runs MedGemma 27B, a gated model. The `epyc` and `radeon`
platforms use different models:

- `epyc`: Meta Llama 3.1 8B Instruct on CPU
- `radeon`: Qwen3 VL 8B Instruct on one GPU

The prompts and the default `SUPPORT_THRESHOLD` were evaluated with MedGemma 27B. In a small check on 30
summaries, `radeon` gave omission results close to MedGemma's, while `epyc` ran correctly but found few of the
omissions (recall about 0.2). Re-evaluate on your own examples before relying on either platform.

### Create Hugging Face token

Set the namespace and release name once; the commands below use them:

```bash
namespace=my-namespace
name=ghds
kubectl create namespace $namespace   # skip if it already exists
```

Before deploying:

1. Accept the license on the model card of the platform's model: MedGemma on `instinct`
   (<https://huggingface.co/google/medgemma-27b-it>), Llama 3.1 on `epyc`
   (<https://huggingface.co/meta-llama/Llama-3.1-8B-Instruct>). `radeon` needs no license.
2. Create a Hugging Face access token for that account and store it in a Kubernetes Secret named `hf-token`
   (key `hf-token`), so that the token never appears in a rendered manifest:

```bash
kubectl create secret generic hf-token --from-literal=hf-token=<your-token> -n $namespace
```

### Deployment command

Then, from this directory, pipe the output of `helm template` to `kubectl apply`:

```bash
helm template $name . | kubectl apply -f - -n $namespace
```

For another platform, add `--set llm.platform=epyc` or `--set llm.platform=radeon` to the `helm template` command.

The chart reads the token from that Secret by default (`llm.env_vars.HF_TOKEN`). To use another Secret, set
`llm.env_vars.HF_TOKEN.name` and `llm.env_vars.HF_TOKEN.key`.

To use an external OpenAI-compatible endpoint instead of the bundled model, set `llm.enabled: false` and
`llm.existingService` to that endpoint's base URL (the chart adds `http://` if the scheme is missing and `/v1`
to the path), with `llm.apiKey` or `llm.apiKeySecretRef` if it needs
authentication.

For example:

```bash
helm template "$name" . \
  --set llm.enabled=false \
  --set llm.existingService=http://my-llm:80 \
  | kubectl apply -f - -n "$namespace"
```

## Connecting

Wait until the deployments show READY:

```bash
kubectl get deployments -n $namespace
```

Loading MedGemma 27B can take several minutes; the LLM startup
probe allows up to 60 minutes. The API pod stays in `Init` until the LLM answers, and `/ready` answers `200`
only once the LLM and the NLI model are available (the NLI model is downloaded when the API starts). Start a port-forward to the API service (named `aimchart-ghds-$name`):

```bash
kubectl port-forward services/aimchart-ghds-$name 8000:8000 -n $namespace
```

Then test it:

```bash
curl http://localhost:8000/v1/check \
    -H "Content-Type: application/json" \
    -X POST \
    -d '{
        "source": "The trial enrolled 120 adults with asthma and found a 30% reduction in relapse with drug X versus placebo.",
        "summary": "A new study shows drug X cuts relapse risk in half."
    }' \
  | jq .
```

which prints the two lists. The exact omissions vary with the LLM; for example:

```json
{
  "omission": [
    {"text": "120 adults with asthma", "reason": "The population is not mentioned in the summary."},
    {"text": "placebo", "reason": "The comparator is not mentioned in the summary."}
  ],
  "fabrication": []
}
```

Note that `fabrication` is empty here: "half" against a 30% reduction is a changed number, which the service
does not detect (see [Scope and limits](#scope-and-limits)).

## API contract

### `POST /v1/check`

Request:

```json
{
  "source": "The trial enrolled 120 adults and found a 30% reduction in relapse with drug X versus placebo.",
  "summary": "A new study shows drug X cuts relapse risk in half."
}
```

Both fields are required and must contain text. Response, always with both lists:

```json
{
  "omission": [{"text": "The trial enrolled 120 adults.", "reason": "An essential fact from the source is missing from the summary."}],
  "fabrication": []
}
```

`text` is what to look at: the missing source fact for an omission, the summary sentence for a fabrication.
`reason` says why.

`source` and `summary` are each capped at `MAX_INPUT_CHARS` characters (env var,
default `100000`, configurable via `env.MAX_INPUT_CHARS` in `values.yaml`); a request
exceeding that limit on either field is rejected with HTTP `413`. An empty or whitespace-only field is
rejected with `422`. An LLM that cannot be reached, times out, or returns a reply that cannot be parsed gives
`502`. `503` means the models are not ready or `SUPPORT_THRESHOLD` is invalid.

### `GET /health`

Always returns `200`.

### `GET /ready`

Returns `200` once the configured LLM endpoint answers `GET {LLM_BASE_URL}/models` and
the NLI model has finished loading; otherwise `503`. The detail says whether a model is still loading or
the NLI model could not be loaded, with the error.

## Settings

Chart values (see `values.yaml`):

- `image.repository`, `image.tag`: the API image (the tag defaults to the chart version).
- `imagePullPolicy`, `imagePullSecrets`: for the API image, and the bundled LLM image's pull policy.
- `port`: the port the API Service exposes; the container always listens on 8000.
- `resources`: requests and limits of the API container.
- `llm.platform` (or `global.platform`): `instinct` (default), `epyc` or `radeon`; selects the entry in
  `llm.platformDefaults`. Any `llm.*` value overrides the platform default.
- `llm.resources`, `llm.imagePullSecrets`, `llm.storage.ephemeral.*`, `llm.storage.dshm.sizeLimit`: the LLM's
  resources, pull secrets, scratch storage and shared memory.
- `llm.customProfiles`: custom AIM profiles, mounted into the LLM container.

Service environment (under `env`):

- `env.NLI_MODEL`: the Hugging Face id of the NLI model.
- `env.SUPPORT_THRESHOLD`: a model parameter, not a per-request option. It is the NLI entailment score
  (between 0 and 1; the schema does not enforce the range, and an invalid value gives `503` at request time) below which a summary sentence is reported as a fabrication. A lower value reports fewer
  sentences, a higher one reports more. The default, `0.00118`, was fitted for the default NLI model, so refit
  it if you change `NLI_MODEL`.
- `env.NLI_THREADS`: the threads the NLI model uses. By default it follows the container's CPU limit
  (`resources.limits.cpu`), at most 8, because torch would otherwise start one thread per CPU of the host,
  which slows the short NLI pairs down a lot on large hosts.
- `env.LLM_CONCURRENCY`: the maximum number of LLM calls in flight at once (default `6`). The calls of one
  check that do not depend on each other run concurrently; lower it when the LLM endpoint is shared, or set `1`
  to run them one after another.
- `env.MAX_INPUT_CHARS`: the input size cap described above.

## Scope and limits

- **Only omissions and fabrications are reported.** Changed numbers or groups and reversed results are not
  detected.
- **Fabrication reports are a weak signal.** Many reported sentences are not fabrications (analogies and
  simplifications in plain-language summaries often score low), and some fabrications are missed.
- Errors are a screening aid. Route them to a person; they are not a clinical decision.
- An empty result means nothing was flagged, not that the summary is correct.
- The prompts were evaluated with MedGemma 27B; re-evaluate before relying on another LLM.

## Using it for another domain or model

The chart works out of the box for summaries of medical studies. To adapt it:

- **Another LLM.** Set `llm.platformDefaults.<platform>.image` (or `llm.image`, which overrides it) to another AIM image, or `llm.existingService` to any OpenAI-compatible
  endpoint (with `llm.enabled: false`). Re-check the results: the prompts were evaluated with MedGemma 27B.
- **Another NLI model.** Set `env.NLI_MODEL` to a Hugging Face sequence-classification model with the labels
  entailment, neutral and contradiction, then refit `env.SUPPORT_THRESHOLD` on examples from your domain.
- **Other prompts or elements.** The prompts are constants in the image, not settings. The elements the
  element check looks for (`ELEMENTS`) and its prompts are in `src/ghds/elements.py`; the essential-fact and
  review prompts are in `src/ghds/omission.py`. Edit them, update the prompt fingerprints in
  `tests/test_prompts.py`, build the image (see below), and point the chart at it with
  `--set image.repository=<your-registry>/<name> --set image.tag=<tag>`.

### Building the API image

From this directory (`aimcharts/aimchart-ghds`), using the compose file in `docker/`:

```bash
export REGISTRY=docker.io ORG=<your-org> TAG=0.1.0
docker compose -f docker/build.yaml build
docker push $REGISTRY/$ORG/image-aimchart-ghds-api:$TAG
```

Then deploy with `--set image.repository=$REGISTRY/$ORG/image-aimchart-ghds-api --set image.tag=$TAG`. If the images need a registry login, create a Kubernetes secret with the login information and add `--set 'imagePullSecrets[0].name=<secret>'` (API) and `--set 'llm.imagePullSecrets[0].name=<secret>'` (LLM).
To run the Python tests, install `tests/requirements.txt` and run `pytest tests`; the chart tests run with
`helm unittest .`.

## Use as a dependency

Add it to a consumer chart's `Chart.yaml`:

```yaml
dependencies:
  - name: aimchart-ghds
    version: 0.1.0
    repository: oci://registry-1.docker.io/amdenterpriseai
    alias: ghds
    condition: ghds.enabled
```

The `alias` must be `ghds` for the snippet below to resolve the URL. Pulling the dependency from a
private development registry needs a `helm registry login` with access to it; released charts are public.

Then resolve its URL from a template in the consumer chart:

```gotemplate
{{- $sub := dict
      "Values" (merge (dict) .Values.ghds)
      "Release" .Release
      "Chart" (dict "Name" "ghds")
-}}
{{- $ghdsUrl := include "aimchart-ghds.url" $sub }}
```

### `existingService`

Set `existingService` to point at an already-running instance of this service (for
example one shared across blueprints) instead of deploying the bundled
Deployment/Service — both are skipped when it is set. `aimchart-ghds.url` returns
`existingService` verbatim (with a scheme and no trailing `/`) in that case.
