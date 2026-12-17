<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# Warehouse Restocking

## Overview

![Warehouse Restocking UI](./warehouse-restocking-blueprint-ui.png)

This Solution Blueprint is a physical AI digital twin of a small fulfilment line. Two simulated robot arms (Universal Robots UR5e with a Robotiq 2F-85 gripper) pick apples, oranges, kiwis and pears from crates and pack each order into its own box on a conveyor. The physics runs in [MuJoCo](https://mujoco.org/): contacts, friction and slipping fruit are simulated, not scripted.

An AMD Inference Microservice (AIM) with a vision-language model adds the AI on top of the robotics:

- An **operations agent** turns plain-language requests ("send the store 3 apples and a kiwi", "check the shelves and refill anything that is low") into orders, stock checks and supplier refills.
- **Vision checks** look at rendered camera images: before the robots pick from a crate, the model spots bruised fruit and the robots leave it; every box is photographed and its contents are counted before it ships; a shelf audit checks every crate for bruised fruit on request; and spilled fruit is spotted on the line.

The browser UI shows the live scene, the agent's steps, orders, stock and every event. External systems can drive the line through a JSON socket API, the same one the UI uses.

AMD Solution Blueprints are packaged as [Helm charts](https://helm.sh/) for deployment on a Kubernetes cluster. This blueprint also runs on a single machine with Docker Compose, or from source. For development or further exploration, the source code is public and available in the [Solution Blueprints GitHub repository](https://github.com/amd-enterprise-ai/solution-blueprints/tree/main/solution-blueprints/warehouse-restocking).

## Architecture

<picture>
  <source media="(prefers-color-scheme: light)" srcset="architecture-diagram-light-scheme.png">
  <source media="(prefers-color-scheme: dark)" srcset="architecture-diagram-dark-scheme.png">
  <img alt="Warehouse Restocking runs a MuJoCo simulation, a web UI, an operations agent and vision checks in one pod, with an AIM vision-language model next to it." src="architecture-diagram-light-scheme.png">
</picture>

- The user asks the operations agent for a delivery or places an order in the UI. The agent checks the stock and calls tools until the request is done; every tool call goes through the same commands an external orchestrator sends over the socket API.
- The orchestrator reserves the stock and sends a box along the conveyor; it stops only at the stations that stock the order's items, where each arm picks and packs its fruit.
- Before an arm picks from a crate, the vision-language model looks at a photo with a number on every fruit and names the bruised ones; the arm leaves those in the crate.
- Before the last station releases the box, the render thread photographs it and the vision-language model counts the fruit, so the UI shows whether the box matches the order before it ships.

| Component | Role |
|-----------|------|
| Simulation | MuJoCo physics, two robot stations, conveyor, crates and boxes; the orchestrator handles orders, stock reservations, partial orders and refills |
| Operations Agent | Turns requests into tool calls (stock, orders, refill, vision checks) with a JSON action loop that works on any OpenAI-compatible endpoint |
| Vision Checks | Crate check for bruised fruit before picking (and for every crate in a shelf audit), box QA before shipping and spill check on rendered camera images; each result is compared with the simulator's ground truth |
| Render Thread | Renders the cameras off-screen from snapshots of the simulation state, so rendering does not slow the physics |
| App Server | HTTP API, server-sent events, the live camera stream (MJPEG) and the web UI |
| Socket API | JSON lines over TCP port 5555 for external orchestrators |
| Web UI | React interface: live scene, agent chat, order form, stock, vision results and event log |
| AIM | Vision-language model, OpenAI-compatible (default: Qwen3-VL 8B Instruct on Radeon, Mistral Small 3.2 24B Instruct on Instinct, Qwen2.5-VL 7B Instruct on EPYC) |

The robots grasp with the simulator's exact fruit positions and a physics-based grasp planner; a vision-language model checks the scene but does not give the millimetre-accurate positions a grasp needs.

### Key Features

- **Physics-based robot cell:** two UR5e arms with Robotiq 2F-85 grippers, crates of 36 fruits, a conveyor with box routing; grasps are planned by simulating them in a copy of the scene
- **Operations agent:** plain-language requests become orders, stock checks and refills; each step is shown in the UI
- **Box QA before shipping:** the vision-language model counts the fruit in every box and flags a mismatch with the order
- **Shelf audit and spill check:** bruised fruit in every crate, set aside until a refill takes it away, and fruit outside the crates, each compared with the simulator
- **Inventory model:** reservations, partial orders, rejections, lost fruit and supplier refills
- **Live view:** a camera stream with selectable cameras and an optional order and stock panel
- **Open integration:** a JSON socket API for external store systems or agents; automatic random orders for unattended demos
- **Three ways to run:** Helm on Kubernetes, Docker Compose on one machine, or from source with `uv`

## Getting Started

This is a quick start guide on how to deploy the blueprint. For advanced options, such as reusing an existing AIM or running on a single machine with Docker Compose, explore the [advanced deployment guide](./DEPLOYMENT.md). To run it from source for development, see [Running from source](#running-from-source).

### Prerequisites

#### System Requirements

This blueprint can be deployed on **AMD Radeon** (default), **AMD Instinct** and **AMD EPYC**. The blueprint requires the following cluster resources by default, depending on the hardware being used:

| Resource | Radeon | Instinct | EPYC |
|--|--|--|--|
| GPUs | 2 | 1 | 0 |
| CPUs | 6 CPU cores | 8 CPU cores | 192 CPU cores |
| RAM | 36 GiB | 68 GiB | 132 GiB |

One GPU (or, on EPYC, most of the CPU and RAM) is for the AIM. The simulation needs 4 GiB of RAM and 4 CPU cores, or 2 when a GPU renders the camera images. On Radeon it gets a second GPU to render them, which gives a smooth live stream with shadows and reflections. Instinct GPUs are built for compute and cannot render graphics, so on Instinct and EPYC the camera images are rendered on the CPU and the live stream is simpler and runs at a lower frame rate.

To deploy to the Kubernetes cluster, ensure the following prerequisites are met:

- [kubectl](https://kubernetes.io/docs/tasks/tools/): Installed and configured to communicate with the cluster
- [Helm](https://helm.sh/docs/intro/install/) 3.17 or higher: Installed on your local machine
- A Kubernetes cluster with a usable StorageClass for the model cache. The default is `mlstorage`.

### Deployment

Solution Blueprints are packaged as OCI-compliant Helm charts in the Docker Hub registry and can be deployed to a Kubernetes cluster with a single command. Define the `name` (deployment name) and the `namespace` (Kubernetes namespace), then pipe the output of `helm template` to `kubectl apply -f -`.

Find the deployment command below. Note: You can create a namespace using `kubectl create namespace <my-namespace>`.

<!-- platform-tabs:start -->

#### AMD Radeon (GPU, default)

```bash
name="my-deployment"
namespace="my-namespace"
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-warehouse-restocking \
  | kubectl apply -f - -n $namespace
```

#### AMD Instinct (GPU)

```bash
name="my-deployment"
namespace="my-namespace"
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-warehouse-restocking \
  --set global.platform=instinct \
  | kubectl apply -f - -n $namespace
```

#### AMD EPYC (CPU)

```bash
name="my-deployment"
namespace="my-namespace"
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-warehouse-restocking \
  --set global.platform=epyc \
  | kubectl apply -f - -n $namespace
```

<!-- platform-tabs:end -->

### Verify Deployment

To check the status of the deployment, run:

```bash
kubectl get pods -n $namespace
```

Wait until all pods report `Running` and `Ready`. The simulation and the UI are ready within a minute; the AIM takes longer the first time, while it downloads the model. Until then the UI shows "model loading" and the agent and vision checks are off.

### Connect to UI

The recommended way to open the UI is through your cluster's gateway: add `--set http_route.enabled=true` to the deployment command and open the URL described in [HTTPRoute](./DEPLOYMENT.md#option-1-httproute-gateway-access-recommended).

If your cluster has no gateway, port-forward to 8080. The UI will then be available at [http://localhost:8080](http://localhost:8080) in your browser.

```bash
kubectl port-forward services/aimsb-warehouse-restocking-${name} 8080:80 -n $namespace
```

> **Port-forward note**: The live scene is a continuous video stream. Over `kubectl port-forward` to a remote cluster it can stall the UI ("disconnected", slow agent) or end the port-forward. Use the HTTPRoute, or lower the stream's frame rate: see [Port Forwarding](./DEPLOYMENT.md#option-2-port-forwarding) in the deployment guide.

In the UI you can:

- Submit natural-language requests in the **Operations agent** card and follow the agent's actions as it manages orders, stock, refills and inspections.
- Select fruit quantities and submit deliveries in the **New order** card.
- Review the AI results for bruised fruit, box contents and spills in **Vision checks**.
- Monitor robot activity and packing progress at each station in **Stations**.
- Track the fruit on shelf, bruised, reserved, available, shipped and lost, and refill crates, in **Stock**.

### Clean Up

When you are finished, remove the deployed resources using the same deployment command, with `kubectl delete` instead of `kubectl apply`:

```bash
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-warehouse-restocking \
  | kubectl delete -f - -n $namespace
```

## Third-Party Components

To see the full set of software and Python dependencies, explore the repository source and dependency files. The table below lists key components only. For further license information, refer to each component's official documentation.

| Component | License |
|---------|---------|
| [MuJoCo](https://github.com/google-deepmind/mujoco) | [Apache-2.0](https://github.com/google-deepmind/mujoco/blob/main/LICENSE) |
| [MuJoCo Menagerie](https://github.com/google-deepmind/mujoco_menagerie) Universal Robots UR5e model | [BSD-3-Clause](https://github.com/google-deepmind/mujoco_menagerie/blob/main/universal_robots_ur5e/LICENSE) |
| [MuJoCo Menagerie](https://github.com/google-deepmind/mujoco_menagerie) Robotiq 2F-85 model | [BSD-2-Clause](https://github.com/google-deepmind/mujoco_menagerie/blob/main/robotiq_2f85/LICENSE) |
| [NumPy](https://numpy.org/) | [BSD-3-Clause](https://github.com/numpy/numpy/blob/main/LICENSE.txt) |
| [Pillow](https://python-pillow.github.io/) | [MIT-CMU](https://github.com/python-pillow/Pillow/blob/main/LICENSE) |
| [aiohttp](https://github.com/aio-libs/aiohttp) | [Apache-2.0](https://github.com/aio-libs/aiohttp/blob/master/LICENSE.txt) |
| [React](https://react.dev/) | [MIT](https://github.com/facebook/react/blob/main/LICENSE) |
| [Mesa](https://www.mesa3d.org/) | [MIT](https://docs.mesa3d.org/license.html) |
| [Mistral Small 3.2 24B Instruct](https://huggingface.co/mistralai/Mistral-Small-3.2-24B-Instruct-2506) | [Apache-2.0](https://huggingface.co/mistralai/Mistral-Small-3.2-24B-Instruct-2506) |
| [Qwen3-VL 8B Instruct](https://huggingface.co/Qwen/Qwen3-VL-8B-Instruct) | [Apache-2.0](https://huggingface.co/Qwen/Qwen3-VL-8B-Instruct) |
| [Qwen2.5-VL 7B Instruct](https://huggingface.co/Qwen/Qwen2.5-VL-7B-Instruct) | [Apache-2.0](https://huggingface.co/Qwen/Qwen2.5-VL-7B-Instruct) |

## Running from source

For development, run the simulation from a clone of this repository with [uv](https://docs.astral.sh/uv/) (it installs Python 3.12 and the pinned packages) and build the UI once with [Node.js](https://nodejs.org/):

```bash
cd solution-blueprints/warehouse-restocking
(cd frontend && npm ci && npm run build)
uv sync
LLM_BASE_URL=http://my-vlm-host:8000/v1 uv run restock-sim
```

Open <http://localhost:8080>. Leave out `LLM_BASE_URL` to run without a model. Useful options:

- `--viewer` opens the interactive MuJoCo viewer (needs a desktop session).
- `--config configs/demo.toml` uses the scripted-demo layout; `uv run python examples/demo_script.py` then plays a complete, partial and rejected order and a refill.
- `--fast` runs the physics as fast as the CPU allows.
- `uv run python examples/orchestrator_client.py` shows the store side of the socket API in a few lines of Python.
- `cd frontend && npm run dev` serves the UI with hot reload on port 5173, forwarding the API to the running simulation.

On a headless machine, set `MUJOCO_GL=egl` (or `MUJOCO_GL=osmesa`) for the off-screen rendering.

[ARCHITECTURE.md](https://github.com/amd-enterprise-ai/solution-blueprints/blob/main/solution-blueprints/warehouse-restocking/ARCHITECTURE.md) in the blueprint's source folder describes the simulation's layers and where to plug in other robots, learned policies or motion planners.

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
helm pull oci://registry-1.docker.io/amdenterpriseai/aimsb-warehouse-restocking --untar
helm unittest ./aimsb-warehouse-restocking
```

That is worth doing if you change `values.yaml` or a template for your own deployment: the
suites pin the service names and derived URLs the components use to reach each other, so
they will tell you if an override has broken one of those contracts.

## Terms of Use

AMD Solution Blueprints are released under the [MIT License](https://opensource.org/license/mit), which governs the parts of the software and materials created by AMD. Third-party Software and Materials used within the Solution Blueprints are governed by their respective licenses.
