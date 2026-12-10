<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# Protein Structure Prediction

## Overview

![UI](./openfold3-blueprint-ui.png)

A self-hosted web interface for running [OpenFold3](https://huggingface.co/OpenFold/OpenFold3) protein/nucleic-acid/ligand structure prediction on a single GPU. Users submit protein, RNA, DNA, and ligand chains, choose an MSA option, and view the predicted structure in a 3D [Mol* viewer](https://molstar.org/). Inference runs on the [OpenFold3 AMD Inference Microservice (AIM) image](https://hub.docker.com/r/amdenterpriseai/aim-instinct-target-openfold-openfold3-model-openfold-openfold3/tags).

AMD Solution Blueprints are packaged as [Helm charts](https://helm.sh/) for deployment on a Kubernetes cluster. For development or further exploration, the source code is public and available in the [Solution Blueprints GitHub repository](https://github.com/amd-enterprise-ai/solution-blueprints/tree/main/solution-blueprints/protein-prediction).

## Architecture

<picture>
  <source media="(prefers-color-scheme: light)" srcset="architecture-diagram-light-scheme.png">
  <source media="(prefers-color-scheme: dark)" srcset="architecture-diagram-dark-scheme.png">
  <img alt="Browser traffic reaches the UI. The UI calls the OpenFold3 inference service and shares an MSA volume with it." src="architecture-diagram-light-scheme.png">
</picture>

| Component | Role |
|-----------|------|
| UI | React page and FastAPI job API in one container, served on port 8080 |
| Inference | OpenFold3 AIM image. Exposes `POST /predict` on port 8000 |
| MSA volume | ReadWriteMany PVC mounted at `/msa` on both pods for uploaded `.npz` files |
| [ColabFold](https://github.com/sokrypton/ColabFold?tab=readme-ov-file) | Optional public MMseqs2 MSA server (`api.colabfold.com`) |

### Key Features

- **Chain editor:** Add Protein, RNA, DNA, ligand SMILES, and ligand CCD entries, with a copy count. Chain IDs run A–Z (26 chains).
- **MSA options:** A job-wide [ColabFold](https://github.com/sokrypton/ColabFold?tab=readme-ov-file) switch builds an MSA for every protein and ignores uploaded files. Turning it on sends each protein sequence to the public ColabFold MMseqs2 server. That server is a shared community resource that rate-limits each caller. The ColabFold authors ask that queries be sent serially from a single IP, so submit ColabFold jobs one at a time and sparingly; too many in a short time fail. For high-volume use, host your own MSA server or upload precomputed MSAs. Read the [FAQ](https://github.com/sokrypton/ColabFold#faq) for fair use guidelines. With ColabFold off, each protein or RNA chain can include an `.a3m` or `.npz` MSA, and a chain with no file is predicted without one. DNA and ligands have no MSA upload.
- **Run settings:** Configuration sets the seed and how many diffusion samples to draw for that seed. Each sample is another candidate structure.
- **Structure view:** Interactive 3D viewer (Mol*) plus raw confidence-JSON output.
- **Job list:** Run multiple jobs and scroll between them.

## Getting Started

This is a quick start guide on how to deploy the blueprint. For an existing inference Service, MSA storage, and HTTPRoute, see [Deploying Solution Blueprints with Helm](https://enterprise-ai.docs.amd.com/en/latest/solution-blueprints/deployment.html) or the [advanced deployment guide](./DEPLOYMENT.md).

### Prerequisites

#### System Requirements

This blueprint deploys on **AMD Instinct** (currently validated on MI300X). Default requests:

| Resource | Default Configuration |
|--|--|
| GPUs | 1 (inference). The UI requests none |
| CPUs | 8.5 cores (8 inference + 500m UI) |
| RAM | 65 GiB (64 GiB inference + 1 GiB UI) |
| Storage | 10 GiB ReadWriteMany for uploaded MSA files |

To deploy to the Kubernetes cluster, ensure the following prerequisites are met:

- [kubectl](https://kubernetes.io/docs/tasks/tools/): Installed and configured to communicate with the cluster
- [Helm](https://helm.sh/docs/intro/install/) 3.16 – 4.2.0: Installed on your local machine
- A StorageClass that can provision `ReadWriteMany` volumes when the UI and GPU pod are not guaranteed to share a node

### Deployment

Solution Blueprints are packaged as OCI-compliant Helm charts in the Docker Hub registry and can be deployed to a Kubernetes cluster with a single command. Define the `name` (deployment name) and the `namespace` (Kubernetes namespace), then pipe the output of `helm template` to `kubectl apply -f -`.

Note: You can create a namespace using `kubectl create namespace <my-namespace>`.

```bash
name="my-deployment"
namespace="my-namespace"
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-protein-prediction \
  | kubectl apply -f - -n $namespace
```

### Verify Deployment

To check the status of the deployment, run:

```bash
kubectl get pods -n $namespace
```

Wait until all pods report `Running` and `Ready`.

### Connect to UI

Port-forward the UI Service. The page is then available at [http://localhost:8080](http://localhost:8080).

```bash
kubectl port-forward services/aimsb-protein-prediction-${name} 8080:80 -n $namespace
```

Once connected:

1. Add protein, RNA, DNA, or ligand chains, or use the provided examples. You can also find more examples in the [OpenFold3 benchmark sequences](https://github.com/amd-enterprise-ai/aim-build/tree/main/assets/instinct/openfold/openfold3/image/examples/benchmark_sequences).
2. **MSA source:** An MSA is a set of related sequences that gives the model context for a more accurate result.
   - Leave **Use ColabFold to generate MSAs** manually upload your own: upload an `.a3m` or `.npz` alignment on a protein or RNA chain.
   - Turn it on to build protein MSAs automatically. The OpenFold3 service may send each protein sequence to the public ColabFold/MMseqs2 MSA service, such as `api.colabfold.com`, outside this cluster. This is a free, shared, capacity-limited resource: follow [ColabFold's current usage guidance](https://github.com/sokrypton/ColabFold#faq), use one public IP, submit modest serial workloads, and do not automate, bulk-submit, or use multiple machines or deployments to query it. Do not send confidential, proprietary, personal, or regulated sequences. Use a local or self-hosted MMseqs2/ColabFold server for larger workloads, production use, or sensitive sequences.
3. **Configuration (optional)**: Set the seed (default `101001`) and the number of diffusion samples (1 up to the configured maximum; default 1).
4. Choose **Predict Structure** to submit the job. The job stays queued until the worker calls the AIM.
   - The first request for each sequence length is slower. The service compiles kernels for each distinct sequence length. Later requests with the same length run at the compiled speed.
5. **Jobs:** Your runs appear here with a status badge (queued, running, completed, failed). Select a job to view it.
6. **Result:** (right panel). Explore the predicted structure in the interactive 3D viewer, powered by `Mol*`. On-canvas controls let you take a snapshot, adjust lighting and illumination, reset the view, and go fullscreen. Switch to JSON for the raw confidence output (with a copy button), and use **Download CIF** (top right) to save the structure file.

### Clean Up

When you are finished, remove the deployed resources using the same deployment command, with `kubectl delete` instead of `kubectl apply`:

```bash
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-protein-prediction \
  | kubectl delete -f - -n $namespace
```

## Disclaimer

This tool is for research and educational use only. The optional public ColabFold MSA service is an external, shared, rate-limited community service. Users are responsible for following its current usage guidance and for ensuring that submitted sequences may be sent to that service.

## Citations

OpenFold3-preview ([Citing this Work](https://github.com/aqlaboratory/openfold-3#citing-this-work)):

```bibtex
@software{openfold3-preview,
  title = {OpenFold3-preview},
  author = {{The OpenFold3 Team}},
  year = {2025},
  version = {0.4.2},
  doi = {10.5281/zenodo.19001000},
  url = {https://github.com/aqlaboratory/openfold-3},
  abstract = {OpenFold3-preview is a biomolecular structure prediction model aiming to be a bitwise reproduction of DeepMind's AlphaFold3, developed by the AlQuraishi Lab at Columbia University and the OpenFold consortium.}
}
```

The OpenFold3 authors ask that any work citing OpenFold3-preview also cite AlphaFold3:

- Abramson J, et al. Accurate structure prediction of biomolecular interactions with AlphaFold 3. *Nature* (2024). [doi:10.1038/s41586-024-07487-w](https://doi.org/10.1038/s41586-024-07487-w)

If you generate MSAs with ColabFold ([How do I reference this work?](https://github.com/sokrypton/ColabFold#how-do-i-reference-this-work)):

- Mirdita M, Schütze K, Moriwaki Y, Heo L, Ovchinnikov S and Steinegger M. ColabFold: Making protein folding accessible to all. *Nature Methods* (2022) [doi: 10.1038/s41592-022-01488-1](https://www.nature.com/articles/s41592-022-01488-1)

## Disclaimer

The models and workloads described are intended for research and development use. AMD does not represent them as medical devices or intend them for diagnosis, treatment, or other clinical decision-making unless the applicable developer and regulatory authorities separately authorize such use. GD-258.

## Third-Party Components

This Solution Blueprint uses multiple third-party components. To see the full set of software and Python dependencies, explore the repository source and dependency files. The table below highlights some of the key components. For further license information, refer to each component's official documentation.

| Component | License |
|---------|---------|
| [OpenFold3-preview](https://github.com/aqlaboratory/openfold-3) | Apache-2.0 |
| [OpenFold3 AIM image](https://github.com/amd-enterprise-ai/aim-build/tree/main/assets/instinct/openfold/openfold3) | Apache-2.0 |
| [ColabFold](https://github.com/sokrypton/ColabFold) integration/software (optional) | MIT; the public MSA service is subject to its current usage guidance |
| [Mol*](https://github.com/molstar/molstar) | MIT |
| [BentoML](https://github.com/bentoml/BentoML) | Apache-2.0 |
| [FastAPI](https://github.com/fastapi/fastapi) | MIT |

## Terms of Use

AMD Solution Blueprints are released under the [MIT License](https://opensource.org/license/mit), which governs the parts of the software and materials created by AMD. Third-party Software and Materials used within the Solution Blueprints are governed by their respective licenses.
