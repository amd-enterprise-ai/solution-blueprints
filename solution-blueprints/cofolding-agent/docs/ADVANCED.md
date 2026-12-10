<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# Cofolding Agent Advanced Deployment Options

This page covers options that most deployments do not need: a different LLM image or model, LLM engine arguments, Boltz2 AIM startup and logs, storage classes and existing claims, supplying an MSA, publishing and securing the web interface, running without the web interface, and the optional private scorers. For the standard deployment, see the [Deployment Guide](./DEPLOYMENT.md). The commands use the shell variables `name` and `namespace`, which the [Default Deployment](./DEPLOYMENT.md#default-deployment) section defines.

## Default AIM image and GPU compatibility

By default, the chart deploys this AIM on one GPU:

- `llm.image=docker.io/amdenterpriseai/aim-google-gemma-4-31b-it:0.13.0-preview`

The agent is a sequential Driver/Reviewer tool-caller, so it needs a model that can hold a long tool-calling chain together. On newer GPUs this image may not be the best match and can fail to start or run sub-optimally. To choose a newer AIM or a different model, see the [catalog of available AIMs](https://enterprise-ai.docs.amd.com/en/latest/aims/catalog/models.html).

**Two values must change together:**

| Value | Holds |
|---|---|
| `llm.image` | The AIM container image that serves the model. Overrides the platform default in `llm.platformDefaults.instinct.image`. |
| `agent.model` | The model id that the agent puts in every OpenAI chat-completion request. It must be a model id that the AIM serves. The default AIM serves `google/gemma-4-31B-it`. |

If the two disagree, the endpoint rejects every request with a "model not found" error and **every LLM call the agent makes fails**. The pods still start and report `Ready`, so the mismatch only shows up when you open a session.

Example, moving to Llama 3.1 8B Instruct:

```bash
name="my-deployment"
namespace="my-namespace"
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-cofolding-agent \
  --set llm.image=docker.io/amdenterpriseai/aim-meta-llama-llama-3-1-8b-instruct:0.11.1 \
  --set agent.model=meta-llama/Llama-3.1-8B-Instruct \
  | kubectl apply -f - -n $namespace
```

### LLM engine arguments

The stock AIM profile serves a context window of 32768 tokens. The system prompt and the tool schemas of the agent use roughly 20000 tokens, and a conversation needs more room. The exact count depends on the tokenizer of the model you serve: the agent sizes its own requests with a deliberately high estimate of about 23000 tokens (3.3 characters for each token), while a byte-pair tokenizer such as `o200k_base` counts about 18700 for the same text. Thus the chart sets `llm.env_vars.AIM_ENGINE_ARGS`. It raises the window to 131072 tokens and enables prefix caching. Prefix caching reuses the shared prompt between requests.

```yaml
llm:
  env_vars:
    AIM_ENGINE_ARGS: '{"max-model-len": 131072, "no-enable-prefix-caching": false, "enable-prefix-caching": null}'
```

The AIM merges these arguments over the profile that it selects for the GPU that it finds. The setting is thus not tied to one GPU model or one model image. The value must be a JSON string.

**GPU notes:**

- On MI350X and MI355X, the AIM selects an MXFP4 profile.
- On MI325X, every AIM profile is for manual selection only. The chart sets `AIM_ALLOW_UNOPTIMIZED` to `"true"`, so the AIM uses an unoptimized profile there. On MI300X, an optimized profile exists, and the AIM selects it. To choose a profile yourself, set `--set-string llm.env_vars.AIM_PROFILE_ID=<profile-id>`.

A smaller model does not need the default 120 GiB of ephemeral storage, and a larger one needs more. Plan for about twice the size of the weights. Set `llm.storage.ephemeral.quantity` to match, for example `--set llm.storage.ephemeral.quantity=64Gi` for an 8B model or `--set llm.storage.ephemeral.quantity=256Gi` for a 70B model.

## Boltz2 AIM image

The `boltz` pod has two containers, `aim` and `boltz`. For their roles and for the image value, see [Boltz2 AIM image](./DEPLOYMENT.md#boltz2-aim-image).

### Startup time

The `aim` container needs several minutes before it can predict a structure.

- At the first start, it downloads about 8 GB of model files into the `boltz-cache` volume. The download time depends on your network: a cold start took between about 7 and 20 minutes in our tests.
- It then runs test predictions to compile the model. A start with a filled cache takes about 4 minutes.

The `boltz` pod is `Ready` only after the AIM answers its health check. The agent pod waits for the Boltz-2 pod, so the agent is not usable before the model is loaded. The startup probe of the `aim` container allows up to one hour.

### Logs

Each container has its own log. Use `-c` to select the container.

```bash
kubectl logs -n $namespace deploy/aimsb-cofolding-agent-${name}-boltz -c aim -f
kubectl logs -n $namespace deploy/aimsb-cofolding-agent-${name}-boltz -c boltz -f
```

The `aim` log shows the model download and the compile steps. The `boltz` log shows the `/score` requests and the retries.

### Notes

- The chart selects the AIM profile `bentoml-mi300x-bf16-tp1-latency`. It runs with this profile on AMD Instinct MI300X and MI325X nodes; no override is needed on MI325X.
- The adapter keeps the MSA cache in `/shared/msa_cache`. The AIM does not fetch alignments.

## Storage options

The chart creates three PersistentVolumeClaims. For their sizes, access modes and contents, see [Storage](./DEPLOYMENT.md#storage).

**Storage class**

The `storageClassName` of each claim is empty by default, so the claim uses the default StorageClass of the cluster. Set `storage.<key>.storageClassName` only to choose a specific class. Change the size or the class per claim:

```bash
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-cofolding-agent \
  --set storage.shared.size=500Gi \
  --set storage.shared.storageClassName=my-rwx-class \
  --set storage.agentState.size=200Gi \
  --set storage.boltzCache.storageClassName=my-rwo-class \
  | kubectl apply -f - -n $namespace
```

**Existing claims**

Set `storage.<key>.existingClaim` when you create the claim yourself. For example, you create it when you need settings that the chart does not offer, or when you want to keep your data across redeployments. The chart then creates no PersistentVolumeClaim of its own for that key, so `kubectl delete` cannot remove it. Your claim must have the access mode that the key needs.

```bash
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-cofolding-agent \
  --set storage.shared.existingClaim=my-shared-pvc \
  --set storage.agentState.existingClaim=my-agent-state-pvc \
  --set storage.boltzCache.existingClaim=my-boltz-cache-pvc \
  | kubectl apply -f - -n $namespace
```

An init container (`storage.bootstrap.enabled`, on by default) creates the directory layout on the volumes before the agent starts, and makes the two volumes group-writable for the `podSecurityContext.fsGroup` group that every pod in the chart runs with. It writes a `.bootstrap-done` sentinel file at the root of each volume, so the recursive pass runs once per volume instead of on every pod restart. Delete that sentinel file to force the pass again after you copy data onto a volume from outside the chart. Turn the init container off only if you prepare those directories and permissions yourself.

## Supplying an MSA

Boltz-2 needs a multiple sequence alignment for the target. By default `scoring.boltz.useMsaServer` is `false` and `scoring.boltz.autoMsaFallback` is `true`, so the Boltz-2 adapter asks the public ColabFold server for the alignment the first time it sees a target sequence, then persists it. On a cluster without internet egress that call fails, so you put the alignment on the shared volume yourself.

There are two ways, and they use different filenames.

**1. Pre-fill the MSA cache (no change to the Therapeutic Target Profile).** Both the agent (`packages/reinvent4_mcp/ttp/mapper.py`) and the Boltz-2 adapter (`services/boltz/app.py`) look for the alignment at:

```text
/shared/msa_cache/<digest>.a3m
```

`<digest>` is the lowercase hexadecimal SHA-1 of the target protein sequence after it is **uppercased and stripped of leading and trailing whitespace**. Nothing else is hashed: no newlines, no FASTA header, no description. Compute it with:

```bash
digest=$(printf '%s' "$SEQUENCE" | tr '[:lower:]' '[:upper:]' | sha1sum | cut -d' ' -f1)
echo "$digest.a3m"
```

Copy the file into the running agent pod, which mounts the same volume at `/shared`:

```bash
kubectl cp my-target.a3m \
  $namespace/$(kubectl get pod -n $namespace -l app.kubernetes.io/component=agent -o name | cut -d/ -f2):/shared/msa_cache/$digest.a3m
```

The name must match exactly. A file under a different name in `msa_cache` is never found, and the run falls back to the MSA server or to single-sequence mode.

**2. Name the file in the Therapeutic Target Profile.** Put any `.a3m` anywhere on the shared volume and set `target.msa_path` in the Therapeutic Target Profile to its path **relative to `/shared`**. An explicit `msa_path` always wins over the cache. The path is confined to the shared volume and the Boltz cache, so an absolute path outside them is rejected. The agent's `list_shared_assets` tool lists the alignments it can see, with the query-sequence length of each, in exactly the form `msa_path` accepts.

A worked example is in the repository at [`examples/brd4_bd1.a3m`](https://github.com/amd-enterprise-ai/solution-blueprints/blob/main/solution-blueprints/cofolding-agent/examples/brd4_bd1.a3m): copy it to `/shared/brd4_bd1.a3m` and set `msa_path: brd4_bd1.a3m`.

In both cases the alignment must be a real `.a3m`, and its first record must be the query sequence that the alignment was built for. Pair a domain alignment with the domain sequence, not with the full-length protein.

## Exposing the web interface

Port-forwarding is the safest default. To publish the interface instead:

```bash
# A node port
helm template ... --set ui.service.type=NodePort --set ui.service.nodePort=30080

# Or an Ingress
helm template ... \
  --set ui.ingress.enabled=true \
  --set ui.ingress.className=nginx \
  --set ui.ingress.hosts[0].host=cofolding.example.com \
  --set ui.ingress.hosts[0].paths[0].path=/ \
  --set ui.ingress.hosts[0].paths[0].pathType=Prefix

# Or a Gateway API HTTPRoute
helm template ... \
  --set http_route.enabled=true \
  --set http_route.hostname=cofolding.example.com
```

The HTTPRoute option needs a Gateway API gateway. By default, the chart uses a Gateway named `https` in the `envoy-gateway-system` namespace. To use a different gateway, set `http_route.gateway.name` and `http_route.gateway.namespace`. The route sends traffic to the UI Service on port 80 and has long timeouts for the chat WebSocket.

- To make the route answer to a specific external host name, set `http_route.hostname`. The route then matches that host name.
- When you do not set `http_route.hostname`, the route matches a Host that starts with the UI Service name and a dot, for example `aimsb-cofolding-agent-<name>-ui.<gateway-domain>`. A request with any other Host, for example `cofolding.example.com`, does not match the route, and the Gateway returns status 404. To print that URL, see [Option 2: HTTPRoute (Gateway Access)](./DEPLOYMENT.md#option-2-httproute-gateway-access).

**The chat is a WebSocket held open for the length of a design campaign.** Most ingress controllers close an idle connection after 60 seconds, which drops the socket in the middle of a Boltz-2 job. Raise the timeout on the Ingress. For ingress-nginx:

```yaml
ui:
  ingress:
    annotations:
      nginx.ingress.kubernetes.io/proxy-read-timeout: "3600"
      nginx.ingress.kubernetes.io/proxy-send-timeout: "3600"
```

The chart adds no authentication of its own. Anything that reaches the interface can run scoring jobs and read every artifact on the shared volume, so put it behind whatever authentication your cluster already uses before exposing it beyond the namespace.

## Web interface settings

Both settings are optional. Without a token, the gateway accepts every request that passes the origin check.

| Setting | Default | What it does |
|---|---|---|
| `agent.web.allowedOrigins` | empty | Browser origins that may open the chat socket or change data. The rules follow this table. |
| `agent.web.tokenSecretRef` | empty | The name and key of an existing Secret that holds an access token. The gateway then refuses requests without the token. The UI pod adds the token to the requests it forwards. Other pods in the cluster cannot call the agent Service directly. Use only letters and digits in the token. Anyone who reaches the UI still has full access. |

`agent.web.allowedOrigins`:

- The origin check applies to the chat socket and to requests that change data (POST, PATCH, PUT, DELETE).
- A web page always sends an Origin header with these requests. A request without an Origin header does not come from a web page, and the gateway accepts it.
- The gateway accepts an origin when its host name and port are the same as the request's Host. It also accepts an origin from this list.
- The UI pod sends the client's `Host` header to the gateway with its port. Thus a port-forward on a local port and an Ingress that keeps the host name need no entry.
- Use this setting when a proxy in front of the UI changes the host name. Write a comma-separated list of full origins, for example `https://cofolding.example.com`.
- Do not write a default port (80 or 443). A browser does not send it, thus an entry with that port does not match.
- POST, PATCH and PUT requests must have `Content-Type: application/json`. File uploads to `/api/uploads` are the exception. The gateway refuses other types with status 415.

To set a token with `agent.web.tokenSecretRef`:

```bash
kubectl create secret generic cofolding-gateway -n $namespace --from-literal=token="$(openssl rand -hex 16)"
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-cofolding-agent \
  --set agent.web.tokenSecretRef.name=cofolding-gateway \
  --set agent.web.tokenSecretRef.key=token \
  | kubectl apply -f - -n $namespace
```

What the web interface keeps, and where:

- **Conversations** are written to `/logs/web_sessions` on the agent-state volume. They stay in the list after the pod restarts. Make `storage.agentState` large enough for them and for the job directories.
- **Uploaded structures** go to `/shared/uploads/<session>/` on the shared volume. The limit is 20 MiB per file. The agent and the scoring services read them from there. The chart creates the folder at start-up.
- **Structures from the public protein database (RCSB)** are fetched by the agent pod. A cluster can block outbound internet access. Then the fetch returns an error message. The rest of the interface still works. Upload the file instead.
- **Model switching** is off. The interface shows the model that `agent.model` sets. It cannot restart the LLM service.

## Running without the web interface

Set `ui.enabled=false` for a terminal-only deployment. The UI Deployment, the UI Service and the agent Service are not created, and the agent container runs `agent.idleCommand`.

The Deployment is called `aimsb-cofolding-agent-<name>-agent` as long as the release name is 20 characters or less. Kubernetes object names are limited to 63 characters, so with a longer release name the chart truncates the `aimsb-cofolding-agent-<name>` part and keeps the `-agent` suffix. Read the real name back with:

```bash
kubectl get deploy -n $namespace -l app.kubernetes.io/component=agent
```

For an autonomous, non-interactive campaign, run `dd-coscientist` instead:

```bash
kubectl exec -it -n $namespace deploy/aimsb-cofolding-agent-${name}-agent -- dd-coscientist
```

Notes on the first session:

- **The first start is slow.** The Boltz2 AIM downloads its model files and compiles the model at startup. The Boltz-2 pod is `Ready` only after that, so the agent pod is also `Ready` only after that. See [Startup time](#startup-time).
- **Leaving the session does not stop the work.** The container command is `dd-web` (`agent.webCommand`) when the web interface is enabled and `sleep infinity` (`agent.idleCommand`) when it is not. Either way the pod stays up and any reinforcement-learning job keeps running after you detach or close the browser tab. Ask `list_jobs` when you come back.
- **Logs.** Session transcripts are written to `/logs` in the container, on the agent-state volume. Set `logging.level=debug` for more detail from the MCP server.

To watch a scoring service directly:

```bash
kubectl logs -n $namespace deploy/aimsb-cofolding-agent-${name}-posebusters -f
```

The `boltz` pod has two containers. Add `-c aim` or `-c boltz` to select one. See [Logs](#logs).

The other service Deployments and Services follow the same pattern: `-boltz`, `-interaction-profiler`, and, when they are enabled, `-admet` and `-retrodmta`.

## Optional private scorers

The ADMET predictor and the RetroDMTA predictor are **disabled by default**. AMD does not publish images for them, because the trained model weights they carry are not redistributable. To use either service you build the image yourself, with your own licensed weights, and push it to a registry your cluster can pull from.

Every other command in this guide deploys the published chart from the OCI registry. This one does not: you build images, so you need the repository source.

1. Clone the repository and change into the blueprint directory. Every path in the steps below is relative to it:

   ```bash
   git clone https://github.com/amd-enterprise-ai/solution-blueprints.git
   cd solution-blueprints/solution-blueprints/cofolding-agent
   ```

2. Stage the weights into the build context. Provide the archive you received from the model owner:

   ```bash
   ./scripts/prepare-private-models.sh /path/to/dd_agentic_models.zip
   ```

   This creates `models/admet/` and `models/retrodmta/` in the blueprint directory. Both are gitignored.

3. Build the two private images and push them to your own registry:

   ```bash
   export REGISTRY=my-registry.example.com ORG=my-org TAG=1.0.0
   docker compose -f docker/build.private.yaml build
   docker compose -f docker/build.private.yaml push
   ```

4. Enable the services and point them at your images:

   ```bash
   helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-cofolding-agent \
     --set admet.enabled=true \
     --set admet.image=my-registry.example.com/my-org/image-aimsb-cofolding-agent-admet:1.0.0 \
     --set retrodmta.enabled=true \
     --set retrodmta.image=my-registry.example.com/my-org/image-aimsb-cofolding-agent-retrodmta:1.0.0 \
     | kubectl apply -f - -n $namespace
   ```

`admet.image` and `retrodmta.image` are full image references, including registry and tag. There is no default. The values schema rejects `enabled: true` with an empty `image`, so a typo fails at template time instead of leaving a pod in `ImagePullBackOff`.

If your registry needs credentials, create a `docker-registry` secret in the namespace of the deployment before you run the command in step 4. Replace the placeholders with your own values.

```bash
kubectl create secret docker-registry my-registry-secret \
  --docker-server=<REGISTRY> \
  --docker-username=<USERNAME> \
  --docker-password=<ACCESS_TOKEN> \
  -n $namespace
```

Then add this line to the command in step 4. The chart adds the secret to the agent pod, the web UI pod and all scoring pods. It does not add it to the AIM LLM pod. To add a secret to that pod, set `llm.imagePullSecrets` in the same way.

```bash
  --set 'imagePullSecrets[0].name=my-registry-secret' \
```

RetroDMTA also takes two defaults that apply when a Therapeutic Target Profile objective omits them: `retrodmta.method` (default `ensemble`) and `retrodmta.window` (default `latest`).

When either service is enabled, the agent's readiness probe includes it, so the agent pod stays `0/1` until that service answers `GET /health`.
