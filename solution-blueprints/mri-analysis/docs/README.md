<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# MRI Analysis

## Overview

![mri-analysis UI](./mri-analysis-blueprint-ui.png)

This Solution Blueprint provides an AI-assisted MRI analysis workflow through a web interface:

- Users upload a scan, optionally add patient context, and select the MRI type.
- The MRI is then analyzed using Computer Vision and Machine Learning tools, and a Large Language Model generates a medical report.
- Users can review visualizations and metrics alongside the report, and ask follow-up questions in an interactive chat.

MRI Analysis was previously published as MRI Analysis Tool (chart `aimsb-mri-doc`).

AMD Solution Blueprints are packaged as [Helm charts](https://helm.sh/) for deployment on a Kubernetes cluster. For development or further exploration, the source code is public and available in the [Solution Blueprints GitHub repository](https://github.com/amd-enterprise-ai/solution-blueprints/tree/main/solution-blueprints/mri-analysis).

## Architecture

<picture>
  <source media="(prefers-color-scheme: light)" srcset="Architecture_Diagram_Enterprise_AI_Solution_Blueprints_Light.png">
  <source media="(prefers-color-scheme: dark)" srcset="Architecture_Diagram_Enterprise_AI_Solution_Blueprints_Dark.png">
  <img alt="The MRI Scan application runs inside a single container. It is served by an AIM LLM deployed beside it." src="Architecture_Diagram_Enterprise_AI_Solution_Blueprints_Light.png">
</picture>

The blueprint provides a **React** web application for MRI analysis, pairing classical computer vision with a vision language model that reads the scan itself. By default, an AMD Inference Microservice (AIM) is deployed for draft medical report generation and follow-up Q&A.

| Component | Role |
|-----------|------|
| React UI | Web interface for uploading scans, running analysis, and reviewing results |
| FastAPI service | Serves the UI, runs the analysis on a worker thread, and talks to the AIM LLM |
| MRI analysis pipeline | Image loading, preprocessing, segmentation, anomaly detection |
| AIM vision LLM | Reads the scan and drafts the report, plus follow-up Q&A (defaults: Gemma 4 31B on AMD Instinct; Qwen 3 VL 8B on AMD Radeon) |

### Key Features

- **Multi-format support:** DICOM (`.dcm`), NIfTI (`.nii`, `.nii.gz`), and standard image formats (`.png`, `.jpg`, `.jpeg`)
- **Robust loading and normalization:** DICOM decoding (pydicom), NIfTI decoding (nibabel), image fallback (OpenCV); intensity normalization to 8-bit for consistent downstream processing
- **Image preprocessing:** Contrast enhancement using CLAHE and noise reduction using Gaussian filtering
- **Tissue segmentation:** K-means clustering (scikit-learn) with per-cluster pixel distribution statistics
- **Anomaly detection:** Statistical thresholding over tissue pixels (mean ± 2.5×std, so both unusually bright and unusually dark regions) with connected-component region counting (SciPy); detected regions are boxed on the scan in the UI
- **Quantitative measurements:** Image dimensions, intensity statistics, signal-to-noise ratio, and optional physical size estimates when pixel spacing metadata is available
- **Vision-LLM reporting:** The scan is sent to the model alongside the measurements, so the report describes what is visible and where; follow-up Q&A can reference the image too
- **Flexible LLM configuration:** Deploy the bundled AIM or connect to an existing service

## Getting Started

This is a quick start guide on how to deploy the blueprint. For advanced options, such as reusing an existing AIM, providing a Hugging Face token, or overriding storage classes, see [Deploying Solution Blueprints with Helm](https://enterprise-ai.docs.amd.com/en/latest/solution-blueprints/deployment.html) or explore the [advanced deployment guide](./DEPLOYMENT.md).

### Prerequisites

#### System Requirements

This blueprint can be deployed on **AMD Instinct** (default) and **AMD Radeon**. The blueprint requires the following cluster resources by default, depending on the hardware being used:

| Resource | Instinct | Radeon |
|--|--|--|
| GPUs | 1 | 1 |
| CPUs | 5 CPU cores | 5 CPU cores |
| RAM | 68 Gi | 36 Gi |

To deploy to the Kubernetes cluster, ensure the following prerequisites are met:

- [kubectl](https://kubernetes.io/docs/tasks/tools/): Installed and configured to communicate with the cluster
- [Helm](https://helm.sh/docs/intro/install/) 3.16 – 4.2.0: Installed on your local machine
- Storage: A Kubernetes `StorageClass` named `mlstorage` must be available. To use a different storage class or temporary `emptyDir` storage, see [DEPLOYMENT.md](./DEPLOYMENT.md#storage-configuration).

### Deployment

Solution Blueprints are packaged as OCI-compliant Helm charts in the Docker Hub registry and can be deployed to a Kubernetes cluster with a single command. Define the `name` (deployment name) and the `namespace` (Kubernetes namespace), then pipe the output of `helm template` to `kubectl apply -f -`.

Find the deployment command below. Note: You can create a namespace using `kubectl create namespace <my-namespace>`.

<!-- platform-tabs:start -->

#### AMD Instinct (GPU, default)

```bash
name="my-deployment"
namespace="my-namespace"
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-mri-analysis \
  | kubectl apply -f - -n $namespace
```

#### AMD Radeon (GPU)

```bash
name="my-deployment"
namespace="my-namespace"
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-mri-analysis \
  --set global.platform=radeon \
  | kubectl apply -f - -n $namespace
```

<!-- platform-tabs:end -->

### Verify Deployment

To check the status of the deployment, run:

```bash
kubectl get pods -n $namespace
```

Wait until all pods report `Running` and `Ready`.

### Connect to UI

To connect to the UI, port-forward to 7861. The UI will then be available at [http://localhost:7861](http://localhost:7861) in your browser.

```bash
kubectl port-forward services/aimsb-mri-analysis-${name} 7861:80 -n $namespace
```

Once connected, use the application as follows:

1. Upload an MRI scan file (DICOM `.dcm`, NIfTI `.nii`/`.nii.gz`, or standard images `.png`/`.jpg`/`.jpeg`).
2. Provide optional patient context.
3. Select the MRI type and run the analysis.
4. Review the visualization, metrics, and report output.

#### Example MRI scans

If you need sample MRI scans to test with, these public resources are a good starting point (always review each dataset's license/terms and any access requirements):

- The [DICOM Library](https://www.dicomlibrary.com/) has a few samples, e.g., [this abdomen scan](https://www.dicomlibrary.com/?manage=feb6447a72c9a0a31e1bb4459e547964)
- [The Cancer Imaging Archive (TCIA)](https://www.cancerimagingarchive.net/): Multiple MRI collections
- [OpenNeuro](https://openneuro.org/): Public neuroimaging datasets, often NIfTI
- [fastMRI (NYU/Facebook)](https://fastmri.org/): MRI dataset and tools; access may require agreement

### Clean Up

When you are finished, remove the deployed resources using the same deployment command, with `kubectl delete` instead of `kubectl apply`. For example, for Instinct use the following command:

```bash
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-mri-analysis \
  | kubectl delete -f - -n $namespace
```

## Disclaimer

The models and workloads described are intended for research and development use. AMD does not represent them as medical devices or intend them for diagnosis, treatment, or other clinical decision-making unless the applicable developer and regulatory authorities separately authorize such use. GD-258.

## Third-Party Components

This Solution Blueprint uses multiple third-party components. To see the full set of software and Python dependencies, explore the repository source and dependency files. The table below highlights some of the key components. For further license information, refer to each component's official documentation.

| Component | License |
|---------|---------|
| FastAPI | MIT |
| Inter / JetBrains Mono (fonts) | SIL OFL 1.1 |
| Matplotlib | PSF-2.0 |
| OpenCV | Apache 2.0 |
| React | MIT |
| scikit-learn | BSD 3-Clause |
| SciPy | BSD 3-Clause |
| Uvicorn | BSD 3-Clause |
| Vite | MIT |

## Terms of Use

AMD Solution Blueprints are released under the [MIT License](https://opensource.org/license/mit), which governs the parts of the software and materials created by AMD. Third-party Software and Materials used within the Solution Blueprints are governed by their respective licenses.
