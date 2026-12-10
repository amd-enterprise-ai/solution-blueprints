<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# Cofolding Agent

An LLM-driven de novo drug design agent that runs on AMD Instinct GPUs: the language model itself, REINVENT4 reinforcement-learning molecule generation, and protein-ligand cofolding. A medicinal chemist states a design objective in plain language, and the agent generates candidate molecules and scores each one against a Boltz-2 cofolding service, PoseBusters pose validation and a protein-ligand interaction profiler. The agent exposes its capabilities as tools over a Model Context Protocol server, so you can watch the optimization run end to end in your own cluster. A web user interface puts a chat beside a 3D structure viewer, and an interactive terminal session does the same work at a command line.

## Components

- AIM LLM:
  - A full, optimized LLM deployment that drives the agent over an OpenAI-compatible endpoint.
  - See the [aimchart-llm chart](../../aimcharts/aimchart-llm/README.md) for its documentation.
- Agent (`agent`):
  - `dd-agent` terminal agent, `dd-web` web gateway, the `dd-mcp` MCP server with 26 tools, and REINVENT4. Runs the reinforcement-learning loop on 1 GPU. Source in [`packages/reinvent4_agent`](packages/reinvent4_agent) and [`packages/reinvent4_mcp`](packages/reinvent4_mcp).
- Web UI (`ui`), on by default:
  - nginx serving the chat and the 3D structure viewer, and proxying the agent gateway. CPU only. Source in [`services/ui`](services/ui).
- Boltz-2 (`boltz`):
  - Protein-ligand cofolding and binding-affinity prediction. The pod has two containers. The `aim` container runs the Boltz2 AIM image on 1 GPU. The `boltz` container is an adapter without a GPU. It keeps the `/score` and `/health` REST interface and calls the AIM once for each molecule. Adapter source in [`services/boltz`](services/boltz). See [Boltz2 AIM image](docs/DEPLOYMENT.md#boltz2-aim-image).
- PoseBusters (`posebusters`):
  - Geometry and chemistry validation of the predicted poses. CPU only. Wrapper in [`services/posebusters`](services/posebusters).
- Interaction profiler (`interactionProfiler`):
  - Typed protein-ligand interaction analysis. CPU only. Source in [`packages/interaction-profiler`](packages/interaction-profiler).
- ADMET predictor (`admet`), optional, off by default:
  - Consensus prediction over seven physicochemical and ADME endpoints. Its model weights are not redistributable, so no public image exists. Source in [`packages/admet-predictor`](packages/admet-predictor).
- RetroDMTA predictor (`retrodmta`), optional, off by default:
  - Per-target, per-time-window potency and ADME prediction. Same weight restriction as ADMET. Source in [`packages/retrodmta-predictor`](packages/retrodmta-predictor).

Every component is its own Deployment. All of them mount one shared volume at `/shared`, which is how the Boltz-2 adapter hands predicted structures to the downstream scorers. The volume is `ReadWriteMany` by default, which a multi-node cluster needs. A single-node cluster can use `ReadWriteOnce`.

## Building the images

The chart pulls five images (`agent`, `boltz`, `posebusters`, `interaction-profiler`, `ui`) from the registry in `images.registry`, tagged with the chart version. Public CI builds them all from `docker/build.yaml`. The `boltz` image is the adapter. The chart also pulls the Boltz2 AIM image from `boltz.aim.image`. CI does not build it. To build them yourself, set the registry variables the compose file needs:

```bash
export REGISTRY=my-registry.example.com ORG=my-org TAG=0.3.3
docker compose -f docker/build.yaml build
```

The two optional private images are not built by CI, because their Dockerfiles bake in model weights that are not redistributable. Stage the weights first, then build from the separate compose file:

```bash
./scripts/prepare-private-models.sh /path/to/models-archive.zip
export REGISTRY=my-registry.example.com ORG=my-org TAG=0.3.3
docker compose -f docker/build.private.yaml build
docker compose -f docker/build.private.yaml push
```

## Deploying

First set the name of your deployment and the namespace.

```bash
name=testing-cofolding
namespace=my-namespace
```

Then run:

```bash
helm dependency build .
helm template $name . \
  | kubectl apply -f - -n $namespace
```

Open the web interface by forwarding a port to the UI Service:

```bash
kubectl port-forward -n $namespace svc/aimsb-cofolding-agent-${name}-ui 8080:80
```

Then open `http://localhost:8080`. Source in [`services/ui`](services/ui).

Or start a terminal session by attaching to the agent pod, which needs the `pods/exec` permission on the namespace:

```bash
kubectl exec -it -n $namespace deploy/aimsb-cofolding-agent-${name}-agent -- dd-agent
```

For deployment options such as an external LLM and API keys, see the [deployment guide](docs/DEPLOYMENT.md). For storage classes, web interface settings and the optional private scorers, see the [advanced deployment options](docs/ADVANCED.md).
