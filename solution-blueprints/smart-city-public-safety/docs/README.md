<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# Smart City Public Safety

## Overview

On-premises GenAI for real-time crowd intelligence and incident reporting in city operations centers, on AMD Instinct and AMD Radeon GPUs (ROCm), deployed on Kubernetes via Helm.

City operations centers monitor large CCTV networks. This blueprint processes the camera feeds on the GPU, grades crowding in each zone, and uses a multi-agent layer to produce policy-grounded incident reports covering what happened, where, how severe it is, and the recommended next steps. By default, video analytics, retrieval and the LLM all run in your cluster.

## Architecture

<picture>
  <source media="(prefers-color-scheme: light)" srcset="architecture-diagram-light-scheme.png">
  <source media="(prefers-color-scheme: dark)" srcset="architecture-diagram-dark-scheme.png">
  <img alt="Smart City Public Safety architecture: RTSP cameras publish to MediaMTX; the video pipeline decodes the streams with GStreamer, runs OmDet-Turbo and DM-Count on AMD GPUs through MIGraphX, and republishes annotated streams that the React dashboard plays over HLS or WebRTC; the FastAPI service grades each zone, raises alerts and feeds the dashboard; an Orchestrator with two AMD GAIA agents (Investigator over TimescaleDB, SOP Advisor over Milvus RAG) and an LLM produces incident reports rendered to PDF." src="architecture-diagram-light-scheme.png">
</picture>

| Component | Role |
|-----------|------|
| Video pipeline | GStreamer decode, OmDet-Turbo and DM-Count on ONNX Runtime with MIGraphX, GStreamer encode of the annotated streams with OpenH264 |
| MediaMTX | RTSP ingest and WebRTC/WHEP + HLS republishing of annotated streams |
| Report LLM | AMD Inference Microservice (AIM) on ROCm |
| Embeddings | `bge-small-en-v1.5` served by Text Embeddings Inference (TEI), CPU |
| Report agents | Orchestrator running two AMD GAIA agents: Investigator (TimescaleDB) and SOP Advisor (Milvus RAG) |
| TimescaleDB | Crowd counts, alerts and recurring patterns |
| Milvus (+ etcd, RustFS) | Policy/SOP embeddings for RAG |
| API / UI | FastAPI backend and React + TypeScript dashboard behind an nginx gateway |
| Telemetry | Prometheus, with optional node and AMD GPU metrics exporters |

Cameras reach the pipeline as RTSP streams through MediaMTX. The pipeline decodes each stream, runs the detector on one of its two GPUs and the density model on the other, and publishes an annotated stream back to MediaMTX, which the dashboard plays over HLS. It writes every stream's counts to a volume it shares with the API, and the API grades the zones, stores counts and alerts in TimescaleDB and serves both to the dashboard. The third GPU serves the report LLM. `gpu.detectorId` and `gpu.dmcountId` are positions within the pipeline pod's own GPU allocation, not host GPU numbers.

### Key Features

- **GPU-accelerated video intelligence.** OmDet-Turbo person and vehicle detection and DM-Count crowd-density estimation on ROCm through MIGraphX, across 50 RTSP streams by default (`streams.count`). A camera's person count is the larger of the people detected and the DM-Count estimate: detection misses people in dense crowds, and the density model misses them in sparse scenes.
- **Real-time alerting.** A zone turns `CRITICAL` when its person count stays at or above its `threshold_critical` for 3 seconds, and returns to `SAFE` once the count stays below 80% of that threshold for 3 seconds, so a count hovering at the threshold does not flap. Alerts for the same zone are at least 60 seconds apart. CRITICAL zones pulse on the map, and hovering a camera shows its live annotated view beside its DM-Count density map. A stream that is not live shows its status (`Starting`, `Stale` or `Offline`) in place of video and counts.
- **Demo cameras included.** A publisher loops the demo videos built into its image into MediaMTX as `cam1` to `camN`, where `N` is `streams.count`, and the pipeline reads them from there like any RTSP camera. Camera names, map positions and per-camera `threshold_critical` values come from `smart_city/config/streams_metadata.yaml`, which is built into the API image; streams beyond the entries in that file get generated names and positions.
- **Agentic incident reports.** An Orchestrator runs two AMD GAIA agents, an Investigator that gathers evidence from TimescaleDB and an SOP Advisor that retrieves policy excerpts from Milvus, and assembles their findings into an incident report that cites the matched policies, rendered to PDF.
- **On-premises LLM serving on ROCm.** An AMD Inference Microservice (AIM) that selects its serving profile for the GPU it runs on.
- **City-scale dashboard.** Live city map, annotated camera tiles and a rolling 30-day analytics view, plus GPU and host telemetry when the optional exporters are deployed.

## Getting Started

This is a quick start guide on how to deploy the blueprint. For advanced options, such as reusing an existing AIM, supplying an API key from a Secret, or exposing the UI through a gateway, see [Deploying Solution Blueprints with Helm](https://enterprise-ai.docs.amd.com/en/latest/solution-blueprints/deployment.html) or explore the [advanced deployment guide](./DEPLOYMENT.md).

### Prerequisites

#### System Requirements

This blueprint can be deployed on **AMD Instinct** (default) and **AMD Radeon**. The blueprint requires the following cluster resources by default, depending on the hardware being used:

| Resource | Instinct | Radeon |
|--|--|--|
| GPUs | 3 | 3 |
| CPUs | 31 CPU cores | 31 CPU cores |
| RAM | 110 GiB | 78 GiB |

These are the scheduling requests. The video pipeline may use up to 96 CPU cores: video encoding (and decoding, on Instinct) runs on the CPU and sets how many streams keep up, so lower `streams.count` where those cores are not available. With the defaults, the 50 streams used about 42 cores on an Instinct MI350X node with EPYC 9575F processors, and about 22 on a Radeon AI PRO R9700S node with EPYC 9375F processors, where the GPU decodes the video.

The cluster also needs:

- The AMD GPU device plugin on the GPU nodes, with an amdgpu driver that supports ROCm 7.x (the images bundle the ROCm user-space libraries). Instinct means gfx942 or gfx950; Radeon means the AMD Radeon AI PRO R9700S (gfx1201).
- A StorageClass supporting **ReadWriteMany**, because the pipeline and the API share the stats file across pods. A cluster without one, such as a single node with `local-path` storage, can use `pipeline.statsPersistence.accessMode=ReadWriteOnce`; see [Storage](DEPLOYMENT.md#storage).
- About 78 GiB of PersistentVolumeClaims (TimescaleDB, Milvus and RustFS 20 GiB each, Prometheus 10 GiB, etcd 5 GiB, the pipeline's 2 GiB compile cache and the 1 GiB stats volume), plus up to 200 GiB of node ephemeral storage for the LLM's model cache.
- Outbound internet access whenever the embedding server or the LLM starts: the embedding server downloads `BAAI/bge-small-en-v1.5` and the LLM downloads its weights from Hugging Face, and neither keeps them across a new pod. The browser loads the dashboard's base map from The National Map of the U.S. Geological Survey, which is detailed for the United States only; the frontend image takes another tile source as the build argument `VITE_MAP_TILE_URL`.
- Nothing beyond a regular namespace: the default deployment runs at the baseline Pod Security level and creates no cluster-scoped objects. The dashboard's GPU, CPU and memory graphs are optional and need more; see [GPU and host telemetry](DEPLOYMENT.md#gpu-and-host-telemetry-optional).
- GPU nodes that accept pods without tolerations; the chart sets no tolerations or node selectors.

To deploy to the Kubernetes cluster, ensure the following prerequisites are met:

- [kubectl](https://kubernetes.io/docs/tasks/tools/): Installed and configured to communicate with the cluster
- [Helm](https://helm.sh/docs/intro/install/) 3.17 or later: Installed on your local machine. With Helm 4, see the Helm note at the top of [DEPLOYMENT.md](DEPLOYMENT.md).

### Deployment

Solution Blueprints are packaged as OCI-compliant Helm charts in the Docker Hub registry. Define the `name` (deployment name) and the `namespace` (Kubernetes namespace), create the credentials Secret, then pipe the output of `helm template` to `kubectl apply -f -`.

The chart ships no credentials. Create the Secret it reads them from before deploying; hex values keep the database password safe to embed in the connection URL:

```bash
name="my-deployment"
namespace="my-namespace"
kubectl create namespace $namespace
kubectl create secret generic smart-city-credentials -n $namespace \
  --from-literal=postgres-password="$(openssl rand -hex 24)" \
  --from-literal=rustfs-access-key="$(openssl rand -hex 10)" \
  --from-literal=rustfs-secret-key="$(openssl rand -hex 24)" \
  --from-literal=hls-cdn-secret="$(openssl rand -hex 24)"
```

TimescaleDB takes its password only when its volume is first initialized, so keep this Secret for the life of the deployment; recreating it with new values locks the API out of an existing database. To use a different Secret name, pass `--set credentials.existingSecret=<name>`.

Then deploy with the command for your hardware:

<!-- platform-tabs:start -->

#### AMD Instinct (GPU, default)

```bash
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-smart-city-public-safety \
  | kubectl apply -f - -n $namespace
```

#### AMD Radeon (GPU)

```bash
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-smart-city-public-safety \
  --set global.platform=radeon \
  | kubectl apply -f - -n $namespace
```

<!-- platform-tabs:end -->

### Verify Deployment

```bash
kubectl get pods -n $namespace
```

Wait until every pod reports `Running` and `Ready`, apart from the simulator Job's pod, which ends in `Completed`. First start takes several minutes while the LLM loads its weights and the pipeline compiles its two vision models for MIGraphX; the dashboard's camera tiles show `Starting` until the pipeline delivers video. The compiled models are kept on a volume, so later starts of the pipeline skip the compile.

### Connect to UI

Port-forward the gateway, which also proxies the API, the video streams and Prometheus. The UI is then available at [http://localhost:5173](http://localhost:5173).

```bash
kubectl port-forward services/aimsb-smart-city-public-safety-${name} 5173:80 -n $namespace
```

Object names are cut to 48 characters, so this command assumes `name` is 17 characters or fewer; with a longer name, find the Service with `kubectl get services -n $namespace`.

Each camera tile on screen is a continuous video download of about 0.8 Mbit/s. If tiles play for a few seconds and then freeze, the connection between the browser and the cluster is carrying less than the tiles need: lower `pipeline.outputScale`, and for viewers far from the cluster use the [HTTPRoute](DEPLOYMENT.md#option-2-httproute-gateway-access). The API describes its endpoints at `/api/docs`.

### Clean Up

```bash
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-smart-city-public-safety \
  | kubectl delete -f - -n $namespace --ignore-not-found
kubectl delete secret smart-city-credentials -n $namespace
```

See [DEPLOYMENT.md](DEPLOYMENT.md) for the prerequisites in detail, the default AIM images, using an existing LLM, custom images and HTTPRoute exposure.

## Disclaimer

This blueprint is a reference implementation for demonstration and development. Its alerts and AI-generated reports are not validated for operational public-safety use and must not be the sole basis for safety or enforcement decisions. Anyone deploying it is responsible for complying with the laws that apply to video surveillance and personal data.

## Third-Party Components

To see the full set of software and Python dependencies, explore the repository source and dependency files. The table below lists key components only. For further license information, refer to each component's official documentation.

| Component | License |
|---------|---------|
| [AMD Smart City reference demo](https://github.com/metrum-ai/amd-radeon-smart-city) (the application this blueprint packages for Kubernetes) | [MIT](https://github.com/metrum-ai/amd-radeon-smart-city/blob/main/LICENSE.txt) |
| [Demo videos](https://github.com/metrum-ai/amd-radeon-smart-city/tree/5ab572ba6233b6cee41cb36b676ad42e9ab02ecc/videos) (the 20 AI-generated clips the publisher loops as camera feeds, downloaded from the AMD Smart City reference demo when the publisher image is built) | [MIT](https://github.com/metrum-ai/amd-radeon-smart-city/blob/5ab572ba6233b6cee41cb36b676ad42e9ab02ecc/LICENSE.txt), the license of that repository |
| [OmDet-Turbo](https://huggingface.co/omlab/omdet-turbo-swin-tiny-hf) (detection model, exported to ONNX at image build time) | [Apache-2.0](https://github.com/om-ai-lab/OmDet/blob/main/LICENSE) |
| [Hugging Face Transformers](https://github.com/huggingface/transformers) and [timm](https://github.com/huggingface/pytorch-image-models) (detection model export) | [Apache-2.0](https://github.com/huggingface/transformers/blob/main/LICENSE) and [Apache-2.0](https://github.com/huggingface/pytorch-image-models/blob/main/LICENSE) |
| [DM-Count](https://github.com/cvlab-stonybrook/DM-Count) (crowd-density model; ONNX conversion from the AMD Smart City reference demo) | [MIT](https://github.com/cvlab-stonybrook/DM-Count/blob/master/LICENSE) |
| [ONNX Runtime](https://github.com/microsoft/onnxruntime) (inference runtime, MIGraphX execution provider) | [MIT](https://github.com/microsoft/onnxruntime/blob/main/LICENSE) |
| [MIGraphX](https://github.com/ROCm/AMDMIGraphX) (graph compiler for both vision models) | [MIT](https://github.com/ROCm/AMDMIGraphX/blob/develop/LICENSE) |
| [AMD GAIA](https://github.com/amd/gaia) (agent framework) | [MIT](https://github.com/amd/gaia/blob/main/LICENSE.md) |
| [Qwen3-32B](https://huggingface.co/Qwen/Qwen3-32B) and [Qwen3-VL-8B-Instruct](https://huggingface.co/Qwen/Qwen3-VL-8B-Instruct) (report LLMs in the default Instinct and Radeon AIM images) | [Apache-2.0](https://huggingface.co/Qwen/Qwen3-32B/blob/main/LICENSE) |
| [GStreamer](https://gstreamer.freedesktop.org/) (RTSP ingest and publishing in the pipeline and the publisher, from Ubuntu's packages) | [LGPL-2.1-or-later](https://gstreamer.freedesktop.org/documentation/frequently-asked-questions/licensing.html) |
| [OpenH264](https://github.com/cisco/openh264) (H.264 decoder and encoder, used through GStreamer) | [BSD-2-Clause](https://github.com/cisco/openh264/blob/master/LICENSE) |
| [MediaMTX](https://github.com/bluenviron/mediamtx) (RTSP/WebRTC/HLS server) | [MIT](https://github.com/bluenviron/mediamtx/blob/main/LICENSE) |
| [TimescaleDB](https://github.com/timescale/timescaledb) (time-series store, Apache-2.0 edition) | [Apache-2.0](https://github.com/timescale/timescaledb/blob/main/LICENSE-APACHE) |
| [Milvus](https://github.com/milvus-io/milvus) (vector store) | [Apache-2.0](https://github.com/milvus-io/milvus/blob/master/LICENSE) |
| [etcd](https://github.com/etcd-io/etcd) (Milvus metadata) | [Apache-2.0](https://github.com/etcd-io/etcd/blob/main/LICENSE) |
| [RustFS](https://github.com/rustfs/rustfs) (Milvus object storage) | [Apache-2.0](https://github.com/rustfs/rustfs/blob/main/LICENSE) |
| [Text Embeddings Inference](https://github.com/huggingface/text-embeddings-inference) (embedding server) | [Apache-2.0](https://github.com/huggingface/text-embeddings-inference/blob/main/LICENSE) |
| [bge-small-en-v1.5](https://huggingface.co/BAAI/bge-small-en-v1.5) (embedding model) | [MIT](https://huggingface.co/BAAI/bge-small-en-v1.5) |
| [WeasyPrint](https://github.com/Kozea/WeasyPrint) (PDF rendering) | [BSD-3-Clause](https://github.com/Kozea/WeasyPrint/blob/main/LICENSE) |
| [Prometheus](https://github.com/prometheus/prometheus) and [node_exporter](https://github.com/prometheus/node_exporter) | [Apache-2.0](https://github.com/prometheus/prometheus/blob/main/LICENSE) |
| [AMD Device Metrics Exporter](https://github.com/ROCm/device-metrics-exporter) (GPU telemetry) | [Apache-2.0](https://github.com/ROCm/device-metrics-exporter/blob/main/LICENSE) |
| [FastAPI](https://github.com/fastapi/fastapi) (API) | [MIT](https://github.com/fastapi/fastapi/blob/master/LICENSE) |
| [React](https://github.com/facebook/react) (dashboard) | [MIT](https://github.com/facebook/react/blob/main/LICENSE) |
| [Leaflet](https://github.com/Leaflet/Leaflet) (dashboard map) | [BSD-2-Clause](https://github.com/Leaflet/Leaflet/blob/main/LICENSE) |
| [hls.js](https://github.com/video-dev/hls.js) (dashboard video playback) | [Apache-2.0](https://github.com/video-dev/hls.js/blob/master/LICENSE) |
| [USGS The National Map](https://www.usgs.gov/programs/national-geospatial-program/national-map) (dashboard base map, loaded by the browser from `basemap.nationalmap.gov`). Map services and data available from U.S. Geological Survey, National Geospatial Program. | [Public domain](https://www.usgs.gov/faqs/what-are-terms-uselicensing-map-services-and-data-national-map) |
| [nginx](https://nginx.org/) (gateway) | [BSD-2-Clause](https://nginx.org/LICENSE) |
| [PyTorch](https://github.com/pytorch/pytorch) and [ROCm](https://github.com/ROCm/ROCm) (runtime image and detection model export) | [BSD-3-Clause](https://github.com/pytorch/pytorch/blob/main/LICENSE) and [MIT](https://github.com/ROCm/ROCm/blob/develop/LICENSE) |

## Unit tests

The suites in `tests/` render this chart's templates and assert on the resulting manifests.
Nothing is deployed and no cluster is needed. They run with the
[helm-unittest](https://github.com/helm-unittest/helm-unittest) plugin:

```bash
helm plugin install https://github.com/helm-unittest/helm-unittest   # once
```

From `solution-blueprints/smart-city-public-safety` in a clone of this repository, vendor
the subcharts first, since `charts/` is gitignored and the suites assert on subchart
templates:

```bash
helm dependency build
helm unittest .
```

The suites also ship inside the published chart, so you can run them against a chart
version you have pulled. The subcharts are already vendored in the package, so there is no
dependency build step here:

```bash
helm pull oci://registry-1.docker.io/amdenterpriseai/aimsb-smart-city-public-safety --untar
helm unittest ./aimsb-smart-city-public-safety
```

Run them after changing `values.yaml` or a template: the suites pin the Service names and
derived URLs the components use to reach each other. Some suites also pin default values,
such as the LLM images and the default GPU split, so update those expectations when you
change a default on purpose.

## Terms of Use

AMD Solution Blueprints are released under the [MIT License](https://opensource.org/license/mit), which governs the parts of the software and materials created by AMD. Third-party software and materials used within the Solution Blueprints are governed by their respective licenses.

The demo videos and the bundled policy/SOP documents are simulated, illustrative data for demonstration and testing only; they do not represent real footage or organizational policy. The videos are AI-generated and are not stored in this repository: the publisher image downloads them from the AMD Smart City reference demo at a pinned commit when it is built, and `smart_city/combined_pipeline/docker/demo-videos.sha256.txt` lists the files with their checksums and source.
