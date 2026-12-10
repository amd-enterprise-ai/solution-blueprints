<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# Cofolding Agent

## Overview

![Cofolding Agent UI](./cofolding-agent-ui.png)

An LLM-driven de novo drug design agent that runs on AMD Instinct GPUs: the language model itself, REINVENT4 reinforcement-learning molecule generation, and protein-ligand cofolding. A medicinal chemist states a design objective in plain language, and the agent generates candidate molecules and scores each one against a Boltz-2 cofolding service, PoseBusters pose validation and a protein-ligand interaction profiler. The agent exposes its capabilities as tools over a Model Context Protocol (MCP) server, so you can watch the optimization run end to end in your own cluster.

A design objective is captured as a Therapeutic Target Profile (TTP): a versioned JSON document that lists the properties a molecule must satisfy and how much each one counts. The agent turns a TTP into a REINVENT4 scoring configuration, starts a reinforcement-learning run, and reports the best candidates. Fast RDKit descriptors, such as QED, molecular weight, LogP and hydrogen-bond counts, are computed in the agent itself. The expensive, structure-based scores come from the separate services, which the MCP server calls over HTTP.

The agent can also run as **two collaborating agents**. A Driver does the work with the full set of 26 MCP tools. An independent Reviewer, with a fresh context and a filtered list of 10 read-only tools, vets what the Driver produced. The Reviewer cannot change any state: its tool list is filtered before it reaches the LLM, so it cannot create a Therapeutic Target Profile or start a run. Multi-agent mode is on by default (`agent.multiAgent`).

**There are two ways to work with the agent.** A **web user interface** gives you a chat beside a 3D structure viewer, and is on by default (`ui.enabled`). A **terminal session**, attached to the agent pod with `kubectl exec`, does the same work at a command line and stays available whether or not the web interface is deployed. See [Connect to UI](#connect-to-ui).

AMD Solution Blueprints are packaged as [Helm charts](https://helm.sh/) for deployment on a Kubernetes cluster. For development or further exploration, the source code is public and available in the [Solution Blueprints GitHub repository](https://github.com/amd-enterprise-ai/solution-blueprints/tree/main/solution-blueprints/cofolding-agent).

## Architecture

<picture>
  <source media="(prefers-color-scheme: light)" srcset="architecture-diagram-light-scheme.png">
  <source media="(prefers-color-scheme: dark)" srcset="architecture-diagram-dark-scheme.png">
  <img alt="The Cofolding Agent runs in one Kubernetes namespace. An AIM LLM serves an OpenAI-compatible endpoint to the agent pod, which holds the agent, REINVENT4 and the dd-mcp MCP server. A browser reaches the agent through the UI pod, which serves the chat and structure viewer and proxies the agent gateway; a terminal reaches the same agent with kubectl exec. The MCP server calls five scoring services over HTTP: Boltz-2, PoseBusters, the interaction profiler, and the optional ADMET and RetroDMTA predictors. Every component reads and writes one 200 GiB shared volume at /shared." src="architecture-diagram-light-scheme.png">
</picture>

> The diagram images still show the terminal-only topology and do not yet include the UI pod. The alt text above and the component table describe the current shape.

Each component is its own Kubernetes Deployment, so each one is scheduled, restarted and scaled on its own. The agent holds the LLM conversation and the reinforcement-learning loop. Each scoring service exposes the same `GET /health` and `POST /score` REST interface on port 80. All of them mount one shared volume at `/shared` (`ReadWriteMany` by default), which is how a structure written by the Boltz-2 adapter reaches PoseBusters and the interaction profiler.

| Component | Role |
|-----------|------|
| Agent (`dd-agent`, `dd-web`, `dd-mcp`, REINVENT4) | The agent itself, MCP server with 26 tools, and reinforcement-learning molecule generation. 1 GPU. Serves the web gateway when `ui.enabled` is true; otherwise it has no Service and no HTTP port. |
| Web UI (optional, on by default) | nginx serving the chat and 3D structure viewer, and proxying the agent gateway. CPU only. |
| Boltz-2 | Protein-ligand cofolding and binding-affinity prediction. One pod with two containers: the Boltz2 AIM image (`aim`, 1 GPU) and a small adapter (`boltz`, no GPU) that serves `/score` and `/health`. |
| PoseBusters | Geometry and chemistry validation of the predicted ligand poses. CPU only. |
| Interaction profiler | Typed protein-ligand interaction analysis: hydrogen bonds, hydrophobic contacts, pi-stacking, ionic, halogen and metal contacts. CPU only. |
| ADMET predictor (optional, off by default) | Consensus prediction over seven physicochemical and ADME endpoints. CPU only. |
| RetroDMTA predictor (optional, off by default) | Per-target, per-time-window potency and ADME prediction. CPU only. |
| AIM LLM | Inference backend that drives the agent. Default: Gemma 4 31B IT. 1 GPU. |

### Key Features

- **Plain-language drug design.** State an objective in the chat or in a terminal session. The agent builds the Therapeutic Target Profile, runs the optimization, and reports and explains the top candidates.
- **See what was designed, and when.** The web interface keeps every result next to the question that produced it. One prompt can return four kinds of data: the agent's answer as text, the cofolded protein-ligand complex in a 3D viewer, each ligand as a 2D structure drawn from its SMILES, and the predictions for every molecule in a sortable table. Light and dark themes are both supported.
- **Keep and extend your work.** The web interface saves every conversation and lists them. You can reopen one with its full history. You can also stop a long turn and upload your own structure file. You can fetch an entry from the public protein database (RCSB). You can open the results of an optimization job. You can see the state of the cofolding service. See [Web interface settings](./ADVANCED.md#web-interface-settings).
- **Usable on a phone.** The layout is mobile first. On a small screen the conversation fills the screen and the structure viewer opens over it; on a wide screen the two sit side by side. Controls grow to a comfortable size on any touch device, tablets included.
- **Structure-based scoring in the loop.** Boltz-2 cofolds every generated molecule against the target, PoseBusters checks that the pose is physically valid, and the interaction profiler counts the real protein-ligand contacts. These scores feed straight back into the reinforcement-learning reward.
- **Two-agent review.** An independent read-only Reviewer with its own context gates the Driver's candidates. The read-only guarantee is structural, not only prompted.
- **26 MCP tools.** Scoring, reinforcement-learning job control, transfer learning, Therapeutic Target Profile management, UniProt target lookup and PubChem compound lookup, all callable by the LLM.
- **Automatic MSA caching.** The first cofolding call for a target sequence builds the multiple sequence alignment once and writes it to `/shared/msa_cache`. Every later reinforcement-learning step reads that file.
- **Runs entirely in your cluster.** Sequences, structures and candidate molecules stay on your own persistent volumes.

## Getting Started

This is a quick start guide on how to deploy the blueprint. For advanced options, such as reusing an existing AIM, supplying an API key, or overriding storage classes, see [Deploying Solution Blueprints with Helm](https://enterprise-ai.docs.amd.com/en/latest/solution-blueprints/deployment.html) or explore the [deployment guide](./DEPLOYMENT.md) and the [advanced deployment options](./ADVANCED.md).

### Prerequisites

#### System Requirements

This blueprint can be deployed on **AMD Instinct**. The blueprint requires the following cluster resources by default:

| Resource | Default Configuration |
|--|--|
| GPUs | 3 (agent 1, Boltz2 AIM 1, AIM LLM 1) |
| CPUs | 17.7 CPU cores requested, 28 CPU cores at the limit |
| RAM | 163 GiB requested, 271 GiB at the limit |
| Storage | 470 GiB in total: a 200 GiB shared volume (`ReadWriteMany` by default), 100 GiB agent state, 50 GiB Boltz2 AIM model cache, and a 120 GiB ephemeral volume for the AIM LLM |

The AIM LLM ephemeral volume holds the Gemma 4 31B IT weights and the runtime caches the AIM image writes beside them. It is an ephemeral volume, so the cluster claims and releases it with the LLM pod, but the storage class still has to be able to satisfy 120 GiB.

Each optional service adds 1 CPU core and 2 GiB of RAM when it is enabled, and 4 CPU cores and 8 GiB at the limit.

To deploy to the Kubernetes cluster, ensure the following prerequisites are met:

- [kubectl](https://kubernetes.io/docs/tasks/tools/): Installed and configured to communicate with the cluster
- [Helm](https://helm.sh/docs/intro/install/) 3.17 or higher: Installed on your local machine
- **A storage class for the volumes.** The chart uses the default StorageClass of the cluster. The shared volume is `ReadWriteMany`, which a multi-node cluster needs. On a single-node cluster, you can use `ReadWriteOnce` instead. See [Storage](./DEPLOYMENT.md#storage).
- **The `pods/exec` permission on the namespace**, if you want terminal sessions. The web interface does not need it, but `kubectl exec` does, and so does every troubleshooting step in this guide.

### Deployment

For more options, explore the [deployment guide](./DEPLOYMENT.md) and the [advanced deployment options](./ADVANCED.md). Solution Blueprints are packaged as OCI-compliant Helm charts in the Docker Hub registry and can be deployed to a Kubernetes cluster with a single command. Define the `name` (deployment name) and the `namespace` (Kubernetes namespace), then pipe the output of `helm template` to `kubectl apply -f -`.

Note: You can create a namespace using `kubectl create namespace <my-namespace>`.

```bash
name="my-deployment"
namespace="my-namespace"
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-cofolding-agent \
  | kubectl apply -f - -n $namespace
```

### Verify Deployment

To check the status of the deployment, run:

```bash
kubectl get pods -n $namespace
```

Wait until all pods report `Running` and `Ready`. The AIM LLM pod and the Boltz-2 pod take the longest to start, because they download and load their models.

The agent pod becomes `Ready` only after every enabled scoring service answers `GET /health`. If the agent stays at `0/1`, look at which service it cannot reach:

```bash
kubectl describe pod -n $namespace -l app.kubernetes.io/component=agent
```

**The Boltz2 AIM downloads its model files at startup, not at the first call.** The Boltz-2 pod is `Ready` only after the AIM has downloaded about 8 GB of model files into the `boltz-cache` volume and compiled the model. A cold start took between about 7 and 20 minutes in our tests, depending on the network. A start with a filled cache takes about 4 minutes. The agent pod waits for the Boltz-2 pod. This is normal, and the deployment has not hung. The download needs outbound internet access, so the blueprint as shipped does not work on an air-gapped cluster until that cache volume is filled in advance. The public MSA server is also off by default (`scoring.boltz.useMsaServer`), so supply your own `.a3m` alignment when the cluster has no internet egress. See [Supplying an MSA](./ADVANCED.md#supplying-an-msa) for where the file goes and what it must be called.

### Connect to UI

#### In the browser

The web interface is a `ClusterIP` Service, so forward a local port to it:

```bash
kubectl port-forward -n $namespace svc/aimsb-cofolding-agent-${name}-ui 8080:80
```

Then open `http://localhost:8080`. Ask for a design campaign in plain language; the answers, the cofolded structures, the ligand drawings and the result tables all appear in the conversation.

To publish it instead of forwarding a port, set `ui.service.type` to `NodePort` or `LoadBalancer`, switch on `ui.ingress`, or switch on `http_route` (see [HTTPRoute (Gateway Access)](./DEPLOYMENT.md#option-2-httproute-gateway-access)). See [Exposing the web interface](./ADVANCED.md#exposing-the-web-interface).

#### In a terminal

The terminal agent works whether or not the web interface is deployed, and is the way to script an unattended run:

```bash
kubectl exec -it -n $namespace deploy/aimsb-cofolding-agent-${name}-agent -- dd-agent
```

This opens the interactive agent. Describe the target and the objective in plain language, for example:

```text
You> Design molecules with good drug-likeness that bind BRD4 BD1, and cofold the top candidates.
```

Type `exit` or press Ctrl-D to leave the session. The pod keeps running, and so does any reinforcement-learning job you started. Attach again with the same command to pick the work back up.

For an autonomous, non-interactive run, start `dd-coscientist` instead of `dd-agent`. It drives the same tools without a human in the loop, which is useful for a long campaign:

```bash
kubectl exec -it -n $namespace deploy/aimsb-cofolding-agent-${name}-agent -- dd-coscientist
```

Session transcripts are written to `/logs` in the container, on the persistent agent-state volume.

### Clean Up

> **Warning: this deletes your data.** The command below removes the three PersistentVolumeClaims the chart created — the shared volume, the agent state volume with your Therapeutic Target Profiles, job working directories and logs, and the Boltz-2 model cache — together with everything stored on them. If you want the data to survive, create the claims yourself and point the chart at them with `storage.shared.existingClaim`, `storage.agentState.existingClaim` and `storage.boltzCache.existingClaim`. The chart does not create a claim it does not own, so it cannot delete one either.

When you are finished, remove the deployed resources using the same deployment command, with `kubectl delete` instead of `kubectl apply`:

```bash
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-cofolding-agent \
  | kubectl delete -f - -n $namespace
```

## Unit tests

The suites in `tests/` render this chart's templates and assert on the resulting manifests.
Nothing is deployed and no cluster is needed. They run with the
[helm-unittest](https://github.com/helm-unittest/helm-unittest) plugin:

```bash
helm plugin install https://github.com/helm-unittest/helm-unittest   # once
```

From a clone of this repository, vendor the subcharts first, since `charts/` is gitignored
and the suites assert on subchart templates:

```bash
helm dependency build
helm unittest .
```

The suites also ship inside the published chart, so you can run them against a release you
have pulled. The subcharts are already vendored in the package, so there is no dependency
build step here:

```bash
helm pull oci://registry-1.docker.io/amdenterpriseai/aimsb-cofolding-agent --untar
helm unittest ./aimsb-cofolding-agent
```

That is worth doing if you change `values.yaml` or a template for your own deployment: the
suites pin the service names and derived URLs the components use to reach each other, so
they will tell you if an override has broken one of those contracts.

## Disclaimer

The models and workloads described are intended for research and development use. AMD does not represent them as medical devices or intend them for diagnosis, treatment, or other clinical decision-making unless the applicable developer and regulatory authorities separately authorize such use. GD-258.

## Third-Party Components

To see the full set of software and Python dependencies, explore the repository source and dependency files. The table below lists key components only. For further license information, refer to each component's official documentation. The complete list, with upstream project URLs, is in the [NOTICE](https://github.com/amd-enterprise-ai/solution-blueprints/blob/main/solution-blueprints/cofolding-agent/NOTICE) file.

| Component | License |
|---------|---------|
| [REINVENT4](https://github.com/MolecularAI/REINVENT4) | Apache-2.0 |
| [REINVENT4 prior models](https://zenodo.org/records/15641297) (Zenodo record 15641297) | Apache-2.0 |
| [Boltz / Boltz-2](https://github.com/jwohlwend/boltz) | MIT, for the code and the model weights. Runs in the Boltz2 AIM image. |
| Boltz2 AIM image (`docker.io/amdenterpriseai/aim-instinct-model-mit-boltz2`) | MIT, as stated in the AIM metadata. Pulled at deploy time, not built here. |
| [PoseBusters](https://github.com/maabuu/posebusters) | MIT |
| [RDKit](https://github.com/rdkit/rdkit) | BSD-3-Clause |
| [OpenMM](https://openmm.org/) | MIT and LGPL, per component |
| [PDBFixer](https://github.com/openmm/pdbfixer) | MIT |
| [MDAnalysis](https://www.mdanalysis.org/) | LGPL-3.0-or-later |
| [gemmi](https://github.com/project-gemmi/gemmi) | MPL-2.0 |
| [AccFG](https://github.com/xuanliugit/AccFG) (`accfg`) | MIT |
| [Chemprop](https://github.com/chemprop/chemprop) (optional predictors only) | MIT |
| [XGBoost](https://github.com/dmlc/xgboost) (optional predictors only) | Apache-2.0 |
| [Dimorphite-DL](https://github.com/durrantlab/dimorphite_dl) | Apache-2.0 |
| [PyTorch](https://pytorch.org/) | BSD-3-Clause, with bundled components under other permissive licenses |
| [FastAPI](https://github.com/fastapi/fastapi) | MIT |
| [Uvicorn](https://github.com/Kludex/uvicorn) | BSD-3-Clause |
| [Model Context Protocol Python SDK](https://github.com/modelcontextprotocol/python-sdk) | MIT |
| [ROCm PyTorch base image](https://hub.docker.com/r/rocm/pytorch) (agent image only) | MIT for the ROCm components, plus the licenses of the bundled software |

## Terms of Use

AMD Solution Blueprints are released under the [MIT License](https://opensource.org/license/mit), which governs the parts of the software and materials created by AMD. Third-party Software and Materials used within the Solution Blueprints are governed by their respective licenses.
