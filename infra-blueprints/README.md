<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# Infra Blueprints

Automation that builds the infrastructure Solution Blueprints run on: a
Kubernetes cluster with AMD GPU support, storage, and the AIM Engine or Red Hat
OpenShift AI. Deploy an infra blueprint first, then deploy
[solution blueprints](../solution-blueprints/README.md) on top of it.

<!-- The table between the INFRA_TABLE markers is also the catalog on the documentation website.
     Keep a row for every infra blueprint. -->
<!-- INFRA_TABLE_START -->
| Blueprint | Description |
|-----------|-------------|
| [redhat-openshiftai](redhat-openshiftai/README.md) | Prepares an existing Red Hat OpenShift cluster with AMD Instinct GPUs for AI inference: installs the AMD GPU Operator (with NFD and KMM), Red Hat OpenShift AI with KServe, a model cache PVC, and AMD AIM serving runtimes, ready for AMD Solution Blueprints. |
| [k3s-microk8s](k3s-microk8s/README.md) | Builds a K3s or MicroK8s cluster on AMD Instinct GPU nodes, or prepares an existing cluster, with the AMD GPU Operator, KServe, an NFS-backed `mlstorage` StorageClass, and the AIM Engine. |
<!-- INFRA_TABLE_END -->

## What a Solution Blueprint expects from the cluster

Infra blueprints provide the following required by solution blueprints:

| Requirement | k3s-microk8s | redhat-openshiftai |
|-------------|--------------|--------------------|
| StorageClass | `mlstorage` | `mlstorage`, a copy of the model cache's StorageClass. Created only with the `lvms` and `storageclass` backends |
| GPU scheduling | AMD GPU Operator, `amd.com/gpu` resource | AMD GPU Operator, `amd.com/gpu` resource |

See [Deploying Solution Blueprints with Helm](../docs/solution-blueprints/deployment.md).
