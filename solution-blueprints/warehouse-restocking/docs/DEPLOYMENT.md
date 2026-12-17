<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# Warehouse Restocking Deployment Guide

Solution Blueprints are provided as Helm Charts. The recommended approach to deploy them is to pipe the output of `helm template` to `kubectl apply -f -`.
We don't recommend `helm install`, which by default uses a Secret to keep track of the related resources.
This does not work well with Enterprise clusters that often have limitations on the kinds of resources that
regular users are allowed to create.

> **Helm note**: Built and tested on Helm 3.17 or higher. On Helm v4, if the piped `kubectl apply` is rejected, run `helm pull oci://registry-1.docker.io/amdenterpriseai/aimsb-warehouse-restocking --untar` first and template the local `./aimsb-warehouse-restocking` directory instead.

This blueprint also runs on a single machine without Kubernetes: see [Single machine with Docker Compose](#single-machine-with-docker-compose). To run it from a clone of the repository for development, see [Running from source](./README.md#running-from-source).

## Default Deployment

To deploy the blueprint, run the following command:

```bash
name="my-deployment"
namespace="my-namespace"
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-warehouse-restocking \
  | kubectl apply -f - -n $namespace
```

This deploys the application pod (simulation, UI, agent and vision checks) and an AIM with a vision-language model on AMD Radeon. Add `--set global.platform=instinct` or `--set global.platform=epyc` for AMD Instinct or AMD EPYC.

On Radeon, the application pod requests its own GPU to render the camera images, so the deployment uses two GPUs. Set `--set render.gpu=false` to render on the CPU and use one GPU, at the cost of a simpler, slower live stream. Instinct GPUs cannot render graphics, so on Instinct and EPYC the application always renders on the CPU. With a render GPU the application requests 2 CPU instead of 4 (`render.cpuRequest`); its CPU limit stays the same. If the application cannot open the GPU on your nodes, add the ID of the group that owns `/dev/dri/renderD*` on the host to `render.supplementalGroups`.

## Using an existing deployment or external LLM

By default, the AIM is deployed by the Helm chart. If you already have a compatible AIM deployed, you can use that instead and reuse resources. The model must accept images: the agent and the vision checks use one OpenAI-compatible chat endpoint and send camera images as `image_url` parts.

To use an existing deployment or external LLM, set the value `llm.existingService` to that endpoint. Then, any other values you pass in the `llm` mapping are simply ignored, and your existing service is used instead. You should use the Kubernetes Service name, or if the service is in a different namespace, you can use the long form `<SERVICENAME>.<NAMESPACE>.svc.cluster.local:<SERVICEPORT>`. If needed, you can pass a whole URL.

Full example command:

```bash
name="my-deployment"
namespace="my-namespace"
servicename="aim-llm-my-model-123456"
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-warehouse-restocking \
  --set llm.existingService=$servicename \
  | kubectl apply -f - -n $namespace
```

### API Key and Model Configuration for External LLM

When using an external LLM service, you can configure the following:

- `llm.apiKey` (optional): Bearer token for API authentication
- `llm.model` (optional): Model name on the service. If empty, the first model the service lists is used.

Example command:

```bash
name="my-deployment"
namespace="my-namespace"
api_url="https://llm-api.example.com"
api_key="<YOUR_API_KEY>"
model="<MODEL_NAME>"

helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-warehouse-restocking \
  --set llm.existingService=$api_url \
  --set llm.apiKey=$api_key \
  --set llm.model=$model \
  | kubectl apply -f - -n $namespace
```

### Using Kubernetes Secrets for API Key

For enhanced security, you can store the API key in a Kubernetes secret and reference it:

```bash
name="my-deployment"
namespace="my-namespace"
secretname="my-secretname"
api_url="https://llm-api.example.com"

# Create the secret
kubectl create secret generic $secretname -n $namespace \
  --from-literal=api-key="<YOUR_API_KEY>"

# Deploy with secret reference
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-warehouse-restocking \
  --set llm.existingService=$api_url \
  --set llm.apiKeySecretRef.name=$secretname \
  --set llm.apiKeySecretRef.key=api-key \
  | kubectl apply -f - -n $namespace
```

## Running without a model

With `llm.enabled=false` no AIM is deployed. The simulation, the UI, orders, stock and the socket API work as usual; the agent and the vision checks are off. With `render.gpu=false` the application renders on the CPU too, so this needs no GPU.

```bash
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-warehouse-restocking \
  --set llm.enabled=false \
  --set render.gpu=false \
  | kubectl apply -f - -n $namespace
```

## Simulation settings

`sim.config` takes TOML that overrides the built-in settings: the scene layout (stations, crates, conveyor), the pace of the simulation, the camera stream and the vision checks. For example, to run a spill check every two minutes and draw the order and stock panel on the stream:

```bash
cat > restock.toml <<'EOF'
[web]
panel = true

[perception]
spill_check_interval_s = 120
EOF

helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-warehouse-restocking \
  --set-file sim.config=restock.toml \
  | kubectl apply -f - -n $namespace
```

| Setting | Default | Meaning |
|--|--|--|
| `realtime_factor` | `1.0` | Pace of the simulation; `0` runs as fast as the CPU allows |
| `planning_threads` | `0` | Threads that compute grasp futures; `0` uses the CPUs available to the container, minus one |
| `[scene] start` | `"full"` | Shelf stock at start: `full`, `random` (each crate between empty and full) or `low` (each crate 5-30 % full, ready for a refill) |
| `[scene] bruised_per_crate` | `3` | Bruised fruit per crate on average (dark patches; the physics is the same). Each fruit, at the start and when refilled, is bruised by chance, so crates differ; `0` turns bruised fruit off |
| `[scene] seed` | none | Which fruit are missing at start and the small layout jitter; the same seed gives the same start. `-1` draws a new start every time and logs its seed |
| `[web] camera` | `"demo"` | Camera of the live stream at start (also selectable in the UI) |
| `[web] stream_fps` | `0` | Frames per second of the live stream; `0` is 20 when a GPU renders and 8 on the CPU |
| `[web] jpeg_quality` | `75` | JPEG quality of the live stream; lower it, together with `stream_fps`, to reduce the bandwidth of the stream |
| `[web] stream_effects` | `"auto"` | Shadows and reflections in the live stream: `auto` (only when a GPU renders), `on` or `off` |
| `[web] panel` | `false` | Draw the order and stock panel next to the scene |
| `[agent] max_steps` | `8` | Tool calls the agent may make per request |
| `[perception] quality_check` | `true` | Before picking from a crate, the model marks bruised fruit and the robots leave it (not sold until a refill takes it away) |
| `[perception] quality_recheck_s` | `60` | Simulated seconds before a crate is checked again; a refill resets it |
| `[perception] box_qa` | `true` | Inspect every box before it ships |
| `[perception] spill_check_interval_s` | `0` | Seconds between automatic spill checks; `0` checks only on request |

Each station's robot has a `pick` table that tunes how grasps are chosen, for example
`robot = { kind = "ur5e_2f85", pick = { mode = "planned", predict_k = 6 } }` in a `[[scene.stations]]` entry. See
`PickConfig` in `src/restock/config.py` for every setting.

The physics runs on one CPU core. The camera images are rendered on the GPU on Radeon and on the other CPU cores elsewhere. Depending on the speed of a core, the simulation runs at about real-time pace or somewhat slower; the robots still finish every order.

## Connecting

### Option 1: HTTPRoute (Gateway Access, recommended)

If your cluster has a Gateway API compatible gateway (e.g., Kubernetes Gateway, Istio, etc.), you can enable HTTPRoute creation to route traffic through the gateway. This is the recommended way to open the UI: the gateway carries the live camera stream without slowing the rest of the UI.

**Prerequisites:**

- A Gateway named `https` must exist in the `envoy-gateway-system` namespace (or configure a different gateway).
- The Gateway must be properly configured with listeners.

**Enabling HTTPRoute:**

Use `--set http_route.enabled=true` in the `helm template` command to enable HTTPRoute creation:

```bash
name="my-deployment"
namespace="my-namespace"
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-warehouse-restocking \
  --set http_route.enabled=true \
  | kubectl apply -f - -n $namespace
```

**Obtaining the URL:**

The URL to access the blueprint via HTTPRoute is formed by the service name and the hostname of the gateway. Use this command to produce the URL by querying the hostname from the cluster:

```bash
echo "https://aimsb-warehouse-restocking-$name$(kubectl get gtw -A -o jsonpath='{.items[*].spec.listeners[?(@.name=="https")].hostname}' | tr -d \* | awk '{print $1}')/"
```

The HTTPRoute exposes the UI and its HTTP API, which can place orders and run the agent; it has no authentication of its own. Enable it only behind a gateway that restricts access.

### Option 2: Port Forwarding

If your cluster has no gateway, port-forward port 8080 to connect to the UI. The UI will then be available at <http://localhost:8080>.

```bash
kubectl port-forward services/aimsb-warehouse-restocking-$name 8080:80 -n $namespace
```

> **Port-forward note**: The live scene is a continuous video stream of up to about 1 MB/s. `kubectl port-forward` carries all of the UI's traffic through the Kubernetes API server, and on a remote cluster the stream can fill that connection: the UI stops updating and shows "disconnected", the agent seems slow, and the port-forward may exit with `lost connection to pod`. Use the [HTTPRoute](#option-1-httproute-gateway-access-recommended) instead, or lower the frame rate and quality of the stream with [`sim.config`](#simulation-settings):
>
> ```toml
> [web]
> stream_fps = 5
> jpeg_quality = 60
> ```
>
> This only changes the live view in the browser; the vision checks render their own images. If the port-forward exits, run the command again.

### Connecting an external orchestrator

Store systems, scripts or other agents can drive the line over the JSON socket API: TCP port 5555, one JSON object per line. Port-forward the port:

```bash
kubectl port-forward services/aimsb-warehouse-restocking-$name 5555:5555 -n $namespace
```

Then send commands and read the replies and events:

```bash
(printf '%s\n' '{"cmd": "restock", "request_id": "PO-1001", "items": {"orange": 3, "apple": 2}}'; sleep 60) \
  | nc localhost 5555   # prints the reply and the order's events for a minute
```

| Direction | Message |
|---|---|
| client → sim | `{"cmd": "restock", "request_id": "PO-1001", "items": {"orange": 3}}` (`"allow_partial": false` rejects the order if anything is missing), `{"cmd": "refill", "item": "apple", "count": 4}` (both optional), `{"cmd": "status"}`, `{"cmd": "ping"}` |
| sim → client (reply) | `ack` (with `will_ship`, and `shortage` if stock is short), `rejected`, `error`, `status`, `pong` |
| sim → all clients (event, `"event": true`) | `accepted`, `rejected`, `started`, `box_called`, `box_arrived`, `item_packed`, `item_short`, `skill_retry`, `box_released`, `dispatched`, `box_exited`, `completed` (`status`: `complete` or `partial`), `failed`, `item_lost`, `stock_refilled`; with a model also `crate_check`, `box_inspected` and `spill_check` |

On connect the server sends `{"type": "hello", "protocol": 2, "items": ["apple", "kiwi", "orange", "pear"]}`. An order holds at most 12 items (one box). The stock is checked and reserved when the order arrives; if some items are missing, the order ships what is there and `completed` reports `"status": "partial"` with a `shortage`.

## Single machine with Docker Compose

On a single Linux machine, for example an AMD Radeon or Instinct workstation, run the blueprint with [Docker Compose](https://docs.docker.com/compose/). Download [`compose.yaml`](https://github.com/amd-enterprise-ai/solution-blueprints/blob/main/solution-blueprints/warehouse-restocking/compose.yaml) from this blueprint, then start it from the same folder:

```bash
docker compose --profile aim up -d
```

This starts the application and an AIM on the machine's AMD Radeon GPU. Open <http://localhost:8080>. The socket API listens on port 5555 and the AIM on port 8000. The model is downloaded on the first start and kept in the `aim-cache` volume. The web UI, the HTTP and socket APIs and the AIM have no authentication, so `compose.yaml` publishes their ports on `127.0.0.1` only: anyone who reaches them can place orders, refill stock and run the agent. To use them from other machines, put an authenticating proxy in front, or use an SSH tunnel (`ssh -L 8080:localhost:8080 <host>`).

To use an existing OpenAI-compatible vision-language model instead of a local AIM, or to run without a model:

```bash
LLM_BASE_URL=http://my-vlm-host:8000/v1 docker compose up -d   # LLM_MODEL and LLM_API_KEY are optional
LLM_BASE_URL= docker compose up -d                             # simulation and UI only
```

`AIM_IMAGE` selects another AIM image, for example `docker.io/amdenterpriseai/aim-mistralai-mistral-small-3-2-24b-instruct-2506:0.11.1` on AMD Instinct. The application renders the camera images on the CPU; on a Radeon machine, uncomment the `devices` and `group_add` lines of the `app` service in `compose.yaml` to render them on the GPU as well. Stop everything with `docker compose --profile aim down`.

## Clean Up

When you are finished, remove the deployed resources:

```bash
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-warehouse-restocking \
  | kubectl delete -f - -n $namespace
```
