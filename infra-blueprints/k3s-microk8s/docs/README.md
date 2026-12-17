<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# K3s / MicroK8s Infra Blueprint

## Overview

This Infra Blueprint builds the Kubernetes infrastructure that AMD Solution Blueprints run on. Starting from a bare AMD Instinct GPU node running Ubuntu, it installs a K3s or MicroK8s cluster, the AMD GPU stack, storage, and the AIM Engine, so that Solution Blueprints can be deployed with their default values.

The reference deployment is built with [Ansible](https://docs.ansible.com/). Each step is idempotent and can be run on its own with a tag. It can also install onto an existing Kubernetes cluster.

Source code is in the [Solution Blueprints GitHub repository](https://github.com/amd-enterprise-ai/solution-blueprints/tree/main/infra-blueprints/k3s-microk8s).

## Architecture

<picture>
  <source media="(prefers-color-scheme: light)" srcset="architecture-diagram-light-scheme.svg">
  <source media="(prefers-color-scheme: dark)" srcset="architecture-diagram-dark-scheme.svg">
  <img alt="The K3s / MicroK8s Infra Blueprint: the reference deployment installs a K3s or MicroK8s cluster on an AMD Instinct GPU node. The cluster runs the AIM Engine, KServe, Traefik ingress, the AMD GPU Operator, NFS storage, cert-manager and a local driver registry, and serves model endpoints and Solution Blueprints." src="architecture-diagram-light-scheme.svg">
</picture>

### Key Features

* **Two distributions:** K3s (default) or MicroK8s, selected with `kubernetes_distribution`
* **Existing clusters:** set `install_kubernetes: false` to install only the GPU, storage, and AIM components
* **Two driver modes:** GPU Operator-managed driver (default) or a driver pre-installed on the host (`rocm_install_method`)
* **Pinned versions:** all component versions in one file, `vars/versions.yml`
* **Validation reports:** cluster, component, and AIM deployment checks

## Getting Started

This is a quick start guide. For deployment options, deploying models and Solution Blueprints, see the [deployment guide](./DEPLOYMENT.md). For all options, manual installation, troubleshooting, and teardown, see the [full guide](./K3S_MICROK8S_INTEGRATION_AND_VALIDATION_GUIDE.md).

### Prerequisites

| Resource | Minimum | Recommended |
|--|--|--|
| GPU | 1x AMD Instinct (MI300X, MI325X, MI350P, MI350X, MI355X) | 2-4x |
| CPUs | 8 cores | 32+ cores |
| RAM | 32 GB | 256 GB+ |
| Root disk | 120 GB NVMe | 500 GB NVMe |
| Data disk | 500 GB NVMe | 1 TB+ NVMe |

- Ubuntu 22.04 or 24.04 on the GPU node, with SSH and sudo access
- [Ansible](https://docs.ansible.com/ansible/latest/installation_guide/) core 2.14+ on the machine you run the automation from
- Optional: a Hugging Face token (gated models) and Docker Hub credentials (private AIM images)

#### Install Ansible

Install Ansible on the machine you run the automation from (not necessarily the GPU node). Verify with `ansible --version`; it must report core 2.14 or newer.

```bash
# Ubuntu 24.04: the distribution package is recent enough
sudo apt update
sudo apt install -y ansible

# Ubuntu 22.04: the distribution package is too old (2.10), use the Ansible PPA
sudo apt update
sudo apt install -y software-properties-common
sudo add-apt-repository --yes --update ppa:ansible/ansible
sudo apt install -y ansible

# Any OS with Python 3 (alternative)
python3 -m pip install --user ansible-core
```

The Ansible collections the playbooks need are installed in the [Deployment](#deployment) step with `ansible-galaxy install -r requirements.yml`.

### Configuration

Three files control the deployment. The defaults in `vars/` work for a single-node K3s install; you only need to add your node to `inventory.ini` and review a few settings.

* `inventory.ini`: the GPU node to deploy to. Created from `inventory.ini.example`. It is listed in `.gitignore`; do not commit it.
* `vars/configuration.yml`: cluster, driver, and storage settings. Safe to commit.
* `vars/secrets.yml`: tokens and credentials. Created from `vars/secrets.yml.example`. It is listed in `.gitignore`; never commit it. Optionally encrypt it with `ansible-vault encrypt vars/secrets.yml`.

Component versions are not set here; they are pinned in `vars/versions.yml`. This includes the MicroK8s snap channel (`microk8s_channel`, default `1.36/stable`).

#### inventory.ini

Run these commands from `infra-blueprints/k3s-microk8s`. Create `inventory.ini` from the example:

```bash
cp inventory.ini.example inventory.ini
```

Add your GPU node under `[gpu_nodes]` by uncommenting one of the two example lines. Replace `<NODE_IP>` with the node's IP address or hostname, and `<USER>` with a user that can SSH to the node and use sudo:

```ini
[gpu_nodes]
# Remote GPU node (you run Ansible from another machine):
10.0.0.10 ansible_user=ubuntu

# Or the GPU node itself (you run Ansible on it):
# localhost ansible_connection=local ansible_user=ubuntu
```

Everything under `[gpu_nodes:vars]` has a working default. Change it only if needed:

* `ansible_ssh_private_key_file`: uncomment and set it if you log in with a key other than your default SSH key.
* `ansible_python_interpreter`: `/usr/bin/python3` matches Ubuntu; change it only if the node uses another path.

Use one node per run. `kubernetes_distribution` applies to every host in the file, and with several nodes the kubeconfig fetched to your machine comes from the last one.

#### configuration.yml

Check these settings before you deploy. Every other setting has a working default; see the [full `configuration.yml` reference](./DEPLOYMENT.md#configuration-reference) in the deployment guide.

| Variable | Applies to | Default | Change it when | Set to |
|--|--|--|--|--|
| `rocm_gfx_arch` | K3s and MicroK8s | `gfx950` | Your GPU is not MI350P, MI350X or MI355X | `gfx942` for MI300X, MI300A, MI325X |
| `nfs_storage_path` | K3s and MicroK8s | `/scratch/` | Always review. The default is the reference lab's data disk; if the path does not exist it is created on the root filesystem | A path on a large data disk, such as `/mnt/disk0/nfs`, or `""` for the distribution's default provisioner |
| `kubernetes_distribution` | MicroK8s | `k3s` | You want MicroK8s instead of K3s | `microk8s` |
| `calico_ip_autodetection` | MicroK8s | `first-found` | The node has several network interfaces | The management network, such as `cidr=192.168.100.0/24` or `interface=eth0` |

#### secrets.yml

All values are optional. To set any, create the file from the example and edit it:

```bash
cp vars/secrets.yml.example vars/secrets.yml
```

Set `huggingface_token` if you deploy gated models such as Llama and Gemma. See the [full `secrets.yml` reference](./DEPLOYMENT.md#secretsyml) in the deployment guide.

### Deployment

Complete the [Configuration](#configuration) first: `inventory.ini`, `vars/configuration.yml` and, if you use tokens, `vars/secrets.yml`. Then run these commands from `infra-blueprints/k3s-microk8s`.

#### 1. Install the Ansible collections

```bash
ansible-galaxy install -r requirements.yml
```

#### 2. Run the deployment

```bash
./scripts/deploy.sh
```

`deploy.sh` asks for the sudo password of the SSH user (`--ask-become-pass`). A reboot is required after a host driver install; the deployment handles it.

> **Note:** To run the deployment one step at a time, or to re-run a single step, see [Running single steps](./DEPLOYMENT.md#running-single-steps) in the deployment guide.

### Verify Deployment

Run the validation script from `infra-blueprints/k3s-microk8s`. It connects to the nodes in `inventory.ini`, so you do not need a local kubeconfig:

```bash
./scripts/validate-stack.sh
```

The script checks three areas and prints a summary with an overall status:

1. Cluster health: K3s or MicroK8s node and system pods
2. AI and GPU components: GPU driver, cert-manager, AMD GPU Operator, Gateway API, KServe, NFS storage (`mlstorage`) and AIM Engine
3. AIM deployments: AIM services and models, if you have deployed any

All three should report healthy. It writes consolidated reports to `reports/stack-validation-<timestamp>.html`, `.md` and `.json`, plus one JSON file per area.

To also collect GPU metrics (utilization, temperature, power, memory), start a port-forward on the GPU node first, then add `--gpu-metrics`:

```bash
# on the GPU node
kubectl port-forward -n kube-amd-gpu svc/gpu-config-metrics-exporter 5000:5000

# on the machine where you run the deployment
./scripts/validate-stack.sh --gpu-metrics
```

Pass extra Ansible options after `--`, for example `./scripts/validate-stack.sh -- -e kubernetes_distribution=microk8s`.

Next: [connect to the cluster, deploy models and Solution Blueprints](./DEPLOYMENT.md#connecting-to-the-cluster).

### Clean Up

Before you run `destroy.sh`, check these things:

* `inventory.ini` lists the node you want to clean up. `destroy.sh` removes the cluster on the inventory node, not the one your local `kubectl` points to.
* `kubernetes_distribution` in `vars/configuration.yml` matches the cluster on that node. `destroy.sh` uses it to find the kubeconfig and to decide which cluster to remove.
* Your Solution Blueprint deployments are deleted. `destroy.sh` removes AIM services but not workloads you deployed yourself, and the GPU driver cannot be unloaded while a pod still uses a GPU. `destroy.sh` stops with a list of those pods if it finds any.

```bash
# 1. Clean everything: AI stack, cluster and host GPU driver
./scripts/destroy.sh --tags all,k3s,driver            # K3s (use all,microk8s,driver for MicroK8s)

# 2. Keep the cluster: remove the AI stack only (the cluster and host driver stay)
./scripts/destroy.sh

# 3. A single component: aim, kserve or gpu-operator
./scripts/destroy.sh --tags aim
```

When you remove KServe on its own, delete the AIMServices first (`kubectl delete aimservice -A --all`), or remove AIM Engine first. Otherwise AIM Engine recreates the model InferenceServices while KServe is going away.

## Third-party Components

The stack installs or deploys these components. Some come bundled with a distribution or are deployed by another component: Traefik and CoreDNS with K3s (and the MicroK8s `ingress` and `dns` addons), Calico with MicroK8s, Kernel Module Management and Node Feature Discovery by the AMD GPU Operator, and Docker Distribution as the local registry for driver images. MetalLB is an optional MicroK8s addon. For further license information, refer to each component's official documentation.

| Component | License |
|---------|---------|
| K3s | Apache-2.0 |
| MicroK8s | Apache-2.0 |
| Traefik | MIT |
| Calico | Apache-2.0 |
| CoreDNS | Apache-2.0 |
| MetalLB | Apache-2.0 |
| Helm | Apache-2.0 |
| AMD GPU Operator | Apache-2.0 |
| Kernel Module Management | Apache-2.0 |
| Node Feature Discovery | Apache-2.0 |
| KServe | Apache-2.0 |
| AIM Engine | MIT |
| cert-manager | Apache-2.0 |
| Gateway API | Apache-2.0 |
| NFS Ganesha server provisioner | Apache-2.0 |
| Docker Distribution | Apache-2.0 |
| Ansible | GPL-3.0-or-later |
