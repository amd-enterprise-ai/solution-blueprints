<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# Red Hat OpenShift AI Infra Blueprint

## Overview

This Infra Blueprint prepares an existing Red Hat OpenShift cluster with AMD Instinct GPUs for AI inference. It installs the AMD GPU stack and Red Hat OpenShift AI, and sets up everything needed to serve AMD Inference Microservice (AIM) models with KServe, from the OpenShift AI dashboard or from the command line. The same cluster can also run [AMD Solution Blueprints](https://github.com/amd-enterprise-ai/solution-blueprints): the GPUs are schedulable, and the `mlstorage` StorageClass they request by default is created for them.

The reference deployment is built with [Ansible](https://docs.ansible.com/). It runs on your machine and talks to the cluster with `oc`. The OpenShift cluster itself is not created: install it first, for example as Single-Node OpenShift.

Source code is in the [Solution Blueprints GitHub repository](https://github.com/amd-enterprise-ai/solution-blueprints/tree/main/infra-blueprints/redhat-openshiftai).

## Architecture

<picture>
  <source media="(prefers-color-scheme: light)" srcset="architecture-diagram-light-scheme.svg">
  <source media="(prefers-color-scheme: dark)" srcset="architecture-diagram-dark-scheme.svg">
  <img alt="The Red Hat OpenShift AI Infra Blueprint: the reference deployment configures an existing OpenShift cluster. Node Feature Discovery and Kernel Module Management prepare the AMD GPU driver, built into the internal image registry; the AMD GPU Operator exposes the GPUs; OpenShift AI with KServe serves AMD AIM models from a shared model cache PVC behind OpenShift Routes." src="architecture-diagram-light-scheme.svg">
</picture>

### Key Features

* **Existing clusters:** works on any OpenShift 4.x cluster with AMD Instinct GPUs, from Single-Node OpenShift to multi-node clusters
* **Operator-managed driver:** the AMD GPU Operator builds the amdgpu driver for the cluster's CoreOS kernel through KMM; no host access is needed
* **OpenShift AI integration:** AMD Instinct GPU hardware profile and AIM serving runtime templates in the dashboard's Deploy-model wizard
* **KServe RawDeployment:** models run as plain Deployments behind OpenShift Routes; no Serverless or Service Mesh
* **Pinned channels:** operator channels and the driver version in one file, `vars/versions.yml`
* **Validation reports:** cluster, component, and model deployment checks

## Getting Started

This is a quick start guide. For all options, deploying models, and clean up, see the [deployment guide](./DEPLOYMENT.md).

### Prerequisites

| Resource | Requirement |
|--|--|
| Cluster | Red Hat OpenShift 4.x (tested: 4.22, Single-Node OpenShift), all nodes `Ready` |
| GPU | 1 or more AMD Instinct GPUs (MI300X, MI325X, MI350P, MI350X, MI355X) |
| Operator catalogs | `redhat-operators` and `certified-operators` reachable (or mirrored) |
| Subscription | Requires a Red Hat OpenShift AI subscription |
| Model storage | A free local disk for LVMS, an NFS export, or a StorageClass |

#### System Requirements

The blueprint was tested on one Single-Node OpenShift node with this configuration. It is the tested configuration, not a minimum.

| Resource | Tested configuration |
|--|--|
| Node | 1 x Single-Node OpenShift 4.22 (Red Hat Enterprise Linux CoreOS 9.8) |
| GPUs | 2 x AMD Instinct MI350P |
| CPUs | 2 x AMD EPYC 9275F, 48 cores (96 threads) |
| RAM | 2.2 TiB |
| OpenShift disk | 894 GB NVMe |
| Model cache disk | 1.7 TB NVMe (a free disk, used by LVMS for the 500 Gi model cache PVC) |

Model weights take about 52 GB (Gemma 4 26B) to 60 GB (Muse Glimmer 30B) of the model cache each, and each model pod requests 1 GPU (see the manifests in `examples/model-deployments/` for CPU and memory).

#### Client Tools

On the machine you run the automation from, tested with:

| Tool | Tested version |
|--|--|
| Operating system | Red Hat Enterprise Linux 10.3 (Beta), x86_64 |
| Ansible | ansible-core 2.16.18 (Python 3.12) |
| OpenShift CLI | `oc` 4.22.0 |
| `jq` | 1.7.1 |
| `curl` | 8.12.1 |

- [Ansible](https://docs.ansible.com/ansible/latest/installation_guide/) core 2.14 or later. The playbooks use only built-in modules, so no extra collections are needed

  ```bash
  sudo dnf install -y ansible-core
  ansible --version
  ```

- The OpenShift CLI `oc` 4.22 (the tested version). For another cluster version, use its `stable-<version>` directory in the URL, or download `oc` from the OpenShift console (**? > Command line tools**)

  ```bash
  curl -fsSL -o /tmp/oc.tar.gz \
    https://mirror.openshift.com/pub/openshift-v4/x86_64/clients/ocp/stable-4.22/openshift-client-linux.tar.gz
  sudo tar -xzf /tmp/oc.tar.gz -C /usr/local/bin oc kubectl
  rm /tmp/oc.tar.gz
  oc version --client
  ```

- `jq` and `curl`

  ```bash
  sudo dnf install -y jq curl
  ```

- Cluster-admin access for `oc`: log in as `kubeadmin` with the password the OpenShift installer wrote to `<install dir>/auth/kubeadmin-password`, or point `KUBECONFIG` at the installer's admin kubeconfig (default `~/.kube/config`)

  ```bash
  oc login https://api.<cluster-domain>:6443 -u kubeadmin \
    -p "$(cat <install dir>/auth/kubeadmin-password)"
  # or: export KUBECONFIG=<install dir>/auth/kubeconfig
  oc whoami                               # kubeadmin (or system:admin with the kubeconfig)
  oc auth can-i '*' '*'                   # should print "yes"
  ```

- A Hugging Face token (only for gated models, created at [huggingface.co/settings/tokens](https://huggingface.co/settings/tokens)); optional Docker Hub credentials to avoid the pull rate limit. Both go in `vars/secrets.yml` (see [Configuration](#configuration))

### Configuration

`vars/configuration.yml` holds the settings, `vars/versions.yml` the operator channels and driver version, and `vars/secrets.yml` the credentials (listed in `.gitignore`; never commit it).

Before deploying, set these two in `vars/configuration.yml`. The defaults suit most clusters, but these depend on your hardware:

| Variable | Description | Default | Typical / supported values |
|--|--|--|--|
| `lvms_device_paths` | Free, unused disks for LVMS, which hosts the model cache (default `lvms` backend). List disks with `oc debug node/<node> -- chroot /host lsblk` | `[/dev/nvme1n1]` | Device paths on the node |
| `model_cache_size` | Size of the model cache PVC. Must fit on the disk | `500Gi` | Kubernetes quantity |

Using NFS or an existing StorageClass instead of LVMS, or changing the GPU pool, namespace, or versions? See [Advanced Configuration](DEPLOYMENT.md#advanced-configuration).

| Secret (`vars/secrets.yml`) | Description |
|--|--|
| `huggingface_token` | Stored as secret `hf-token` in `ai_namespace` (default `ai-workloads`). Needed only for gated models |
| `dockerhub_username`, `dockerhub_token` | Optional. The AIM images (`docker.io/amdenterpriseai/*`) are public; credentials only avoid Docker Hub's anonymous pull rate limit. Stored as pull secret `dockerhub-pull-secret` in `ai-workloads` and linked to its default ServiceAccount |

### Deployment

From `infra-blueprints/redhat-openshiftai`:

```bash
vi vars/configuration.yml                     # model_storage_backend, lvms_device_paths, ...
cp vars/secrets.yml.example vars/secrets.yml  # Hugging Face token (optional Docker Hub credentials)
vi vars/secrets.yml

./scripts/deploy.sh
```

The deployment applies a MachineConfig that blacklists the in-kernel amdgpu driver, which reboots the GPU nodes. The first driver build then takes 5-15 minutes.

### Verify Deployment

```bash
./scripts/validate-stack.sh    # cluster, AI components and model deployments
```

The script checks that every GPU node reports its AMD GPUs and that all operators are `Succeeded`. Reports (Markdown, HTML, and a consolidated HTML and JSON stack report) are written to `reports/`.

**Next:** [connect to the cluster, deploy models and Solution Blueprints](DEPLOYMENT.md#connecting-to-openshift-ai).

### Clean Up

```bash
./scripts/destroy.sh
```

This removes the blueprint components and reboots the GPU nodes. For step-by-step cleanup, see [Clean Up](DEPLOYMENT.md#clean-up) in the Deployment Guide.

## Third-party Components

| Component | License |
|---------|---------|
| KServe | Apache-2.0 |
| AMD GPU Operator | Apache-2.0 |
| AMD Device Metrics Exporter | Apache-2.0 |
| Kernel Module Management Operator | Apache-2.0 |
| Node Feature Discovery Operator | Apache-2.0 |
| LVM Storage (LVMS) Operator | Apache-2.0 |
| Ansible | GPL-3.0-or-later |

## Terms of Use

AMD Solution Blueprints are released under the [MIT License](https://opensource.org/license/mit), which governs the parts of the software and materials created by AMD. Third-party Software and Materials used within the Solution Blueprints are governed by their respective licenses.
