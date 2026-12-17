<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# K3S & MicroK8s AI Integration and Validation Guide with AMD GPU

A comprehensive step-by-step guide for deploying and validating AI workloads with AMD Instinct GPU support on K3S and MicroK8s Kubernetes clusters.

This guide provides **two installation methods**:
- **Ansible Playbooks** (Recommended) - Automated, repeatable deployments
- **Manual CLI** - Direct `kubectl` and `helm` commands for learning or custom deployments

---

## Table of Contents

1. [Overview](#1-overview)
2. [Prerequisites](#2-prerequisites)
   - 2.1 [Hardware Requirements](#21-hardware-requirements)
   - 2.2 [Software Requirements](#22-software-requirements)
   - 2.3 [Tested Configuration](#23-tested-configuration)
3. [Setup Environment](#3-setup-environment)
   - 3.1 [Choose Your Installation Method](#31-choose-your-installation-method)
   - 3.2 [Install Required Tools](#32-install-required-tools)
   - 3.3 [Configure Variables (Ansible Method Only)](#33-configure-variables-ansible-method-only)
4. [Verify Node Access](#4-verify-node-access)
   - 4.1 [Method A: Ansible Connectivity Test](#41-method-a-ansible-connectivity-test)
   - 4.2 [Method B: Manual Verification](#42-method-b-manual-verification)
5. [Install AI/GPU Components](#5-install-aigpu-components)
   - 5.1 [Installation Order](#51-installation-order)
   - 5.2 [Method A: Ansible Playbook (Recommended)](#52-method-a-ansible-playbook-recommended)
   - 5.3 [Method B: Manual CLI Installation](#53-method-b-manual-cli-installation)
   - 5.4 [Verify GPU Detection](#54-verify-gpu-detection)
   - 5.5 [Verify AI Components](#55-verify-ai-components)
6. [Configure AI Workloads for Model Deployment](#6-configure-ai-workloads-for-model-deployment)
   - 6.1 [Overview](#61-overview)
   - 6.2 [Deploy Models - Interactive Menu](#62-deploy-models---interactive-menu-recommended)
   - 6.3 [Deploy Models - YAML Files](#63-deploy-models---yaml-files)
   - 6.4 [Deploy via AIM Engine (YAML)](#64-deploy-via-aim-engine-yaml)
   - 6.5 [Deploy via KServe Direct (YAML)](#65-deploy-via-kserve-direct-yaml)
   - 6.6 [NFS Storage for Model Cache](#66-nfs-storage-for-model-cache)
   - 6.7 [Monitor Deployment](#67-monitor-deployment)
   - 6.8 [First Boot Timeline](#68-first-boot-timeline)
   - 6.9 [Test Model Endpoint](#69-test-model-endpoint)
   - 6.10 [External Access via Ingress](#610-external-access-via-ingress-recommended)
   - 6.11 [Validate AIM Deployments](#611-validate-aim-deployments)
7. [Validation and Report Generation](#7-validation-and-report-generation)

[Appendix](#appendix)
   - A. [Troubleshooting](#a-troubleshooting)
   - B. [Teardown](#b-teardown)
   - C. [Driver Installation Methods](#c-driver-installation-methods-and-deviceconfig)
   - D. [Local Container Registry](#d-local-container-registry-for-driver-images)
   - E. [AMD GPU Metrics](#e-amd-gpu-metrics-exporter)
   - F. [KMM on K3S and MicroK8s](#f-kmm-kernel-module-management-on-k3s-and-microk8s)
   - G. [References](#g-references)
   - H. [Multi-Distribution Support](#h-multi-distribution-support)

---

## 1. Overview

This guide provides detailed instructions for deploying an AI/ML infrastructure using:

- **K3S or MicroK8s** - Lightweight Kubernetes distributions
- **AMD Instinct GPUs** - High-performance accelerators for AI workloads
- **AMD GPU Operator** - Kubernetes operator for GPU driver and device plugin management
- **KServe** - Model serving framework for inference workloads
- **AIM Engine** - AMD Inference Microservice operator for simplified model deployment

### Architecture Summary

```
+-------------------------------------------------------------------------+
|                      K3S / MicroK8s Kubernetes Cluster                  |
+-------------------------------------------------------------------------+
|  +------------------+  +------------------+  +------------------+       |
|  |  AIM Engine      |  | KServe           |  | Traefik Ingress  |       |
|  |  - Controller    |  | - Controller     |  | - Model hostnames|       |
|  |  - AIMService CRD|  | - RawDeployment  |  | Gateway API      |       |
|  |  - Model Cache   |  | - InferenceSvc   |  |   (CRDs only)    |       |
|  +------------------+  +------------------+  +------------------+       |
+-------------------------------------------------------------------------+
|  +------------------+  +------------------+  +------------------+       |
|  |  AMD GPU         |  | cert-manager     |  | NFS Storage      |       |
|  |  Operator        |  |                  |  | Provisioner      |       |
|  |  - GPU Driver    |  |                  |  |                  |       |
|  |  - Device Plugin |  |                  |  |                  |       |
|  +------------------+  +------------------+  +------------------+       |
+-------------------------------------------------------------------------+
|                         Ubuntu 22.04 / 24.04                            |
+-------------------------------------------------------------------------+
|  +-------------------------------------------------------------------+  |
|  |                       x86 Server (UEFI)                           |  |
|  |  +------------+  +------------+  +------------+  +------------+   |  |
|  |  | AMD        |  | AMD        |  | AMD        |  | AMD        |   |  |
|  |  | Instinct   |  | Instinct   |  | Instinct   |  | Instinct   |   |  |
|  |  | MI350P     |  | MI350P     |  | MI350P     |  | MI350P     |   |  |
|  |  +------------+  +------------+  +------------+  +------------+   |  |
|  +-------------------------------------------------------------------+  |
+-------------------------------------------------------------------------+
```

### Deployment Topology

| Topology | Nodes | Use Case |
|----------|-------|----------|
| **Single-Node** | 1 | Development, PoC, Edge deployments |
| **Multi-Node** | 2+ | Distributed workloads with GPU workers |

This guide focuses on **single-node deployment** (K3S or MicroK8s), which is ideal for:
- Proof of concept and development
- Resource-constrained environments
- Edge deployments
- Quick validation of AI workloads

> **Note**: This deployment configuration is **not production-grade**. It is designed for **integration testing and validation** of the AI stack components. For production deployments, consider multi-node clusters with high availability, proper security hardening, backup/disaster recovery, and monitoring solutions.

---

## 2. Prerequisites

### 2.1 Hardware Requirements

#### GPU Node

| Component | Minimum | Recommended |
|-----------|---------|-------------|
| CPU | 8 cores | 32+ cores |
| RAM | 32 GB | 256 GB+ |
| Root Disk | 120 GB NVMe | 500 GB NVMe |
| Data Disk | 500 GB NVMe | 1 TB+ NVMe |
| GPU | 1x AMD Instinct | 2-4x AMD Instinct |
| Network | 1 GbE | 10/25 GbE |

#### Supported AMD GPUs

| GPU Model | Architecture | GFX Target | Memory |
|-----------|--------------|------------|--------|
| AMD Instinct MI355X | CDNA 4 | gfx950 | 288 GB HBM3e |
| AMD Instinct MI350P | CDNA 4 | gfx950 | 144 GB HBM3e |
| AMD Instinct MI350X | CDNA 4 | gfx950 | 288 GB HBM3e |
| AMD Instinct MI325X | CDNA 3 | gfx942 | 256 GB HBM3e |
| AMD Instinct MI300X | CDNA 3 | gfx942 | 192 GB HBM3 |

### 2.2 Software Requirements

#### Operating System

| Software | Version | Purpose |
|----------|---------|---------|
| Ubuntu | 22.04 or 24.04 | Host operating system |
| Ansible Core | 2.14+ | Automation engine |
| Python | 3.10+ | Ansible runtime |

#### Required Credentials

| Credential | Source | Purpose |
|------------|--------|---------|
| HuggingFace Token | [huggingface.co](https://huggingface.co/settings/tokens) | Model downloads (gated models like Llama, Gemma) |
| Docker Hub Credentials | [hub.docker.com](https://hub.docker.com/settings/security) | Optional. Authenticates Docker Hub pulls to avoid anonymous rate limits; public images (`amdenterpriseai/*`) need no credentials |
| SSH Key Pair | Generated locally | Node access |

### 2.3 Tested Configuration

This guide has been validated with the following hardware and software configuration.

#### Hardware Configuration (MI350P)

| Component | Specification |
|-----------|--------------|
| CPU | AMD EPYC 9275F 24-Core (2 sockets, 48 cores, 96 threads) |
| RAM | 2.2 TB |
| Root Disk | 894 GB NVMe |
| Data Disk | 1.7 TB NVMe |
| GPU | 2x AMD Instinct MI350P (144 GB HBM3e each) |
| OS | Ubuntu 24.04 LTS |
| Kernel | 6.8.0-142-generic |

#### Hardware Configuration (MI350X)

| Component | Specification |
|-----------|--------------|
| CPU | AMD EPYC 9575F 64-Core (2 sockets, 128 cores, 256 threads) |
| RAM | 3 TB |
| Root Disk | 894 GB NVMe |
| GPU | 8x AMD Instinct MI350X (288 GB HBM3e each) |
| OS | Ubuntu 24.04.3 LTS |
| Kernel | 6.8.0-142-generic |

#### Hardware Configuration (MI325X)

| Component | Specification |
|-----------|--------------|
| CPU | AMD EPYC 9575F 64-Core (2 sockets, 128 cores, 256 threads) |
| RAM | 1.5 TB |
| Root Disk | 894 GB |
| Data Disk | 14 TB NVMe (4x 3.5 TB) |
| GPU | 8x AMD Instinct MI325X (256 GB HBM3e each) |
| OS | Ubuntu 24.04 LTS |
| Kernel | 6.8.0-138-generic |

#### Software Stack

| Component | Version | Notes |
|-----------|---------|-------|
| K3S / MicroK8s | v1.36.6+k3s1 / 1.36 | Lightweight Kubernetes |
| AMD GPU Driver | 6.19.14 (pkg 31.40) | Kernel module version via KMM |
| cert-manager | v1.15.1 | Certificate management |
| AMD GPU Operator | v1.5.1 | Helm deployment with KMM |
| Gateway API | v1.5.0 | Kubernetes Gateway API |
| KServe | v0.18.0 | Model serving (RawDeployment mode) |
| NFS Provisioner | 1.8.0 | Storage provisioner (Helm chart) |
| AIM Engine | 0.2.7 | Model deployment operator |
| Helm | v3.22.1 | Package manager |

---

## 3. Setup Environment

### 3.1 Choose Your Installation Method

| Method | Best For | Requirements |
|--------|----------|--------------|
| **Ansible Playbooks** | Automated, repeatable deployments | Ansible Core 2.14+ |
| **Manual CLI** | Learning, custom deployments, troubleshooting | kubectl, helm |

### 3.2 Install Required Tools

#### For Both Methods

```bash
# Install Helm
curl https://raw.githubusercontent.com/helm/helm/main/scripts/get-helm-3 | bash

# Verify installation
helm version
```

#### For Ansible Playbooks (Recommended)

```bash
# Clone the repository and change into the infra blueprint
git clone https://github.com/amd-enterprise-ai/solution-blueprints.git
cd solution-blueprints/infra-blueprints/k3s-microk8s
```

> **Note:** The playbooks live in the Solution Blueprints repository under `infra-blueprints/k3s-microk8s`. Run every command in this guide from that directory.

```bash
# Install Ansible (Ubuntu/Debian)
sudo apt update
sudo apt install -y ansible
# Ubuntu 22.04's packaged Ansible is older than 2.14; there use pipx instead:
#   sudo apt install -y pipx && pipx install --include-deps ansible

# Or on macOS
brew install ansible

# Verify Ansible (Ansible Core 2.14 or newer is required)
ansible --version

# Install the required Ansible collections (kubernetes.core, community.general)
ansible-galaxy collection install -r requirements.yml
```

### 3.3 Configure Variables (Ansible Method Only)

If using Ansible playbooks, configure the required variables:

#### 3.3.1 Configure inventory.ini

```bash
# Create your inventory from the template (inventory.ini is excluded from version control)
cp inventory.ini.example inventory.ini
# Edit inventory.ini with your node configuration
```

**For remote node (SSH access):**
```ini
[gpu_nodes]
YOUR_NODE_IP ansible_user=amd

[gpu_nodes:vars]
ansible_python_interpreter=/usr/bin/python3
ansible_ssh_common_args='-o StrictHostKeyChecking=accept-new'
ansible_ssh_timeout=30
# ansible_ssh_private_key_file=~/.ssh/id_ed25519
```

**For local node (running on the same machine):**
```ini
[gpu_nodes]
localhost ansible_connection=local ansible_user=amd

[gpu_nodes:vars]
ansible_python_interpreter=/usr/bin/python3
```

> **Note:** Set the SSH user and key in `inventory.ini` as shown, not in `vars/secrets.yml`. The secrets file is loaded after Ansible has already connected to the node. Without `ansible_ssh_private_key_file`, Ansible uses your ssh-agent, `~/.ssh/config` or the standard keys (`~/.ssh/id_rsa`, `~/.ssh/id_ed25519`).

#### 3.3.2 Configure vars/secrets.yml (Credentials)

Create your secrets file from the template:

```bash
cp vars/secrets.yml.example vars/secrets.yml
```

All values in the template are empty. Fill in only the credentials you have, and leave the rest
empty. The playbooks use any non-empty value as-is: placeholder Docker Hub credentials make
Docker Hub pulls fail with 401 instead of falling back to anonymous pulls.

Example with values filled in (replace them with your real token and credentials, or leave them `""`):

```yaml
# HuggingFace token for gated models (Llama, Gemma, etc.)
huggingface_token: "hf_xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx"

# Docker Hub credentials (optional, avoids anonymous pull rate limits).
# Leave both empty to pull anonymously. For an organization access token (dckr_oat_...),
# use the organization name as the username.
dockerhub_username: "your-dockerhub-username"
dockerhub_token: "dckr_pat_xxxxxxxxxxxxxxxxxxxxxxxxxxxx"
```

**Optional:** Encrypt secrets with Ansible Vault for added security:

```bash
ansible-vault encrypt vars/secrets.yml
```

> **Note:** `vars/secrets.yml` is excluded from version control via `.gitignore`

#### 3.3.3 Configure Variables

The configuration is split across three files:

| File | Purpose |
|------|---------|
| `vars/versions.yml` | Component versions (K3S, ROCm, GPU Operator, etc.) |
| `vars/configuration.yml` | Installation settings, flags, paths |
| `vars/secrets.yml` | Credentials (gitignored) |

**vars/versions.yml** - Component versions:

```yaml
# Kubernetes (set based on kubernetes_distribution in configuration.yml)
k3s_version: "v1.36.6+k3s1"      # For K3S
microk8s_channel: "1.36/stable"  # For MicroK8s

# AMD GPU Driver
# IMPORTANT: Use repository path format (31.40), NOT package version (31.40.0)
# Reference: https://rocm.docs.amd.com/en/latest/compatibility/compatibility-matrix.html
amdgpu_version: "31.40"  # Repo format: https://repo.radeon.com/amdgpu/31.40/

# Platform Components
cert_manager_version: "v1.15.1"
gateway_api_version: "v1.5.0"  # Minimum: installed only if CRDs are missing or older (K3S's bundled Traefik may already provide newer ones)
gpu_operator_version: "v1.5.1"
# Device plugin / node labeller images (pinned; the operator chart defaults to the
# mutable :latest / :labeller-latest tags). Tags: https://hub.docker.com/r/rocm/k8s-device-plugin/tags
k8s_device_plugin_version: "1.31.0.12"

# Inference Stack
kserve_version: "v0.18.0"
aim_engine_version: "0.2.7"

# Storage
nfs_server_provisioner_version: "1.8.0"  # NFS Ganesha server provisioner Helm chart
```

**vars/configuration.yml** - Full configuration file:

> **Tip:** Switch between K3S and MicroK8s by changing a single value: `kubernetes_distribution: "k3s"` or `kubernetes_distribution: "microk8s"`. All other settings (storage, GPU operator, KServe, AIM Engine) work with both distributions.

```yaml
---
# =============================================================================
# AI Stack Deployment Configuration (K3S / MicroK8s)
# =============================================================================
# Component versions are in vars/versions.yml
# Secrets (tokens, credentials) are in vars/secrets.yml

# =============================================================================
# Installation Flags
# =============================================================================
# Core AI components (GPU Operator, KServe, AIM Engine) are always installed.
# Use Ansible tags to skip specific steps if needed:
#   ansible-playbook site.yml --skip-tags gpu-operator --ask-become-pass
#
install_kubernetes: true       # Set to false to use existing Kubernetes cluster
install_nfs_storage: true      # Set to false if using existing storage class

# Namespaces prepared for Solution Blueprints. The hf-token and (optional)
# registry secrets are created in each of these, so blueprints can be deployed
# straight away, e.g.:
#   helm template my-release oci://registry-1.docker.io/amdenterpriseai/<chart> \
#     | kubectl apply -f - -n blueprints
blueprint_namespaces:
  - blueprints

# =============================================================================
# Kubernetes Distribution Configuration
# =============================================================================
# kubernetes_distribution: Choose which Kubernetes to install
#   "k3s"      - Lightweight K3S (default)
#   "microk8s" - Canonical MicroK8s
#   "external" - Existing cluster not installed by this blueprint. Set
#                kubeconfig_paths.external below to its kubeconfig on the node,
#                have that cluster's kubectl on the node's PATH, and run with
#                --skip-tags k3s,microk8s
#
kubernetes_distribution: "k3s"  # Options: k3s, microk8s, external


# Kubeconfig path - auto-configured based on kubernetes_distribution
# Override only if using custom path
kubeconfig_path: "{{ kubeconfig_paths[kubernetes_distribution] | default('/etc/rancher/k3s/k3s.yaml') }}"

kubeconfig_paths:
  k3s: "/etc/rancher/k3s/k3s.yaml"
  microk8s: "/var/snap/microk8s/current/credentials/client.config"
  external: "/etc/kubernetes/admin.conf"  # Set to your existing cluster's kubeconfig on the node

# K3S Installation Settings (only used when kubernetes_distribution: "k3s")
k3s_install_script_url: "https://get.k3s.io"
k3s_install_options: ""  # e.g., "--disable traefik --disable servicelb"
k3s_cluster_cidr: "10.42.0.0/16"  # Pod network CIDR (--cluster-cidr)
k3s_service_cidr: "10.43.0.0/16"  # Service network CIDR (--service-cidr)

# =============================================================================
# MicroK8s Installation Settings (only used when kubernetes_distribution: "microk8s")
# =============================================================================
# NOTE: microk8s_channel (snap channel) is defined in versions.yml
microk8s_addons:  # Addons to enable after installation
  - dns
  - hostpath-storage
  - ingress  # Traefik ingress controller (replaces deprecated 'traefik' community addon)
microk8s_cluster_cidr: "10.1.0.0/16"      # Pod network CIDR (default)
microk8s_service_cidr: "10.152.183.0/24"  # Service network CIDR (default)

# Calico IP Autodetection (for multi-NIC servers)
# MicroK8s ONLY: this setting is not used when kubernetes_distribution: "k3s"
# (K3S uses Flannel; use --node-ip / --flannel-iface via k3s_install_options instead).
# Reference: https://docs.tigera.io/calico/latest/networking/ipam/ip-autodetection
# Options:
#   "first-found"              - Default, uses first valid interface (may pick wrong one on multi-NIC)
#   "interface=eth0"           - Use specific interface name (supports regex: interface=eth.*)
#   "cidr=192.168.100.0/24"    - Use interface with IP in this CIDR range
#   "can-reach=192.168.100.1"  - Use interface that can reach this IP (e.g., gateway)
#   "skip-interface=backend.*" - Skip interfaces matching pattern, use first of remaining
#
# For multi-NIC servers, set to match your management/cluster network interface.
# When set to non-default, the playbook also configures Felix deviceRouteSourceAddress
# to use the node's InternalIP as source on pod routes (fixes kubelet liveness probes
# on systems with policy routing).
calico_ip_autodetection: "first-found"
# Reference lab / existing test cluster (192.168.100.0/24 management network):
# calico_ip_autodetection: "cidr=192.168.100.0/24"

# Cluster route rules (MicroK8s ONLY) for hosts with per-NIC policy routing
# (ip rules like "from 10.0.100.75 lookup backend0"). Without these, the API server
# cannot reach admission webhooks via ClusterIP (cert-manager, KMM, KServe time out
# with "context deadline exceeded"). Adds "to <pod/service CIDR> lookup main" rules,
# persisted via systemd unit microk8s-cluster-routes.service.
#   "auto"  - apply only if source-based ip rules are detected (default)
#   true    - always apply
#   false   - never apply
microk8s_cluster_route_rules: "auto"
microk8s_cluster_route_rule_priority: 50  # must be lower than the host's per-NIC rule priorities

# MetalLB LoadBalancer (required for Traefik external access)
# Set to node IP for single-node, or IP range for multi-node
# Example: "192.168.1.200-192.168.1.210" or single IP "192.168.1.200-192.168.1.200"
microk8s_metallb_range: ""  # Leave empty to skip MetalLB, or set to IP range

# KServe Ingress (applies to both K3S and MicroK8s)
# KServe creates one Traefik Ingress per InferenceService, so no manual Service/Ingress
# is needed. Traefik is the only supported ingress controller (K3S built-in, MicroK8s
# 'ingress' addon). Hostnames:
#   AIM Engine (AIMService "google-gemma-3-27b" in ns "blueprints")
#                                                     -> google-gemma-3-27b.blueprints.<domain>
#   KServe direct (ISVC "mistral-small-3-2-24b" in ns "blueprints")
#                                                     -> mistral-small-3-2-24b-blueprints.<domain>
# Clients must resolve these names to the node IP (DNS or /etc/hosts).
kserve_ingress_domain: "local"  # Hostname suffix, e.g. "local" or "models.example.org"

# Local kubectl setup (runs on the machine executing Ansible)
# When true:
#   - Installs kubectl if not present
#   - Copies kubeconfig to ~/.kube/<distribution>-aim-config (with remote server URL)
#     K3S: ~/.kube/k3s-aim-config, MicroK8s: ~/.kube/microk8s-aim-config
#   - Creates ~/.kube/config if it doesn't exist
setup_local_kubectl: true

# =============================================================================
# ROCm / GPU Driver Configuration
# =============================================================================
# Reference: https://instinct.docs.amd.com/projects/gpu-operator/en/latest/installation/kubernetes-helm.html
#
# rocm_install_method controls how GPU Operator manages drivers:
#
# "direct" - Pre-installed/Inbox Drivers
#            - Install amdgpu driver via DKMS on host (requires reboot)
#            - GPU Operator sets driver.enable=false in DeviceConfig
#            - Operator only deploys device plugin, node labeller, metrics exporter
#            - Best for: stable environments, existing driver installations
#
# "gpu-operator" - Out-of-tree Managed Drivers
#                  - GPU Operator installs driver via KMM (Kernel Module Management)
#                  - Blacklists inbox/pre-installed driver
#                  - Operator sets driver.enable=true in DeviceConfig
#                  - Best for: cloud-native, immutable OS, driver lifecycle management
#                  - Note: Driver build takes 5-15 minutes
#
rocm_install_method: "gpu-operator"

# Ubuntu codename mapping for repository URLs
ubuntu_codenames:
  "22.04": "jammy"
  "24.04": "noble"

# Supported Ubuntu versions
supported_ubuntu_versions:
  - "22.04"
  - "24.04"

# ROCm GPU architecture
# Reference: https://rocm.docs.amd.com/en/latest/install/rocm.html
# Values:
#   gfx942  - MI300X, MI300A, MI325X (CDNA 3)
#   gfx950  - MI350P, MI350X, MI355X (CDNA 4)
rocm_gfx_arch: "gfx950"  # MI350P/MI350X/MI355X

rocm_reboot_required: true  # Reboot after driver installation
reboot_timeout: 600  # Seconds to wait for system to reboot

# =============================================================================
# GPU Operator DeviceConfig
# =============================================================================
# Reference: https://instinct.docs.amd.com/projects/gpu-operator/en/latest/installation/kubernetes-helm.html
#
# Most DeviceConfig settings use sensible defaults in the template.
# Only uncomment/modify if you need to override.

# Private registry for driver images (only when rocm_install_method: "gpu-operator")
# driver_image: "docker.io/username/amdgpu-driver"  # DO NOT include tag
# driver_registry_secret: "my-registry-secret"

# Expose GPU metrics externally (default: ClusterIP)
# metrics_exporter_service_type: "NodePort"
# metrics_exporter_node_port: 32500

# =============================================================================
# Storage Configuration
# =============================================================================
# StorageClass name expected by the Solution Blueprints (their default
# storageClassName is "mlstorage"). Do not change unless you also override
# storageClassName in every blueprint you deploy.
storage_class_name: "mlstorage"

# Option A: Deploy in-cluster NFS server (default when install_nfs_storage: true)
nfs_storage_size: "500Gi"
nfs_storage_path: "/scratch/"  # Custom host path for NFS data (e.g. "/mnt/disk0/nfs"); empty = distribution default provisioner

# Option B: Use existing external NFS server
# Set install_nfs_storage: false and configure these:
# external_nfs_server: "192.168.1.100"    # NFS server IP or hostname
# external_nfs_path: "/exports/k3s"       # NFS export path
# external_nfs_storage_class: "mlstorage" # StorageClass name to create (defaults to storage_class_name)

# =============================================================================
# Local Container Registry (for KMM driver images)
# =============================================================================
# Auto-deployed when rocm_install_method="gpu-operator" to store KMM-built driver images.
# Similar to OpenShift's internal registry. Uses sensible defaults.
#
# Override only if needed:
# registry_storage_size: "50Gi"           # Default storage size
# registry_service_type: "NodePort"       # Default: ClusterIP
# registry_node_port: 30500               # Required if NodePort

# driver_image is auto-configured when install_local_registry=true:
#   driver_image: "registry.registry.svc.cluster.local:5000/amdgpu-driver"
```

> **Note:** Set `rocm_gfx_arch` to match your GPU: `gfx942` for MI300X/MI300A/MI325X, `gfx950` for MI350P/MI350X/MI355X. `nfs_storage_path` in the shipped file is an example value for the reference lab (a `/scratch/` data disk). Adjust it to your environment, or set `nfs_storage_path: ""` for the generic default. `calico_ip_autodetection` defaults to `first-found`; on multi-NIC nodes set it to your management network (the reference lab uses `cidr=192.168.100.0/24`, shown commented out in the file).

**Parameter reference tables:**

##### Installation Flags

| Parameter | Default | Values | Description |
|-----------|---------|--------|-------------|
| `install_kubernetes` | `true` | `true`, `false` | Install Kubernetes cluster (K3S or MicroK8s based on `kubernetes_distribution`). With `false`, the K3S/MicroK8s install and the MicroK8s firewall, addon and networking changes are skipped (on K3S the firewalld trusted-zone rules are still added when firewalld is active). Kubeconfig export, local kubectl setup, verification and the Helm install still run. Set `false` for an existing K3S/MicroK8s cluster |
| `install_nfs_storage` | `true` | `true`, `false` | Install NFS provisioner. Set `false` if using existing storage class |
| `blueprint_namespaces` | `[blueprints]` | List | Namespaces prepared for Solution Blueprints. The `hf-token` and (optional) registry secrets are created in each. The KServe and AIM Engine example manifests deploy into `blueprints` |

> **Note:** Core AI components (GPU Operator, KServe, AIM Engine) are always installed. Use Ansible tags to skip specific steps: `--skip-tags gpu-operator,kserve,aim`

##### Kubernetes Configuration

| Parameter | Default | Values | Description |
|-----------|---------|--------|-------------|
| `kubernetes_distribution` | `k3s` | `k3s`, `microk8s`, `external` | K3S or MicroK8s Kubernetes distribution, or `external` for an existing cluster this blueprint did not install |
| `kubeconfig_path` | Set from `kubernetes_distribution` via `kubeconfig_paths` (K3S: `/etc/rancher/k3s/k3s.yaml`) | Path | Kubeconfig location on remote node |
| `kserve_ingress_domain` | `local` | Domain | Hostname suffix for model Ingresses created by KServe. AIM Engine models get `<aimservice-name>.<namespace>.<domain>`, KServe direct models `<isvc-name>-<namespace>.<domain>`. Clients must resolve these names to the node IP (DNS or `/etc/hosts`). The ingress class is fixed to `traefik` |
| `setup_local_kubectl` | `true` | `true`, `false` | On the machine running Ansible: install kubectl, fetch the kubeconfig to `~/.kube/<distribution>-aim-config` (server address set to the inventory host), and create `~/.kube/config` only if it does not exist |

##### K3S Installation Settings (only when `kubernetes_distribution: k3s`)

| Parameter | Default | Values | Description |
|-----------|---------|--------|-------------|
| `k3s_install_script_url` | `https://get.k3s.io` | URL | K3S installation script URL |
| `k3s_install_options` | `""` | String | Additional K3S flags (e.g., `--disable traefik`) |
| `k3s_cluster_cidr` | `10.42.0.0/16` | CIDR | Pod network CIDR |
| `k3s_service_cidr` | `10.43.0.0/16` | CIDR | Service network CIDR |

##### MicroK8s Installation Settings (only when `kubernetes_distribution: microk8s`)

| Parameter | Default | Values | Description |
|-----------|---------|--------|-------------|
| `microk8s_channel` | `1.36/stable` | Channel | MicroK8s snap channel (set in `vars/versions.yml`) |
| `microk8s_addons` | `[dns, hostpath-storage, ingress]` | List | MicroK8s addons to enable after installation |
| `microk8s_cluster_cidr` | `10.1.0.0/16` | CIDR | Pod network CIDR |
| `microk8s_service_cidr` | `10.152.183.0/24` | CIDR | Service network CIDR |
| `microk8s_metallb_range` | `""` | IP range | MetalLB IP range (e.g., `192.168.1.200-192.168.1.210`). Leave empty to skip. Required for a LoadBalancer address on Traefik |
| `calico_ip_autodetection` | `first-found` | String | Calico IP detection method. For multi-NIC: `interface=eth0`, `cidr=192.168.0.0/24`, or `skip-interface=backend.*`. Set it to your management network |
| `microk8s_cluster_route_rules` | `"auto"` | `"auto"`, `true`, `false` | Add `to <pod/service CIDR> lookup main` ip rules on hosts with per-NIC policy routing. `auto` applies them only when source-based ip rules are detected |
| `microk8s_cluster_route_rule_priority` | `50` | Integer | Priority of the cluster route rules (service rule uses value + 1). Must be lower than the host's per-NIC rule priorities |

##### ROCm / GPU Driver Configuration

| Parameter | Default | Values | Description |
|-----------|---------|--------|-------------|
| `rocm_install_method` | `gpu-operator` | `direct`, `gpu-operator` | **direct**: Pre-installed drivers (DKMS), **gpu-operator**: KMM-managed drivers |
| `rocm_gfx_arch` | `gfx950` | `gfx942`, `gfx950` | GPU architecture of your nodes. **Set this to match your hardware**: `gfx942` (MI300X, MI300A, MI325X), `gfx950` (MI350P, MI350X, MI355X) |
| `rocm_reboot_required` | `true` | `true`, `false` | Reboot after driver installation |
| `reboot_timeout` | `600` | Seconds | Timeout for system reboot |


##### GPU Operator DeviceConfig (Advanced)

Most DeviceConfig settings use sensible defaults. Override only if needed:

| Parameter | Default | When to Override |
|-----------|---------|------------------|
| `driver_image` | Auto (local registry) | Private registry for driver images |
| `driver_registry_secret` | None | Private registry requires authentication |
| `metrics_exporter_service_type` | `ClusterIP` | Set `NodePort` to expose metrics externally |
| `metrics_exporter_node_port` | None | Required when using `NodePort` |

##### Storage Configuration

| Parameter | Default | Description |
|-----------|---------|-------------|
| `nfs_storage_size` | `500Gi` | In-cluster NFS server storage size |
| `nfs_storage_path` | `/scratch/` (shipped) | Custom host path for NFS data (e.g., `/mnt/disk0/nfs`). When set, a hostPath PV (`nfs-data-pv`) and StorageClass `nfs-data` back the NFS server. Set to `""` to use the distribution's default provisioner (`local-path` on K3S, `microk8s-hostpath` on MicroK8s) on the root filesystem |
| `storage_class_name` | `mlstorage` | StorageClass name the Solution Blueprints expect (the NFS provisioner creates it and makes it the default). Do not change unless you also override `storageClassName` in every blueprint |
| `external_nfs_server` | None | External NFS server IP/hostname (when `install_nfs_storage: false`) |
| `external_nfs_path` | None | External NFS export path (e.g., `/exports/k3s`) |
| `external_nfs_storage_class` | `storage_class_name` (`mlstorage`) | StorageClass name to create for external NFS |

> **Tip:** If your root filesystem has limited space, set `nfs_storage_path` to a larger disk (e.g., `/mnt/disk0/nfs`). This creates a hostPath PV on that disk instead of using the distribution's built-in provisioner (`local-path` or `microk8s-hostpath`) on the root filesystem. Model caches can be 30-100GB+ per model.

> **Important:** The `nfs_storage_path` must be on a **local filesystem** (ext4, xfs, etc.), not an NFS mount. NFS Ganesha cannot create exports on top of another NFS filesystem. If your data disk is NFS-mounted (e.g., `/home/user` from a NAS), use a different local path or set `install_nfs_storage: false` and configure `external_nfs_server` to use the existing NFS directly.

##### Local Container Registry (for KMM)

Auto-deployed when `rocm_install_method: "gpu-operator"` to store KMM-built driver images. Override only if needed:

| Parameter | Default | When to Override |
|-----------|---------|------------------|
| `install_local_registry` | Auto (`true` when `rocm_install_method: gpu-operator`) | Optional override, not defined in `configuration.yml`. Set `false` to use an external registry |
| `registry_namespace` | `registry` | Optional override, not defined in `configuration.yml` |
| `registry_storage_size` | `50Gi` | Adjust storage allocation |
| `registry_service_type` | `ClusterIP` | Set `NodePort` for external access (the `:30500` examples in the appendices need this) |
| `registry_node_port` | `30500` | Required when using `NodePort` |

**Example configurations:**

**Option 1: New K3S Cluster** (default)
```yaml
kubernetes_distribution: "k3s"
rocm_install_method: "gpu-operator"
```

**Option 2: New MicroK8s Cluster**
```yaml
kubernetes_distribution: "microk8s"
rocm_install_method: "gpu-operator"
```

**Option 3: Existing Cluster** (with pre-installed drivers)
```yaml
kubernetes_distribution: "k3s"  # or "microk8s"
install_kubernetes: false       # skip the cluster install; kubeconfig/local kubectl setup still run
rocm_install_method: "direct"
```

For a cluster that is neither K3S nor MicroK8s, set `kubernetes_distribution: "external"`, point `kubeconfig_paths.external` at that cluster's kubeconfig on the node, make sure its `kubectl` is on the node's PATH, and run `ansible-playbook site.yml --skip-tags k3s,microk8s --ask-become-pass`.

**Option 4: Custom NFS Path** (use a separate disk for storage)
```yaml
kubernetes_distribution: "k3s"
rocm_install_method: "gpu-operator"
nfs_storage_path: "/mnt/amd/nfs"
```

**Option 5: External NFS Server**
```yaml
kubernetes_distribution: "k3s"
install_nfs_storage: false
rocm_install_method: "direct"
external_nfs_server: "192.168.1.100"
external_nfs_path: "/exports/k3s"
```


---

## 4. Verify Node Access

### 4.1 Method A: Ansible Connectivity Test

Test SSH connectivity to your nodes:

```bash
ansible gpu_nodes -m ping --ask-become-pass
```

Expected output:
```
<node-ip> | SUCCESS => {
    "changed": false,
    "ping": "pong"
}
```

### 4.2 Method B: Manual Verification

Verify the node has required hardware:

```bash
# Check Ubuntu version
cat /etc/os-release | grep VERSION_ID

# Check for AMD GPU
lspci | grep -Ei "amd|ati" | grep -i "processing accelerators\|vga"

# Check memory
free -h

# Check disk space
df -h
```

---

## 5. Install AI/GPU Components

### 5.1 Installation Order

The playbooks install components in dependency order:

```
+------------------------------------------------------------------+
| 01_preflight - System Validation                                 |
|   - Ubuntu version verification (22.04 or 24.04)                 |
|   - AMD GPU hardware detection                                   |
+------------------------------------------------------------------+
                                 |
                                 v
+------------------------------------------------------------------+
| 02_setup_driver - AMD GPU Driver                                 |
|   - AMD apt repository configuration (both methods)              |
|   - amdgpu-dkms kernel driver (rocm_install_method: direct only) |
|   - System reboot (if needed, direct only)                       |
+------------------------------------------------------------------+
                                 |
                                 v
+------------------------------------------------------------------+
| 03_install_k3s / 03_install_microk8s - Kubernetes Cluster        |
|   - K3S or MicroK8s (based on kubernetes_distribution)           |
|   - Helm package manager                                         |
|   - Local kubectl setup (kubeconfig copy)                        |
+------------------------------------------------------------------+
                                 |
                                 v
+------------------------------------------------------------------+
| 04_install_platform - Platform Prerequisites                     |
|   - cert-manager (TLS certificates)                              |
|   - Gateway API CRDs                                             |
+------------------------------------------------------------------+
                                 |
                                 v
+------------------------------------------------------------------+
| 05_install_storage - Storage Layer                               |
|   - NFS server provisioner (or external NFS StorageClass)        |
|   - Local container registry (gpu-operator mode, KMM images)     |
+------------------------------------------------------------------+
                                 |
                                 v
+------------------------------------------------------------------+
| 06_install_gpu_operator - AMD GPU Operator                       |
|   - GPU Operator with KMM (or direct driver mode)                |
|   - DeviceConfig for GPU detection                               |
+------------------------------------------------------------------+
                                 |
                                 v
+------------------------------------------------------------------+
| 07_install_kserve - Inference Platform                           |
|   - KServe controller and CRDs (RawDeployment)                   |
|   - Traefik Ingress with stable hostnames for every model        |
+------------------------------------------------------------------+
                                 |
                                 v
+------------------------------------------------------------------+
| 08_install_aim - AI Model Engine                                 |
|   - AIM Engine CRDs and controller                               |
|   - blueprint namespaces, hf-token and registry secrets          |
+------------------------------------------------------------------+
                                 |
                                 v
+------------------------------------------------------------------+
| 09_validate - Validation summary (runs on every site.yml run)    |
+------------------------------------------------------------------+
```

> **Note:** Storage (05) must complete before GPU Operator (06) when using `rocm_install_method: "gpu-operator"` because KMM requires the local registry for driver images.

### 5.2 Method A: Ansible Playbook (Recommended)

The playbooks are organized as modular steps imported by `site.yml`:

```
site.yml                                   # Main entry point
├── playbooks/01_preflight.yml             # Step 1: System validation
├── playbooks/02_setup_driver.yml          # Step 2: AMD GPU driver
├── playbooks/03_install_k3s.yml           # Step 3a: K3S cluster
├── playbooks/03_install_microk8s.yml      # Step 3b: MicroK8s cluster
├── playbooks/04_install_platform.yml      # Step 4: cert-manager, Gateway API
├── playbooks/05_install_storage.yml       # Step 5: NFS, local registry
├── playbooks/06_install_gpu_operator.yml  # Step 6: AMD GPU Operator
├── playbooks/07_install_kserve.yml        # Step 7: KServe
├── playbooks/08_install_aim.yml           # Step 8: AIM Engine
└── playbooks/09_validate.yml              # Step 9: Validation summary
```

#### Install All Components

```bash
# Step 1: Dry run (preview changes)
./scripts/deploy-dry-run.sh

# Step 2: Full installation
./scripts/deploy.sh
```

`deploy.sh` accepts `-y` (or `--no-prompt`) to skip the confirmation prompt and passes every other argument to `ansible-playbook`. The validation summary (step 9) is tagged `always`, so it runs at the end of every `site.yml` run. On a full run (no `--tags`/`--skip-tags`), `deploy.sh` additionally runs `09_validate.yml` once more as a final check.

**Total time:** ~20-30 minutes (includes potential reboot for drivers)

**What gets configured automatically:**
- Kubernetes cluster (K3S or MicroK8s) with all AI components on the remote GPU node
- `kubectl` installed on the machine running Ansible (if not present)
- The cluster's kubeconfig fetched to the machine running Ansible (not the GPU node), with the server address changed from `127.0.0.1` to the inventory host:
  - K3S: `~/.kube/k3s-aim-config`
  - MicroK8s: `~/.kube/microk8s-aim-config`
- `~/.kube/config` is created from that file **only if it does not exist yet**. An existing `~/.kube/config` is never overwritten
- Instructions displayed to set `KUBECONFIG` environment variable

> **Notes:**
> - The `*-aim-config` file is rewritten on every run of the K3S or MicroK8s playbook (also with `--tags local-kubectl`). Set `setup_local_kubectl: false` to disable all of this.
> - Every host in `inventory.ini` writes the same file, so with several nodes the last host wins. Use one node per run (for example a separate inventory file with `-i`) when you manage several clusters.
> - Because `~/.kube/config` is not replaced, `kubectl` keeps using whatever cluster it already pointed to. The scripts (`deploy-models.sh`, `test-inference.sh`, ...) use your current kubectl configuration too, so run `export KUBECONFIG=~/.kube/<distribution>-aim-config` first.

**After installation, set KUBECONFIG:**
```bash
# For K3S:
export KUBECONFIG=~/.kube/k3s-aim-config

# For MicroK8s:
export KUBECONFIG=~/.kube/microk8s-aim-config

kubectl get nodes
./scripts/deploy-models.sh
```

#### Install Individual Steps

Run specific steps using tags:

```bash
# Run via site.yml with step tags
ansible-playbook site.yml --tags step1 --ask-become-pass  # Pre-flight
ansible-playbook site.yml --tags step2 --ask-become-pass  # Driver setup
ansible-playbook site.yml --tags step3 --ask-become-pass  # K3S or MicroK8s install
ansible-playbook site.yml --tags step4 --ask-become-pass  # Platform
ansible-playbook site.yml --tags step5 --ask-become-pass  # Storage
ansible-playbook site.yml --tags step6 --ask-become-pass  # GPU Operator
ansible-playbook site.yml --tags step7 --ask-become-pass  # KServe
ansible-playbook site.yml --tags step8 --ask-become-pass  # AIM Engine
ansible-playbook site.yml --tags step9 --ask-become-pass  # Validate

# Or run individual playbooks directly
ansible-playbook playbooks/05_install_storage.yml --ask-become-pass
ansible-playbook playbooks/06_install_gpu_operator.yml --ask-become-pass

# Setup local kubectl only (useful for existing clusters)
ansible-playbook playbooks/03_install_k3s.yml --tags local-kubectl --ask-become-pass       # K3S
ansible-playbook playbooks/03_install_microk8s.yml --tags local-kubectl --ask-become-pass  # MicroK8s
```

#### Install by Component Tags

```bash
# Component tags (in dependency order)
./scripts/deploy.sh --tags "preflight"            # Pre-flight checks
./scripts/deploy.sh --tags "driver"               # GPU drivers (may reboot)
./scripts/deploy.sh --tags "k3s"                  # K3S cluster (or "microk8s")
./scripts/deploy.sh --tags "platform"             # cert-manager, Gateway API
./scripts/deploy.sh --tags "storage"              # NFS provisioner, registry
./scripts/deploy.sh --tags "gpu-operator"         # AMD GPU Operator
./scripts/deploy.sh --tags "kserve"               # KServe
./scripts/deploy.sh --tags "aim"                  # AIM Engine

# Skip specific components
# Existing cluster that is neither K3S nor MicroK8s: set kubernetes_distribution: "external"
# (see Section 3.3.3). For an existing K3S/MicroK8s cluster, use install_kubernetes: false instead
ansible-playbook site.yml --skip-tags k3s,microk8s --ask-become-pass
ansible-playbook site.yml --skip-tags driver --ask-become-pass   # Pre-installed drivers
```

**Step timing:**
- **Step 1 (preflight)**: ~1 min
- **Step 2 (driver)**: ~10-15 min (may reboot)
- **Step 3 (k3s)**: ~2-3 min
- **Step 4 (platform)**: ~2-3 min
- **Step 5 (storage)**: ~2-3 min
- **Step 6 (gpu-operator)**: ~3-5 min (KMM build adds 5-15 min)
- **Step 7 (kserve)**: ~2-3 min
- **Step 8 (aim)**: ~3-5 min
- **Step 9 (validate)**: ~1 min

### 5.3 Method B: Manual CLI Installation

For manual installation using direct commands, follow the steps below. Execute each step in order.

> **Scope:** Method B covers the **direct-driver** case only (`rocm_install_method: direct`: the amdgpu driver is installed on the host in Step 1, and the GPU Operator runs with `driver.enable: false`). It does not cover the operator-managed driver flow (KMM driver build, local driver registry, module blacklisting), the multi-NIC routing fixes, firewall rules, or the per-namespace secret preparation that the playbooks perform. **The playbooks (Method A) are the supported installation path.** Use Method B to understand or reproduce individual steps.

#### Pre-flight: Check Current Driver Status

Before installing, check if any AMD GPU driver is already installed:

```bash
# Check if amdgpu kernel module is loaded
lsmod | grep amdgpu

# Check for existing amdgpu-dkms package
dpkg -l | grep amdgpu-dkms

# Check GPU detection
lspci | grep -i "accelerator"
```

If a driver is already installed and you need to reinstall, first remove it:
```bash
sudo apt autoremove amdgpu-dkms
sudo reboot
```

#### Step 1: Install GPU Driver and ROCm

Follow the official AMD documentation:

- **GPU Driver:** https://instinct.docs.amd.com/projects/amdgpu-docs/en/latest/install/detailed-install/package-manager/package-manager-ubuntu.html
- **ROCm:** https://rocm.docs.amd.com/en/latest/install/rocm.html

After installation, reboot the system to load the driver.

#### Step 2: Install Kubernetes (K3S or MicroK8s)

**Option A: K3S**

> Keep the version in sync with `k3s_version` in `vars/versions.yml`.

```bash
# Install K3S
curl -sfL https://get.k3s.io | INSTALL_K3S_VERSION=v1.36.6+k3s1 sh -s - \
  --cluster-cidr=10.42.0.0/16 \
  --service-cidr=10.43.0.0/16

# Wait for K3S to be ready
sudo k3s kubectl get nodes

# Set up kubeconfig for non-root user
mkdir -p ~/.kube
sudo cp /etc/rancher/k3s/k3s.yaml ~/.kube/config
sudo chown $(id -u):$(id -g) ~/.kube/config
chmod 600 ~/.kube/config

# If accessing remotely, update server address (replace with node IP)
# sed -i 's/127.0.0.1/<NODE_IP>/g' ~/.kube/config

export KUBECONFIG=~/.kube/config
echo 'export KUBECONFIG=~/.kube/config' >> ~/.bashrc
```

**Option B: MicroK8s**

```bash
# Install MicroK8s
sudo snap install microk8s --classic --channel=1.36/stable

# Wait for MicroK8s to be ready
sudo microk8s status --wait-ready

# Add user to microk8s group
# (newgrp opens a new shell; when pasting these commands as a script, log out and back in instead)
sudo usermod -a -G microk8s $USER
newgrp microk8s

# MicroK8s ships no plain kubectl; the playbook (04_install_platform.yml) installs
# this wrapper so the kubectl commands in this guide work
printf '#!/bin/sh\nexec microk8s kubectl "$@"\n' | sudo tee /usr/local/bin/kubectl >/dev/null
sudo chmod +x /usr/local/bin/kubectl

# Enable required addons
microk8s enable dns hostpath-storage

# Enable ingress controller (Traefik)
microk8s enable ingress

# Optional: MetalLB, for a LoadBalancer address on Traefik (see microk8s_metallb_range)
# microk8s enable metallb:192.168.1.200-192.168.1.210

# NFS compatibility: recreate the hostpath StorageClass with Immediate binding
# (the playbook does this so the NFS provisioner's volume binds right away)
microk8s kubectl delete sc microk8s-hostpath --ignore-not-found
cat <<'EOF' | microk8s kubectl apply -f -
apiVersion: storage.k8s.io/v1
kind: StorageClass
metadata:
  name: microk8s-hostpath
  annotations:
    storageclass.kubernetes.io/is-default-class: "true"
provisioner: microk8s.io/hostpath
reclaimPolicy: Delete
volumeBindingMode: Immediate
EOF

# Set up kubeconfig
mkdir -p ~/.kube
microk8s config > ~/.kube/config
chmod 600 ~/.kube/config

export KUBECONFIG=~/.kube/config
echo 'export KUBECONFIG=~/.kube/config' >> ~/.bashrc
```

#### Step 3: Install Helm

```bash
curl https://raw.githubusercontent.com/helm/helm/main/scripts/get-helm-3 | bash
```

#### Step 4: Install cert-manager

```bash
# Add Jetstack Helm repository
helm repo add jetstack https://charts.jetstack.io --force-update
helm repo update

# Install cert-manager
helm install cert-manager jetstack/cert-manager \
  --namespace cert-manager \
  --create-namespace \
  --version v1.15.1 \
  --set crds.enabled=true

# Wait for cert-manager to be ready
kubectl wait --for=condition=ready pod \
  -l app.kubernetes.io/instance=cert-manager \
  -n cert-manager --timeout=300s
```

#### Step 5: Install NFS Storage Provisioner

```bash
# Install NFS common utilities
sudo apt install -y nfs-common
sudo systemctl enable --now rpcbind

# Add NFS Ganesha Helm repository
helm repo add nfs-ganesha-server-and-external-provisioner \
  https://kubernetes-sigs.github.io/nfs-ganesha-server-and-external-provisioner/
helm repo update

# Install NFS server provisioner
# For K3S: use local-path, For MicroK8s: use microk8s-hostpath
# (the playbook instead backs the NFS server with a hostPath PV and the
#  "nfs-data" StorageClass when nfs_storage_path is set, as in the shipped
#  vars/configuration.yml)
helm install nfs-server \
  nfs-ganesha-server-and-external-provisioner/nfs-server-provisioner \
  --version 1.8.0 \
  --namespace nfs --create-namespace \
  --set persistence.enabled=true \
  --set persistence.storageClass=local-path \
  --set persistence.size=500Gi \
  --set storageClass.name=mlstorage \
  --set storageClass.defaultClass=true

# Wait for NFS provisioner to be ready
kubectl wait --for=condition=ready pod \
  -l app=nfs-server-provisioner \
  -n nfs --timeout=300s

# Remove default annotation from existing storage class
# K3S: local-path, MicroK8s: microk8s-hostpath
kubectl patch storageclass local-path \
  -p '{"metadata": {"annotations":{"storageclass.kubernetes.io/is-default-class":"false"}}}'
```

#### Step 6: Install AMD GPU Operator

```bash
# Add ROCm Helm repository
helm repo add rocm https://rocm.github.io/gpu-operator
helm repo update

# Install GPU operator
helm install amd-gpu-operator rocm/gpu-operator-charts \
  --namespace kube-amd-gpu \
  --create-namespace \
  --version=v1.5.1

# Wait for the KMM webhook certificate to be issued by cert-manager
kubectl wait --for=condition=Ready certificate/amd-gpu-operator-kmm-serving-cert \
  -n kube-amd-gpu --timeout=120s

# Wait for GPU operator pods to be ready
kubectl wait --for=condition=ready pod \
  -l app.kubernetes.io/instance=amd-gpu-operator \
  -n kube-amd-gpu --timeout=600s
```

Create the DeviceConfig. Until one exists, the operator does not deploy the device plugin, node labeller or metrics exporter, and the GPU checks in [Section 5.4](#54-verify-gpu-detection) fail. The playbook deletes the chart's auto-created `default` DeviceConfig and applies its own, named `gpu-config`. This is the direct-driver variant (`driver.enable: false`):

```bash
kubectl delete deviceconfig default -n kube-amd-gpu --ignore-not-found

cat <<'EOF' | kubectl apply -f -
apiVersion: amd.com/v1alpha1
kind: DeviceConfig
metadata:
  name: gpu-config
  namespace: kube-amd-gpu
spec:
  driver:
    enable: false
  devicePlugin:
    devicePluginImage: docker.io/rocm/k8s-device-plugin:1.31.0.12
    nodeLabellerImage: docker.io/rocm/k8s-device-plugin:labeller-1.31.0.12
  metricsExporter:
    enable: true
    serviceType: "ClusterIP"
    image: docker.io/rocm/device-metrics-exporter:v1.5.1
  selector:
    feature.node.kubernetes.io/amd-gpu: "true"
EOF

# Wait for the DeviceConfig to be Ready
kubectl wait --for=jsonpath='{.status.conditions[?(@.type=="Ready")].status}'=True \
  deviceconfig/gpu-config -n kube-amd-gpu --timeout=300s
```

#### Step 7: Install Gateway API and KServe

**Install Gateway API** (the playbook installs it in `04_install_platform.yml`, and only when the CRDs are missing or older than `gateway_api_version`; K3S's bundled Traefik may already ship them):
```bash
kubectl apply -f https://github.com/kubernetes-sigs/gateway-api/releases/download/v1.5.0/standard-install.yaml

# Wait for CRDs to be established
kubectl wait --for=condition=Established \
  crd httproutes.gateway.networking.k8s.io --timeout=60s
```

**Install KServe:**

```bash
# Create KServe values file
# - deploymentMode: RawDeployment (no Istio/Knative)
# - gateway: KServe creates a Traefik Ingress per InferenceService with a stable host
#   (AIM Engine: <aimservice-name>.<namespace>.local, KServe direct: <isvc-name>-<namespace>.local)
# Quote the heredoc delimiter ('EOF') so the shell leaves the backticks alone.
cat > /tmp/kserve-values.yaml <<'EOF'
kserve:
  controller:
    deploymentMode: RawDeployment
    gateway:
      domain: local
      domainTemplate: '{{ with index .Labels `aim.eai.amd.com/service.name` }}{{ . }}.{{ $.Namespace }}{{ else }}{{ .Name }}-{{ .Namespace }}{{ end }}.{{ .IngressDomain }}'
      disableIstioVirtualHost: true
      ingressGateway:
        enableGatewayApi: false
        className: traefik
  localmodel:
    enabled: false
  inferenceservice:
    resources:
      limits:
        cpu: ""
        memory: ""
      requests:
        cpu: ""
        memory: ""
EOF
# "domain: local" is kserve_ingress_domain in vars/configuration.yml

# Install KServe CRDs (install once; do not "helm upgrade" this chart, because an
# upgrade deletes the ClusterStorageContainer CRD)
helm install kserve-crd oci://ghcr.io/kserve/charts/kserve-crd \
  --namespace kserve \
  --create-namespace \
  --version v0.18.0

# Install KServe controller (re-run with the same command to apply changed values)
helm upgrade --install kserve oci://ghcr.io/kserve/charts/kserve-resources \
  --namespace kserve \
  --version v0.18.0 \
  --values /tmp/kserve-values.yaml

# Wait for the KServe controller to be ready
kubectl wait --for=condition=ready pod -l control-plane=kserve-controller-manager \
  -n kserve --timeout=300s
```

See [Section 6.10](#610-external-access-via-ingress-recommended) for how the hostnames work.

#### Step 8: Install AIM Engine

```bash
# Install AIM Engine CRDs (chart is templated and applied server-side, as in the AIM docs)
helm pull oci://docker.io/amdenterpriseai/aim-engine-crds-chart \
  --version 0.2.7 --untar --untardir /tmp
helm template aim-engine-crds /tmp/aim-engine-crds-chart | kubectl apply --server-side -f -
kubectl wait --for=condition=Established crd --all --timeout=60s
rm -rf /tmp/aim-engine-crds-chart

# Install AIM Engine
helm upgrade --install aim-engine oci://docker.io/amdenterpriseai/aim-engine-chart \
  --version 0.2.7 \
  --namespace aim-system \
  --create-namespace

# Wait for AIM Engine controller to be ready
kubectl wait --for=condition=ready pod \
  -l app.kubernetes.io/name=aim-engine \
  -n aim-system --timeout=300s

# Wait for the default AIMClusterRuntimeConfig to be created (can take a few minutes)
until kubectl get aimclusterruntimeconfig default -n aim-system &>/dev/null; do sleep 5; done

# Patch AIM cluster runtime config for NFS storage
kubectl patch aimclusterruntimeconfig default -n aim-system --type=merge \
  -p '{"spec":{"storage":{"defaultStorageClassName":"mlstorage"}}}'

# Namespace and HuggingFace token for the example model manifests
kubectl create namespace blueprints
kubectl create secret generic hf-token -n blueprints --from-literal=token=<your-huggingface-token>
```

The playbook also adds fallback AMD GPU profiles to the runtime config. When a HuggingFace token is set in `vars/secrets.yml`, it patches `HF_TOKEN` into the runtime config and creates the `hf-token` secret. When Docker Hub credentials are set, it creates the `dockerhub-registry` secret and adds it as `imagePullSecrets` to the `default` service account of each blueprint namespace and to the AIM controller service account. The public `amdenterpriseai/*` images used by the examples need no registry secret; gated models need the `hf-token` secret.

### 5.4 Verify GPU Detection

Run these verification commands regardless of which installation method you used. Run the host commands (`lsmod`, `ls /dev/kfd`, ...) on the GPU node.

```bash
# Check amdgpu kernel module is loaded
lsmod | grep amdgpu
```

Example output:
```
amdgpu              20250624  18
amddrm_ttm_helper      12288  1 amdgpu
amdttm                131072  2 amdgpu,amddrm_ttm_helper
amddrm_buddy           24576  1 amdgpu
```

```bash
# Check driver version
modinfo amdgpu | grep '^version:'
```

Example output:
```
version:        6.19.14.31400000
```

```bash
# Check GPU node labels
kubectl describe node | grep -i "amd.com/gpu"
```

Example output (MI325X with 8 GPUs):
```
Labels:             amd.com/gpu.cu-count=304
                    amd.com/gpu.device-id=74a5
                    amd.com/gpu.driver-version=6.19.14
                    amd.com/gpu.family=AI
                    amd.com/gpu.product-name=AMD_Instinct_MI325_OAM
                    amd.com/gpu.vram=256G
  amd.com/gpu:        8
  amd.com/gpu:        8
```

```bash
# Verify GPU operator pods are running
kubectl get pods -n kube-amd-gpu | grep Running
```

Example output:
```
amd-gpu-operator-...-controller-manager-...   1/1     Running   0          25h
amd-gpu-operator-kmm-controller-...           1/1     Running   0          25h
amd-gpu-operator-kmm-webhook-server-...       1/1     Running   0          25h
gpu-config-device-plugin-...                  1/1     Running   0          29h
gpu-config-metrics-exporter-...               1/1     Running   0          29h
gpu-config-node-labeller-...                  1/1     Running   0          29h
```

```bash
# Verify device files exist
ls -la /dev/kfd /dev/dri/render*
```

### 5.5 Verify AI Components

#### Method A: Ansible Playbook

```bash
ansible-playbook playbooks/validate_ai_components.yml --ask-become-pass
```

Report generated: `reports/ai-components.json`

#### Method B: Manual CLI

```bash
# Check specific components (filter for Running pods)
kubectl get pods -n kube-amd-gpu | grep Running   # GPU Operator
kubectl get pods -n kserve | grep Running         # KServe
kubectl get pods -n nfs                           # NFS storage
kubectl get pods -n aim-system | grep Running     # AIM Engine
kubectl get storageclass                          # Storage classes
```

Example output:
```text
# GPU Operator (kube-amd-gpu namespace)
amd-gpu-operator-...-controller-manager-...   1/1   Running   0   25h
amd-gpu-operator-kmm-controller-...           1/1   Running   0   25h
gpu-config-device-plugin-...                  1/1   Running   0   29h
gpu-config-metrics-exporter-...               1/1   Running   0   29h
gpu-config-node-labeller-...                  1/1   Running   0   29h

# KServe (kserve namespace)
kserve-controller-manager-...   2/2   Running   0   25h

# NFS (nfs namespace)
nfs-server-nfs-server-provisioner-0   1/1   Running   0   25h

# AIM Engine (aim-system namespace)
aim-engine-...-accelerator-detector-cpu-...   1/1   Running   0   25h
aim-engine-...-accelerator-detector-gpu-...   1/1   Running   0   25h
aim-engine-controller-manager-...             1/1   Running   0   25h

# Storage Classes (MicroK8s example; K3S shows local-path instead of microk8s-hostpath)
NAME                          PROVISIONER                                       RECLAIMPOLICY   VOLUMEBINDINGMODE
microk8s-hostpath (default)   microk8s.io/hostpath                              Delete          Immediate
mlstorage (default)           cluster.local/nfs-server-nfs-server-provisioner   Delete          Immediate
nfs-data                      kubernetes.io/no-provisioner                      Delete          Immediate
```

`mlstorage` is the NFS-backed class the models use. `nfs-data` exists only when `nfs_storage_path` is set. In that case the playbook leaves the base class (`local-path` or `microk8s-hostpath`) marked default as well, as shown above. When two classes are marked default, Kubernetes picks the most recently created one, which is `mlstorage`. With `nfs_storage_path` empty, the base class's default mark is removed.

```bash
# Verify AIM Engine CRDs
kubectl get crds | grep aim.eai.amd.com
```

Expected CRDs (AIM Engine 0.2.7, 15 in total):
```
aimartifacts.aim.eai.amd.com
aimclustermodels.aim.eai.amd.com
aimclustermodelsources.aim.eai.amd.com
aimclusterprofiles.aim.eai.amd.com
aimclusterprofilesets.aim.eai.amd.com
aimclusterruntimeconfigs.aim.eai.amd.com
aimclusterservicetemplates.aim.eai.amd.com
aimmodels.aim.eai.amd.com
aimprofilecaches.aim.eai.amd.com
aimprofiles.aim.eai.amd.com
aimprofilesets.aim.eai.amd.com
aimruntimeconfigs.aim.eai.amd.com
aimservices.aim.eai.amd.com
aimservicetemplates.aim.eai.amd.com
aimtemplatecaches.aim.eai.amd.com
```

```bash
# Check KServe configuration (should show RawDeployment)
kubectl get configmap -n kserve inferenceservice-config -o jsonpath='{.data.deploy}'
```

Expected output:
```
{
  "defaultDeploymentMode": "RawDeployment"
}
```

---

## 6. Configure AI Workloads for Model Deployment

### 6.1 Overview

After infrastructure installation, both **AIM Engine** and **KServe** are available. You can deploy models using either method, or mix both on the same cluster.

| Mode | How it works | Best for |
|------|-------------|----------|
| **AIM Engine** | AIM Engine operator manages everything (AIMService CRD) | Recommended - auto-resolves GPU count, caches weights via NFS |
| **KServe Direct** | Direct KServe InferenceService (no AIM Engine) | When you need full control over the serving spec |

### 6.2 Deploy Models - Interactive Menu (Recommended)

After running `./scripts/deploy.sh`, you can deploy models from your local machine. The deployment script automatically:
- Installs `kubectl` on the machine running Ansible (if not present)
- Copies the kubeconfig to `~/.kube/<distribution>-aim-config` with the correct remote server URL
- Creates `~/.kube/config` from it only if that file does not exist yet; otherwise run `export KUBECONFIG=~/.kube/k3s-aim-config` (or `microk8s-aim-config`) first

**Deploy a model with one command:**

```bash
./scripts/deploy-models.sh
```

This will:
1. Show a main menu (Deploy / List / Delete)
2. Ask you to choose a deployment method (AIM Engine or KServe)
3. Offer to create the `hf-token` secret in the `blueprints` namespace if it does not exist (press Enter to skip), and for KServe create the shared `model-cache` PVC
4. Display available models from pre-configured YAMLs
5. Deploy the selected model and wait for it to be ready

Example session:

```
==========================================
  AIM Model Deployment
==========================================

What would you like to do?

  1) Deploy a new model
  2) List current deployments
  3) Delete a deployment
  4) Exit

  Choice [1-4]: 1

Select deployment method:

  1) aim-engine  - Recommended, auto-manages GPU/caching
  2) kserve      - Direct KServe, full control over spec

  Method [1/2] (default: 1): 1

  ✓ Selected: aim-engine

  (if hf-token is missing: "Enter HF token (or press Enter to skip):")

Available models (aim-engine):

  1) google-gemma-3-27b        (27B)
  2) meta-llama-3-3-70b        (70B) [requires HF token]
  3) mistral-small-3-2-24b     (24B)
  4) openai-gpt-oss-120b       (120B)
  5) openai-gpt-oss-20b        (20B)

  Select model [1-5]: 5

  ✓ Selected: openai-gpt-oss-20b

Deploying openai-gpt-oss-20b via aim-engine...
```

### 6.3 Deploy Models - YAML Files

Pre-configured YAML files are available in two directories:

| Directory | Method | Description |
|-----------|--------|-------------|
| `examples/aim-engine-model-deployments/` | AIM Engine | Simple AIMService CRDs |
| `examples/kserve-model-deployments/` | KServe Direct | ServingRuntime + InferenceService |

#### Available Models

| Model | Size | AIM Engine | KServe |
|-------|------|------------|--------|
| OpenAI GPT-OSS 20B | 20B | `openai-gpt-oss-20b.yaml` | `openai-gpt-oss-20b.yaml` |
| OpenAI GPT-OSS 120B | 120B | `openai-gpt-oss-120b.yaml` | `openai-gpt-oss-120b.yaml` |
| Meta Llama 3.3 70B | 70B | `meta-llama-3-3-70b.yaml` | `meta-llama-3-3-70b.yaml` |
| Mistral Small 3.2 24B | 24B | `mistral-small-3-2-24b.yaml` | `mistral-small-3-2-24b.yaml` |
| Google Gemma 3 27B | 27B | `google-gemma-3-27b.yaml` | `google-gemma-3-27b.yaml` |

### 6.4 Deploy via AIM Engine (YAML)

AIM Engine is the recommended method - it auto-resolves GPU requirements and manages model caching.

#### Step 1: Create Required Secrets

The AIM Engine example manifests deploy into the `blueprints` namespace. The infra playbooks
create that namespace and, when tokens are set in `vars/secrets.yml`, the `hf-token` and
`dockerhub-registry` secrets in it. Check with `kubectl get secret -n blueprints`; create them
manually only if they are missing.

**HuggingFace Token** (required for Llama, the example `deploy-models.sh` marks `[requires HF token]`; recommended for the other models):

```bash
kubectl create secret generic hf-token -n blueprints \
  --from-literal=token=<your-huggingface-token>
```

**Docker Hub Registry Secret** (optional, avoids anonymous Docker Hub pull rate limits):

```bash
kubectl create secret docker-registry dockerhub-registry -n blueprints \
  --docker-server=docker.io \
  --docker-username=<your-dockerhub-username> \
  --docker-password=<your-dockerhub-token>
kubectl patch serviceaccount default -n blueprints \
  -p '{"imagePullSecrets": [{"name": "dockerhub-registry"}]}'
```

> **Note:** Both AIM Engine and KServe example YAMLs use public AMD images (`amdenterpriseai/*`) and do not require a registry secret.

#### Step 2: Deploy the Model

```bash
# Deploy OpenAI GPT-OSS 20B
kubectl apply -f examples/aim-engine-model-deployments/openai-gpt-oss-20b.yaml

# Or deploy Meta Llama (requires HF token)
kubectl apply -f examples/aim-engine-model-deployments/meta-llama-3-3-70b.yaml
```

#### Step 3: Monitor Deployment

```bash
# Watch AIMService status
kubectl get aimservice -n blueprints -w

# Check the underlying InferenceService (created by AIM Engine)
kubectl get inferenceservice -n blueprints
```

**AIMService Status Lifecycle:**

| Status | Description |
|--------|-------------|
| `Failed (ProfileNotFound)` | **Transient** - AIM is discovering profiles for your GPU. Wait 2-5 minutes. |
| `Starting` | Profile resolved, creating InferenceService and predictor pod |
| `Pending` | InferenceService created, model downloading or loading |
| `Running` | Model serving requests (the `Ready` condition is also `True`) |

> **Note:** `deploy-models.sh` stops waiting as soon as it sees `Failed`. If it reports `ProfileNotFound`, wait a few minutes and watch `kubectl get aimservice -n blueprints -w`, or run `./examples/test-inference.sh <model-name>`, which keeps waiting.

> **Note (AIM Engine 0.2.6 and earlier):** If AIMService stays at `Starting` after its model cache is ready (check `kubectl get aimprofilecache -n blueprints`), force a reconcile (any annotation change triggers one). This blueprint installs 0.2.7, which fixes this (see Appendix A):
> ```bash
> kubectl annotate aimservice <name> -n blueprints aim.eai.amd.com/reconcile=$(date +%s) --overwrite
> ```

### 6.5 Deploy via KServe Direct (YAML)

Use KServe Direct when you need full control over the deployment spec.

> **Important:** KServe direct deployments use AIM runtime images that bundle vLLM with pre-configured profiles. The example YAMLs use public `amdenterpriseai/*` images (version 0.11.1; Gemma uses 0.13.0) which are compatible with the bundled profiles. Using mismatched image versions may cause vLLM argument errors.

#### Step 1: Create Model Cache PVC

```bash
kubectl apply -f examples/kserve-model-deployments/model-cache-pvc.yaml
```

All KServe direct models mount this shared PVC at `/workspace/model-cache`, so weights are downloaded once and survive pod restarts. AIM Engine deployments do not need it.

#### Step 2: Create HuggingFace Token Secret (if needed)

Skip this step if the infra playbooks already created `hf-token` in the `blueprints` namespace (`kubectl get secret -n blueprints`).

```bash
kubectl create secret generic hf-token -n blueprints \
  --from-literal=token=<your-huggingface-token>
```

#### Step 3: Deploy the Model

```bash
kubectl apply -f examples/kserve-model-deployments/openai-gpt-oss-20b.yaml
```

#### Step 4: Monitor Deployment

```bash
kubectl get inferenceservice -n blueprints -w

# View vLLM startup logs
kubectl logs -n blueprints -l serving.kserve.io/inferenceservice=<model-name> -c kserve-container -f
```

#### Troubleshooting: vLLM Argument Errors

If the predictor pod fails with errors like `unrecognized arguments: --swap-space`, the AIM runtime image version doesn't match the profile's vLLM arguments.

**Fix:** Ensure the YAML uses the image versions of the example YAMLs (`amdenterpriseai/*:0.11.1`; `0.13.0` for Gemma), or update the image to match the profile version.

### 6.6 NFS Storage for Model Cache

AIM containers download model weights on first boot. NFS storage persists these across restarts.

The NFS storage provisioner was installed in [Step 5](#step-5-install-nfs-storage-provisioner) (playbook `05_install_storage.yml`). Verify it's working:

```bash
# Check the mlstorage class exists and is marked (default)
kubectl get storageclass

# Example output (MicroK8s with nfs_storage_path set; K3S shows local-path instead of microk8s-hostpath):
NAME                          PROVISIONER                                       RECLAIMPOLICY   VOLUMEBINDINGMODE   ALLOWVOLUMEEXPANSION   AGE
microk8s-hostpath (default)   microk8s.io/hostpath                              Delete          Immediate           false                  25h
mlstorage (default)           cluster.local/nfs-server-nfs-server-provisioner   Delete          Immediate           true                   25h
nfs-data                      kubernetes.io/no-provisioner                      Delete          Immediate           false                  25h
```

### 6.7 Monitor Deployment

```bash
# Both the AIM Engine and the KServe example manifests deploy into "blueprints"
NS=blueprints

# Watch AIMService status (AIM Engine deployments)
kubectl get aimservice -n $NS -w

# Watch InferenceService status (both methods create one)
kubectl get inferenceservice -n $NS -w

# Check predictor pods
kubectl get pods -n $NS

# View logs (model loading can take 15-30 minutes on first boot)
# KServe direct: select by InferenceService name
kubectl logs -n $NS -l serving.kserve.io/inferenceservice=openai-gpt-oss-20b -c kserve-container -f
# AIM Engine: the InferenceService name has a hash suffix; select by the AIMService label
kubectl logs -n $NS -l aim.eai.amd.com/service.name=openai-gpt-oss-20b,component=predictor -c kserve-container -f
```

### 6.8 First Boot Timeline

| Phase | Duration | Activity |
|-------|----------|----------|
| Pod Scheduling | 1-2 min | GPU resources allocated |
| Model Download | 10-20 min | Weights downloaded from HuggingFace |
| Model Loading | 5-10 min | Model loaded into GPU memory |
| Ready | - | Model serving requests |

**Subsequent restarts**: 3-5 minutes (cached weights)

### 6.9 Test Model Endpoint

#### Quick Test: `test-inference.sh`

Waits for the model to be ready, then sends `/v1/models` and a chat completion through the Traefik ingress (falling back to `kubectl port-forward`). It works for both AIM Engine and KServe direct deployments and exits non-zero on failure:

```bash
# Usage: ./examples/test-inference.sh <model-name> [namespace]   (needs jq)
# <model-name> is the metadata.name in the example YAML (run without arguments to list models)
./examples/test-inference.sh google-gemma-3-27b          # AIM Engine
./examples/test-inference.sh meta-llama-3-3-70b          # KServe direct

# Optional: NODE_IP (default: host of your kubeconfig server), INGRESS_PORT, METHOD, TIMEOUT
# (NODE_IP and INGRESS_PORT apply to the ingress method only)
NODE_IP=10.0.0.5 METHOD=ingress ./examples/test-inference.sh google-gemma-3-27b
METHOD=port-forward ./examples/test-inference.sh google-gemma-3-27b
```

#### Option A: Using the Access Script

```bash
# First, find your service name
kubectl get svc -n blueprints

# Local access only (from this machine)
./scripts/provision-inference-endpoint.sh <service-name> blueprints 8080 local

# External access (from any machine on the network; binds 0.0.0.0)
./scripts/provision-inference-endpoint.sh <service-name> blueprints 8080 external

# Examples (defaults: namespace "blueprints", port 8080, access type "external"):
./scripts/provision-inference-endpoint.sh google-gemma-3-27b-<hash>-predictor blueprints
./scripts/provision-inference-endpoint.sh mistral-small-3-2-24b-predictor blueprints 8080 external
```

The script will:
- Verify the service exists
- Start port forwarding to the service
- Display connection info and test commands

#### Option B: Manual Port Forwarding

```bash
NS=blueprints

# List predictor services to find your model's service name
kubectl get svc -n $NS | grep predictor

# Port forward to access locally
# KServe direct: <model-name>-predictor
# AIM Engine:    <model-name>-<hash>-predictor (use the name printed by the command above)
MODEL_SVC=<model-name>-predictor
kubectl port-forward -n $NS svc/${MODEL_SVC} 8080:80

# For external access, bind to all interfaces
kubectl port-forward -n $NS --address 0.0.0.0 svc/${MODEL_SVC} 8080:80

# If accessing from outside, allow the port through firewall
sudo ufw allow 8080/tcp
```

#### Test the Endpoint

```bash
# Check available models
curl http://localhost:8080/v1/models

# Send a chat request
curl http://localhost:8080/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{
    "model": "openai/gpt-oss-20b",
    "messages": [{"role": "user", "content": "Hello, how are you?"}],
    "max_tokens": 100
  }'
```

### 6.10 External Access via Ingress (Recommended)

For production-like access with custom hostnames, use Traefik Ingress instead of port-forwarding.

#### Ingress Controller

Both K3S and MicroK8s support Traefik as the ingress controller:

| Distribution | Traefik Setup | LoadBalancer |
|--------------|---------------|--------------|
| **K3S** | Built-in (automatic) | ServiceLB (built-in) |
| **MicroK8s** | `ingress` addon (enabled by the playbook via `microk8s_addons`) | MetalLB (enabled by the playbook when `microk8s_metallb_range` is set) |

> **Note for MicroK8s**: The `traefik` community addon is deprecated. Use `microk8s enable ingress` instead, which installs Traefik in the `ingress` namespace with IngressClasses `public` (default), `traefik`, and `nginx`.

#### Ingress Configuration

KServe creates the Ingress for every InferenceService automatically. No manual Service or Ingress is needed in the model YAMLs. Step 7 (`07_install_kserve.yml`) sets these through the KServe Helm values. The chart renders them into the `ingress` key of the `kserve/inferenceservice-config` ConfigMap:

| Setting | Value | Source |
|---------|-------|--------|
| `ingressClassName` | `traefik` | Fixed in `07_install_kserve.yml` (Traefik is the only supported ingress controller) |
| `ingressDomain` | `local` | `kserve_ingress_domain` in `vars/configuration.yml` |
| `domainTemplate` | Label-based (see below) | `07_install_kserve.yml` |

The hostname is built as follows:

| Deployment | Hostname | Example |
|------------|----------|---------|
| **AIM Engine** (`examples/aim-engine-model-deployments/`) | `<aimservice-name>.<namespace>.<domain>` | `google-gemma-3-27b.blueprints.local` |
| **KServe Direct** (`examples/kserve-model-deployments/`) | `<isvc-name>-<namespace>.<domain>` | `mistral-small-3-2-24b-blueprints.local` |

AIM Engine names its InferenceService with a hash suffix, for example `google-gemma-3-27b-cd84335b`. That suffix changes between deployments. The template uses the InferenceService's stable `aim.eai.amd.com/service.name` label instead, so the hostname stays the same. Both forms include the namespace, so the same model name deployed in two namespaces gets distinct hostnames. AIM Engine uses `.` and KServe Direct uses `-` before the namespace, so an AIM Engine and a KServe Direct deployment of the same model in the same namespace do not collide either.

> **Why not the KServe default?** By default KServe creates Ingresses with class `istio` and hosts under `example.com`. Without Istio, no controller serves them, and their ADDRESS stays empty.

#### Deploy Model with Ingress

```bash
# KServe direct deployment
kubectl apply -f examples/kserve-model-deployments/mistral-small-3-2-24b.yaml

# AIM Engine deployment
kubectl apply -f examples/aim-engine-model-deployments/google-gemma-3-27b.yaml

# Verify the Ingress KServe created
kubectl get ingress -n blueprints

# The hostname is also shown as the InferenceService URL
kubectl get inferenceservice -A
```

#### Configure Local DNS

Add entries to `/etc/hosts` (Linux/Mac) or `C:\Windows\System32\drivers\etc\hosts` (Windows):

```bash
# Get node IP
kubectl get nodes -o wide

# Add to /etc/hosts (replace with your node IP)
# one line per node IP; list the hostnames of the models you deployed (see Available Hostnames below)
<node-ip>  google-gemma-3-27b.blueprints.local openai-gpt-oss-20b.blueprints.local mistral-small-3-2-24b-blueprints.local
```

#### Test Ingress Endpoints

**Option 1: Without /etc/hosts (using Host header)**

```bash
# Get the ingress controller service port
# K3S:
NODE_IP=<your-node-ip>
PORT=$(kubectl get svc -n kube-system traefik -o jsonpath='{.spec.ports[?(@.name=="web")].nodePort}')

# MicroK8s:
NODE_IP=<your-node-ip>
PORT=$(kubectl get svc -n ingress traefik -o jsonpath='{.spec.ports[?(@.name=="web")].nodePort}')

# List models (pass hostname via Host header)
curl -H "Host: openai-gpt-oss-20b.blueprints.local" http://${NODE_IP}:${PORT}/v1/models

# Chat completion
curl -H "Host: openai-gpt-oss-20b.blueprints.local" http://${NODE_IP}:${PORT}/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{
    "model": "openai/gpt-oss-20b",
    "messages": [{"role": "user", "content": "Hello!"}],
    "max_tokens": 50
  }'
```

**Option 2: With /etc/hosts configured**

```bash
# List models
curl http://google-gemma-3-27b.blueprints.local/v1/models      # AIM Engine
curl http://mistral-small-3-2-24b-blueprints.local/v1/models   # KServe direct

# Chat completion
curl http://google-gemma-3-27b.blueprints.local/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{
    "model": "google/gemma-3-27b-it",
    "messages": [{"role": "user", "content": "Hello!"}],
    "max_tokens": 50
  }'
```

#### Available Hostnames

| Model | AIM Engine Hostname | KServe Direct Hostname |
|-------|---------------------|------------------------|
| Gemma 27B | `google-gemma-3-27b.blueprints.local` | `google-gemma-3-27b-blueprints.local` |
| Mistral 24B | `mistral-small-3-2-24b.blueprints.local` | `mistral-small-3-2-24b-blueprints.local` |
| GPT-OSS 20B | `openai-gpt-oss-20b.blueprints.local` | `openai-gpt-oss-20b-blueprints.local` |
| GPT-OSS 120B | `openai-gpt-oss-120b.blueprints.local` | `openai-gpt-oss-120b-blueprints.local` |
| Llama 70B | `meta-llama-3-3-70b.blueprints.local` | `meta-llama-3-3-70b-blueprints.local` |

The `.local` suffix comes from `kserve_ingress_domain`.

#### Troubleshooting Ingress

```bash
# Check Traefik is running
# K3S: kube-system namespace
kubectl get pods -n kube-system | grep traefik
# MicroK8s: ingress namespace
kubectl get pods -n ingress | grep traefik

# Check Traefik has external IP
# K3S:
kubectl get svc -n kube-system traefik
# MicroK8s:
kubectl get svc -n ingress traefik

# Check IngressClass exists
kubectl get ingressclass

# Check Ingress has ADDRESS assigned
kubectl get ingress -A

# If ADDRESS is empty, the ingress controller may not be enabled
# (MicroK8s: check that "ingress" is in microk8s_addons, or run: microk8s enable ingress)

# Test with explicit Host header and NodePort (MicroK8s without MetalLB)
# Get NodePort: kubectl get svc -n ingress traefik
curl -H "Host: google-gemma-3-27b.blueprints.local" http://<node-ip>:<nodeport>/v1/models

# Check Traefik logs
# K3S:
kubectl logs -n kube-system -l app.kubernetes.io/name=traefik --tail=50
# MicroK8s:
kubectl logs -n ingress -l app.kubernetes.io/name=traefik --tail=50
```

**Ingress has class `istio` or a host under `example.com`:** the KServe ingress configuration was not applied, or the InferenceService was created before it was. Check the configuration, then delete the Ingress. KServe recreates it with the current settings.

```bash
kubectl get configmap inferenceservice-config -n kserve -o jsonpath='{.data.ingress}' | jq '{ingressClassName, ingressDomain, domainTemplate}'

# Re-apply the configuration if needed
ansible-playbook playbooks/07_install_kserve.yml --tags kserve --ask-become-pass

# Recreate the Ingress for an existing InferenceService
kubectl delete ingress <isvc-name> -n <namespace>
```

### 6.11 Validate AIM Deployments

```bash
ansible-playbook playbooks/validate_aim_deployment.yml --ask-become-pass
```

Or validate manually:

```bash
# Check AIM services
kubectl get aimservice -A

# Check inference services
kubectl get inferenceservice -A

# Check AIM cluster runtime config
kubectl get aimclusterruntimeconfig -A
```

---

## 7. Validation and Report Generation

### 7.1 Overview

The validation framework provides comprehensive health checks and generates reports for the deployed AI stack. Reports are generated in HTML, Markdown and JSON formats in the `reports/` directory.
The validation framework checks the components of the distribution set in `kubernetes_distribution` (K3S or MicroK8s). Optional components like metrics-server are marked as "OPTIONAL" rather than failing validation.

### 7.2 Quick Validation

```bash
# Full stack validation (cluster, AI components, deployments)
./scripts/validate-stack.sh

# With GPU metrics (requires port-forward)
./scripts/validate-stack.sh --gpu-metrics
```

### 7.3 Individual Validation Playbooks

```bash
# Cluster health (K3S or MicroK8s)
ansible-playbook playbooks/validate_cluster.yml --ask-become-pass

# AI/GPU components (GPU Operator, KServe, AIM Engine)
ansible-playbook playbooks/validate_ai_components.yml --ask-become-pass

# AIM deployments (models, services)
ansible-playbook playbooks/validate_aim_deployment.yml --ask-become-pass

# GPU metrics validation (requires port-forward)
ansible-playbook playbooks/validate_gpu_metrics.yml --ask-become-pass
```

### 7.4 GPU Metrics Validation

GPU metrics require port-forwarding to the metrics exporter:

```bash
# Terminal 1, ON THE GPU NODE (the playbook queries localhost:5000 on the node,
# not on the Ansible controller; run it locally only with a localhost inventory)
kubectl port-forward -n kube-amd-gpu svc/gpu-config-metrics-exporter 5000:5000

# Terminal 2: Run validation
ansible-playbook playbooks/validate_gpu_metrics.yml --ask-become-pass
```

### 7.5 Generated Reports

| Report | Location | Contents |
|--------|----------|----------|
| Stack Validation | `reports/stack-validation-*.html` | Cluster, components, deployments |
| Stack Validation | `reports/stack-validation-*.md` | Markdown version |
| Stack Validation | `reports/stack-validation-*.json` | JSON data for automation |
| Cluster Status | `reports/cluster-status.json` | Cluster health JSON |
| AI Components | `reports/ai-components.json` | Component status JSON |
| AIM Deployment | `reports/aim-deployment.json` | Model deployment status JSON |
| GPU Metrics | `reports/gpu-metrics.json`, `.md`, `.html` | Per-GPU metrics (only with `./scripts/validate-stack.sh --gpu-metrics` or `validate_gpu_metrics.yml`) |

### 7.6 Validation Tags

Only `validate_ai_components.yml` has tags: `all`, `gpu`, `gpu-operator`, `rocm`, `platform`, `certmgr`, `gateway`, `storage`, `nfs`, `kserve`, `aim`. The cluster, AIM deployment and GPU metrics playbooks have none. A run with `--tags` executes only the matching checks: it prints no summary and does not write `reports/ai-components.json`. Run the playbooks individually instead:

```bash
# Validate one AI component
ansible-playbook playbooks/validate_ai_components.yml --tags kserve --ask-become-pass
ansible-playbook playbooks/validate_ai_components.yml --tags gpu,nfs --ask-become-pass

# Validate by category (no tags: run the playbook)
ansible-playbook playbooks/validate_cluster.yml --ask-become-pass
ansible-playbook playbooks/validate_aim_deployment.yml --ask-become-pass
```

### 7.7 Report Contents

The stack validation report (`reports/stack-validation-*.html|md|json`) contains:

**Executive Summary** - health of the cluster, the AI components and the AIM deployments.

**Cluster Information:**
- Node status and resource availability
- K3S or MicroK8s version
- Pod statistics and component status

**AI/GPU Components:**
- GPU driver, GPU Operator (DeviceConfig)
- cert-manager and Gateway API
- KServe controller
- NFS storage
- AIM Engine controller and CRDs

**AIM Deployments:**
- AIMModels, AIMServices and InferenceServices
- Predictor pod status and software versions

**Recommendations / Validation Commands** - suggested follow-up checks (Markdown report only).

The separate GPU metrics report (`reports/gpu-metrics.*`) adds per-GPU VRAM, temperature (°C), power draw and cap (W), GPU and memory controller utilization (%), clocks and ECC error counts (see Appendix E.4).

---

## Appendix

### A. Troubleshooting

#### GPU Not Detected

```bash
# Check if AMD GPU accelerators are present
lspci | grep -i "accelerator"

# Example output (8x MI325X):
# 05:00.0 Processing accelerators: Advanced Micro Devices, Inc. [AMD/ATI] Device 74a5
# 15:00.0 Processing accelerators: Advanced Micro Devices, Inc. [AMD/ATI] Device 74a5
# ...

# Check kernel driver
lsmod | grep amdgpu

# Check device files
ls -l /dev/kfd /dev/dri/

# Example output:
# crw-rw-rw- 1 root render 511, 0 Sep  2 22:54 /dev/kfd
# /dev/dri/:
# crw-rw---- 1 root video  226,   0 Sep  2 22:54 card0
# crw-rw-rw- 1 root render 226, 128 Sep  2 22:54 renderD128
# ...

# Check GPU operator logs
kubectl logs -n kube-amd-gpu -l app.kubernetes.io/instance=amd-gpu-operator --tail=50
```

#### Device Plugin Not Running

```bash
# Check daemonsets
kubectl get daemonset -n kube-amd-gpu

# Example output:
# NAME                      DESIRED   CURRENT   READY   UP-TO-DATE   AVAILABLE   NODE SELECTOR
# gpu-config-device-plugin     1         1         1       1            1           feature.node.kubernetes.io/amd-gpu=true,kmm.node.kubernetes.io/kube-amd-gpu.gpu-config.ready=
# gpu-config-metrics-exporter  1         1         1       1            1           feature.node.kubernetes.io/amd-gpu=true,kmm.node.kubernetes.io/kube-amd-gpu.gpu-config.ready=
# gpu-config-node-labeller     1         1         1       1            1           feature.node.kubernetes.io/amd-gpu=true

# View all DeviceConfigs
kubectl get deviceconfig -n kube-amd-gpu

# Check DeviceConfig status
kubectl describe deviceconfig gpu-config -n kube-amd-gpu

# If vGPU, the selector must match the vGPU node label. Either pass
#   -e deviceconfig_selector_key=feature.node.kubernetes.io/amd-vgpu -e deviceconfig_selector_value=true
# when re-running the GPU operator playbook (these are template defaults, not
# defined in vars/configuration.yml), or patch the DeviceConfig manually:
kubectl patch deviceconfig gpu-config -n kube-amd-gpu --type=json \
  -p '[{"op": "replace", "path": "/spec/selector", "value": {"feature.node.kubernetes.io/amd-vgpu": "true"}}]'
```

#### Model Deployment Stuck

```bash
# Check InferenceService status
kubectl describe isvc <model-name> -n blueprints

# Check predictor pod events
kubectl describe pod -n blueprints -l serving.kserve.io/inferenceservice=<model-name>

# Check if GPU is available
kubectl describe node | grep -A 10 "Allocated resources"

# Example output:
# Allocated resources:
#   Resource           Requests          Limits
#   --------           --------          ------
#   cpu                13335m (5%)       4200m (1%)
#   memory             103166240Ki (6%)  168534730Ki (10%)
#   amd.com/gpu        3                 3
```

#### AIMService Stuck in "Starting" or "Failed" Status

Affects AIM Engine 0.2.6 and earlier; this blueprint installs 0.2.7 (see the version note below). The AIM controller may not automatically re-reconcile when dependent resources (ProfileCache, Artifacts) become ready. This can cause the AIMService to remain in `Starting` or `Failed` status even after all prerequisites are ready.

**Symptoms:**
```bash
kubectl get aimservice -n blueprints
# NAME                 STATUS     MODEL   PROFILE   REPLICAS   AGE
# google-gemma-3-27b   Starting   ...     ...       1          30m

# ProfileCache is Ready but AIMService doesn't see it
kubectl get aimprofilecache -n blueprints
# NAME                        STATUS   AGE
# google-gemma-3-27b-cache    Ready    25m
```

**Solution - Force reconciliation:**
```bash
kubectl annotate aimservice <name> -n blueprints aim.eai.amd.com/reconcile=$(date +%s) --overwrite
```

This triggers the controller to re-evaluate the AIMService and create the InferenceService if all dependencies are ready.

> **Version note:** AIM Engine 0.2.7 lists this as fixed in its
> [changelog](https://github.com/amd-enterprise-ai/aim-engine/blob/main/CHANGELOG.md):
> "Services deployed by image (`spec.model.image`) no longer get stuck in `Starting` after their
> model cache is ready". On 0.2.6 and earlier, use the annotation above.

#### KServe InferenceService Not Ready

**View vLLM execution command:**

The AIM runtime logs the full vLLM command and environment variables before starting:

```bash
# View the vLLM command being executed
kubectl logs -n blueprints <predictor-pod> | grep -A2 'Execution Command'

# View selected profile
kubectl logs -n blueprints <predictor-pod> | grep 'Selected profile'

# View environment variables
kubectl logs -n blueprints <predictor-pod> | grep 'Set env var'
```

**Pod crash-looping with `AIM_PROFILE_ID` error:**

The AIM image could not select a profile for the GPU. Set `AIM_PROFILE_ID` in the container env (valid values are printed in the pod logs on first crash), or set `AIM_ALLOW_UNOPTIMIZED=true` as the KServe example YAMLs do.

**Pod stuck loading / startup probe killing it:**

Large models (32B+) can take 15-30 min on first boot (download plus loading, see Section 6.8). The startup probe in the KServe examples allows 60 min (`periodSeconds: 20`, `failureThreshold: 180`). If still restarting:

```bash
# Check for incomplete weight cache
kubectl exec -n blueprints <pod-name> -c kserve-container -- \
  find /workspace/model-cache/hub -name "*.safetensors" | wc -l

# Check expected weight count for your model. If less, delete cache and restart:
kubectl exec -n blueprints <pod-name> -c kserve-container -- \
  rm -rf /workspace/model-cache/hub/models--<model-org>--<model-name>
kubectl delete pod -n blueprints <pod-name>
```

#### Aiter JIT Cache Mismatch (GLIBCXX Error)

When reusing a model-cache PVC across different container images or systems, the aiter JIT-compiled modules may be incompatible:

```
ImportError: /lib/x86_64-linux-gnu/libstdc++.so.6: version `GLIBCXX_3.4.31' not found
(required by /workspace/model-cache/.aiter/module_aiter_enum.so)
```

**Solution - Clear the stale aiter cache:**

```bash
# Clear aiter cache from the running pod
kubectl exec <pod-name> -c kserve-container -n blueprints -- rm -rf /workspace/model-cache/.aiter

# Restart the pod
kubectl delete pod <pod-name> -n blueprints
```

The container will recompile the aiter modules on startup using the correct libraries.

#### GPU Memory Not Released (Zombie Process)

After a pod crash or unclean shutdown, GPU memory may remain allocated by orphaned/zombie processes, causing new pods to fail with "insufficient VRAM" errors.

> **Note:** `amd-smi`, `rocm-smi` and `rocminfo` are host ROCm userspace tools. The playbooks do not install them; without them, use the metrics exporter (Appendix E).

**Diagnose:**
```bash
# Check GPU processes
amd-smi process

# Look for zombie processes
ps aux | grep -E "VLLM|python.*vllm" | grep -E "defunct|Z"
```

**Solution - Reset the GPU:**
```bash
# Reset specific GPU (e.g., GPU 1)
sudo amd-smi reset -g 1 -G

# Verify memory is released
amd-smi monitor -m
```

> **Warning**: GPU reset affects the entire driver stack. Resetting ANY GPU will likely crash processes on ALL GPUs. Only perform GPU reset when no critical workloads are running, or be prepared for all GPU pods to restart.

> **Note**: Zombie processes (`<defunct>`) cannot be killed directly - they're already dead but holding resources. GPU reset releases the memory without requiring a node reboot.

#### kubectl Not Found After Switching Distributions

When switching between K3S and MicroK8s (e.g., `kubernetes_distribution: "microk8s"` → `"k3s"`), the old kubectl wrapper may persist:

```
-bash: /snap/bin/microk8s: No such file or directory
# or
kubectl: command not found
```

**Solution:**

```bash
# Drop the MicroK8s kubectl alias in the current shell and clear bash's command cache
unalias kubectl 2>/dev/null; hash -r

# Or log out and log back in

# Verify kubectl points to correct binary
which kubectl
# K3S: /usr/local/bin/kubectl -> /usr/local/bin/k3s
# MicroK8s: /usr/local/bin/kubectl (wrapper script)
```

The playbooks automatically handle this (the MicroK8s install adds `alias kubectl='microk8s kubectl'` to `~/.bashrc`, and the MicroK8s uninstall removes it), but if you encounter issues after a manual switch, the above commands will fix it. Remove a leftover `alias kubectl=` line from `~/.bashrc` if one remains.

#### Webhook Timeouts on Multi-NIC Hosts (MicroK8s)

**Symptom:** Helm installs (cert-manager resources, GPU Operator, KServe) fail even though the webhook pod is `Running`:

```
failed calling webhook "webhook.cert-manager.io": failed to call webhook:
Post "https://cert-manager-webhook.cert-manager.svc:443/validate?timeout=30s": context deadline exceeded
```

**Cause:** The host has per-NIC policy routing (`ip rule` entries such as `from 10.0.100.75 lookup backend0`). Host-to-ClusterIP traffic (API server → webhook) is masqueraded to one of those NIC addresses, and Calico's reverse-path check drops the pod's reply.

**Check:**

```bash
ip rule | grep -E 'from [0-9]'                                  # per-NIC source rules present?
kubectl get svc,endpointslice -n cert-manager                   # find webhook ClusterIP and pod IP
curl -sk -m 5 https://<webhook-clusterip>:443/validate          # hangs = affected
curl -sk -m 5 https://<webhook-pod-ip>:10250/validate           # works = confirms the diagnosis
```

**Fix:** Keep `microk8s_cluster_route_rules: "auto"` (the default) and re-run step 3 (`--tags microk8s-cluster`). The playbook adds `to <cluster/service CIDR> lookup main` rules ahead of the per-NIC rules and persists them with the `microk8s-cluster-routes` systemd unit:

```bash
ip rule | grep 'lookup main'                                    # expect priority 50 and 51 rules
systemctl status microk8s-cluster-routes
```

If an install already failed half-way, uninstall the release (for example `helm uninstall amd-gpu-operator -n kube-amd-gpu`) before re-running, because the playbook skips releases that already exist.

#### Storage Issues

```bash
# Check storage classes
kubectl get storageclass

# Verify NFS provisioner
kubectl get pods -n nfs

# Check if NFS is mounted
mount | grep nfs
```

### B. Teardown

#### Automated Removal (Recommended)

> **Important**: Before running destroy, check that `inventory.ini` lists the node you want to clean up. Destroy acts on the inventory node, not on the cluster your local `kubectl` points to. Also ensure `kubernetes_distribution` in `vars/configuration.yml` matches the currently deployed cluster (k3s or microk8s). The destroy playbooks use this setting to locate the kubeconfig file. If you've already changed it to a different distribution, either change it back or pass the correct value: `./scripts/destroy.sh --tags all,microk8s -e kubernetes_distribution=microk8s -y`

> **Important**: Delete your Solution Blueprint deployments before running destroy. Destroy removes AIM services but not workloads you deployed yourself, and the GPU Operator cannot unload the `amdgpu` module while a pod still uses a GPU. The GPU Operator step waits up to 2 minutes for GPU pods to terminate, then stops and lists the remaining pods. Add `-e ignore_gpu_workloads=true` to skip this check.

> **Important**: Destroy also deletes all InferenceServices, ServingRuntimes and ClusterServingRuntimes in every namespace, and every PVC of the `mlstorage` class in all namespaces unless you add `-e keep_pvcs=true`.

**Method 1: Destroy script**

> **Note:** Use `-y` or `--no-prompt` to skip the confirmation prompt (for automation/scripting). The script still asks for the sudo password (`--ask-become-pass`).

```bash
# Option 1: AI stack only (keeps Kubernetes cluster)
./scripts/destroy.sh -y

# Option 2: AI stack + Kubernetes cluster
./scripts/destroy.sh --tags all,k3s -y       # For K3S
./scripts/destroy.sh --tags all,microk8s -y  # For MicroK8s

# Option 3: AI stack + Kubernetes cluster + GPU driver (full cleanup)
./scripts/destroy.sh --tags all,k3s,driver -y       # For K3S
./scripts/destroy.sh --tags all,microk8s,driver -y  # For MicroK8s

# Remove specific component only
./scripts/destroy.sh --tags aim -y
./scripts/destroy.sh --tags kserve -y
./scripts/destroy.sh --tags gpu-operator -y
```

> **Note:** AIM Engine recreates the InferenceService of every running AIMService. If you remove KServe on its own (`--tags kserve`) while AIM Engine is still installed, first delete the AIMServices (`kubectl delete aimservice -A --all`) or remove AIM Engine first (`--tags aim`).

**Method 2: Individual uninstall playbooks (selective removal)**

Uninstall components in reverse order of installation:

```bash
# Step 1: Remove AIM Engine
ansible-playbook playbooks/uninstall_aim.yml --ask-become-pass

# Step 2: Remove KServe
ansible-playbook playbooks/uninstall_kserve.yml --ask-become-pass

# Step 3: Remove GPU Operator
ansible-playbook playbooks/uninstall_gpu_operator.yml --ask-become-pass

# Step 4: Remove Storage (NFS, local registry)
ansible-playbook playbooks/uninstall_storage.yml --ask-become-pass

# Step 5: Remove Platform (cert-manager; Gateway API CRDs are kept unless
# -e remove_gateway_api_crds=true, which also deletes all Gateways/HTTPRoutes)
ansible-playbook playbooks/uninstall_platform.yml --ask-become-pass

# Step 6 (Optional): Remove Kubernetes cluster
ansible-playbook playbooks/destroy.yml --tags k3s --ask-become-pass       # For K3S
ansible-playbook playbooks/destroy.yml --tags microk8s --ask-become-pass  # For MicroK8s

# Step 7 (Optional): Remove GPU driver
ansible-playbook playbooks/uninstall_driver.yml --ask-become-pass
```

**Skip confirmation prompts:**
```bash
ansible-playbook playbooks/uninstall_aim.yml --ask-become-pass -e skip_confirmation=true
```

**Keep CRDs (preserve custom resources):**
```bash
ansible-playbook playbooks/uninstall_aim.yml --ask-become-pass -e keep_crds=true
```

**Important:** Always follow the uninstall order above. AIM depends on KServe, KServe may use cert-manager certificates, etc.

**Removing KServe on its own:** delete the AIMServices first (`kubectl delete aimservice -A --all`), otherwise AIM Engine recreates the InferenceServices while KServe is being removed. `uninstall_kserve.yml` also starts CRD deletion with `--wait=false`, clears finalizers on any remaining `*.kserve.io` resources (nothing is left to remove them once the controller is gone), and then waits for the CRDs to disappear, so a leftover InferenceService cannot hang the uninstall.

#### Uninstall Playbook Summary

| Playbook | Removes | Dependencies |
|----------|---------|--------------|
| `uninstall_aim.yml` | AIM Engine, CRDs | Run first |
| `uninstall_kserve.yml` | KServe, InferenceServices, ServingRuntimes, ClusterServingRuntimes | After AIM |
| `uninstall_gpu_operator.yml` | GPU Operator, DeviceConfig, KMM. With `-e remove_direct_driver=true` also the DKMS driver, the `blacklist-amdgpu*.conf` files and the AMD apt repo. Other options: `-e ignore_gpu_workloads=true`, `-e keep_namespace=true`, `-e skip_confirmation=true` | After KServe |
| `uninstall_storage.yml` | NFS provisioner, local registry | After GPU Operator |
| `uninstall_platform.yml` | cert-manager. Gateway API CRDs only with `-e remove_gateway_api_crds=true` (they may be shared, e.g. with K3S Traefik) | After Storage |
| `uninstall_driver.yml` | amdgpu-dkms, AMD repository. `-e reboot_after=true` reboots to unload the kernel modules | Last (step 7). Optional, requires reboot |
| `destroy.yml --tags k3s` | K3S cluster (`k3s-uninstall.sh`), KUBECONFIG entries (step 6, no separate playbook) | After Platform |
| `uninstall_microk8s.yml` | MicroK8s snap and data (run as step 6b of `destroy.yml --tags microk8s`) | After Platform |

#### Manual Removal

```bash
# Remove AIM Engine (delete the AIMServices first)
kubectl delete aimservice -A --all
helm uninstall aim-engine -n aim-system
# The AIM CRDs were applied with kubectl (server-side), so there is no Helm release for them
kubectl delete crd -l app.kubernetes.io/part-of=aim-engine
kubectl get crd -o name | grep 'aim\.eai\.amd\.com' | xargs -r kubectl delete   # any CRD without the label
kubectl delete namespace aim-system

# Remove KServe (AIMServices must already be gone, see above)
kubectl delete inferenceservice -A --all --timeout=120s
helm uninstall kserve -n kserve
helm uninstall kserve-crd -n kserve
# If the CRD deletion hangs on a resource with a finalizer, clear it, e.g.:
#   kubectl patch inferenceservice <name> -n <ns> --type=merge -p '{"metadata":{"finalizers":[]}}'
kubectl get crd -o name | grep '\.kserve\.io$' | xargs -r kubectl delete --wait=false
kubectl delete namespace kserve

# Remove AMD GPU Operator (delete the DeviceConfig first so the operator unloads amdgpu)
kubectl delete deviceconfig --all -n kube-amd-gpu --timeout=5m
kubectl delete module --all -n kube-amd-gpu --timeout=30s
kubectl delete nodemodulesconfig --all --timeout=30s
helm uninstall amd-gpu-operator -n kube-amd-gpu
kubectl delete namespace kube-amd-gpu

# Remove NFS storage
helm uninstall nfs-server -n nfs
kubectl delete namespace nfs

# Remove local registry (if installed) and its host configuration
kubectl delete namespace registry
sudo sed -i '/registry\.registry\.svc\.cluster\.local/d' /etc/hosts
sudo rm -f /etc/rancher/k3s/registries.yaml && sudo systemctl restart k3s        # K3S
sudo rm -rf "/var/snap/microk8s/current/args/certs.d/registry.registry.svc.cluster.local:5000" \
  && sudo microk8s stop && sudo microk8s start                                    # MicroK8s

# Remove Gateway API (use the version you installed; skip on K3S if Traefik's
# bundled Gateway API CRDs should stay, deleting them breaks its Gateway provider)
kubectl delete -f https://github.com/kubernetes-sigs/gateway-api/releases/download/v1.5.0/standard-install.yaml

# Remove cert-manager
helm uninstall cert-manager -n cert-manager
kubectl delete namespace cert-manager

# Remove K3S (destroys entire cluster)
/usr/local/bin/k3s-uninstall.sh

# Remove MicroK8s (destroys entire cluster)
sudo snap remove microk8s --purge

# Remove GPU driver (optional, requires reboot)
sudo rm -f /etc/modprobe.d/blacklist-amdgpu*.conf && sudo update-initramfs -u   # KMM blacklist
sudo apt autoremove amdgpu-dkms
sudo rm /etc/apt/sources.list.d/amdgpu.list
sudo rm /etc/apt/keyrings/rocm.gpg
sudo reboot
```

#### What Gets Cleaned Up

| Component | Default | Optional | Details |
|-----------|---------|----------|---------|
| **AIM Services** | Yes | - | Including stuck finalizers |
| **InferenceServices** | Yes | - | All KServe workloads |
| **GPU Operator** | Yes | - | DeviceConfig, KMM artifacts |
| **Storage** | Yes | - | NFS provisioner, local registry |
| **Platform** | Yes | `-e remove_gateway_api_crds=true` | cert-manager. Gateway API CRDs are kept by default |
| **PVCs/PVs** | Yes | `-e keep_pvcs=true` (storage) | PVCs of the `mlstorage` class in all namespaces and the registry PVC |
| **Namespaces** | Yes | - | Force-deleted if stuck |
| **CRDs** | Yes | `-e keep_crds=true` (AIM, KServe) | AIM Engine, KServe and cert-manager CRDs. Gateway API CRDs only with `-e remove_gateway_api_crds=true`. GPU Operator / KMM CRDs are left in place |
| **Kubernetes Cluster** | No | `--tags k3s` or `--tags microk8s` | K3S: /var/lib/rancher, MicroK8s: /var/snap/microk8s |
| **GPU Driver** | No | `--tags driver` | AMD packages, repositories. The KMM blacklist (`/etc/modprobe.d/blacklist-amdgpu*.conf`) is removed only by `uninstall_gpu_operator.yml -e remove_direct_driver=true` |

### C. Driver Installation Methods and DeviceConfig

The deployment supports two driver installation methods, controlled by `rocm_install_method` in `vars/configuration.yml`. Each method generates a different DeviceConfig for the GPU Operator.

Reference: https://instinct.docs.amd.com/projects/gpu-operator/en/latest/installation/kubernetes-helm.html

#### Method 1: Pre-installed/Inbox Drivers (Recommended for stable environments)

> **Note:** The shipped default in `vars/configuration.yml` is `rocm_install_method: "gpu-operator"` (Method 2).

```yaml
rocm_install_method: "direct"
```

- Driver installed **directly on host** using DKMS before the Kubernetes (K3S / MicroK8s) deployment
- GPU Operator sets `driver.enable: false` in DeviceConfig
- Operator only deploys device plugin, node labeller, and metrics exporter
- Driver persists across Kubernetes reinstalls

**Generated DeviceConfig:**
```yaml
apiVersion: amd.com/v1alpha1
kind: DeviceConfig
metadata:
  name: gpu-config
  namespace: kube-amd-gpu
spec:
  driver:
    enable: false  # Use pre-installed host driver
  devicePlugin:
    devicePluginImage: docker.io/rocm/k8s-device-plugin:1.31.0.12
    nodeLabellerImage: docker.io/rocm/k8s-device-plugin:labeller-1.31.0.12
  metricsExporter:
    enable: true
    serviceType: ClusterIP
    image: docker.io/rocm/device-metrics-exporter:v1.5.1
  selector:
    feature.node.kubernetes.io/amd-gpu: "true"
```

**Verify:**
```bash
# amd-smi and rocminfo need the host ROCm tools (not installed by the playbooks)
amd-smi version
rocminfo
kubectl get deviceconfig -n kube-amd-gpu
```

#### Method 2: Operator-Managed Out-of-tree Drivers

```yaml
rocm_install_method: "gpu-operator"
```

- GPU Operator installs driver via KMM (Kernel Module Management)
- Sets `driver.enable: true` and `driver.blacklist: true` in DeviceConfig
- May require a node reboot so the blacklisted inbox `amdgpu` is unloaded (only if it is already loaded)
- Cloud-native approach, driver lifecycle managed by Kubernetes
- Driver build takes 5-15 minutes

**Generated DeviceConfig:**
```yaml
apiVersion: amd.com/v1alpha1
kind: DeviceConfig
metadata:
  name: gpu-config
  namespace: kube-amd-gpu
spec:
  driver:
    enable: true
    blacklist: true  # Required - blacklist inbox driver
    version: "31.40"  # Repository path format (NOT package version like 31.40.0)
    image: registry.registry.svc.cluster.local:5000/amdgpu-driver  # Local registry
    imageRegistryTLS:
      insecure: true   # built-in local registry serves plain HTTP
    # Optional: for private registry
    # imageRegistrySecret:
    #   name: my-registry-secret
  devicePlugin:
    devicePluginImage: docker.io/rocm/k8s-device-plugin:1.31.0.12
    nodeLabellerImage: docker.io/rocm/k8s-device-plugin:labeller-1.31.0.12
  metricsExporter:
    enable: true
    serviceType: ClusterIP
    image: docker.io/rocm/device-metrics-exporter:v1.5.1
  selector:
    feature.node.kubernetes.io/amd-gpu: "true"
```

**Post-installation steps** (only if the inbox `amdgpu` was loaded; the playbook already runs `update-initramfs -u` after writing the blacklist):
```bash
# Reboot nodes to apply driver blacklist
sudo reboot
```

**Verify:**
```bash
kubectl get pods -n kube-amd-gpu
kubectl get module -n kube-amd-gpu  # KMM modules
kubectl exec -n kube-amd-gpu <driver-pod> -- amd-smi version
```

#### Driver Version Compatibility

| ROCm Version | Compatible Driver Versions |
|--------------|---------------------------|
| ROCm 7.2.x | 30.30.x, 30.20.x, 31.x.x |
| ROCm 7.1.x | 30.30.x, 30.20.x, 30.10.x |
| ROCm 6.4.x | 30.30.x, 30.20.x, 30.10.x |

(As listed in `templates/deviceconfig.yml.j2`.)

Reference: https://rocm.docs.amd.com/en/latest/compatibility/compatibility-matrix.html

### D. Local Container Registry for Driver Images

When using `rocm_install_method: "gpu-operator"`, the GPU Operator uses KMM (Kernel Module Management) to build driver images. These images need to be stored in a container registry. This section explains how to deploy a local registry in K3S / MicroK8s, similar to OpenShift's internal registry.

#### Why a Local Registry is Needed

When the GPU Operator manages drivers (`driver.enable: true`), the following workflow occurs:

```
┌─────────────────────────────────────────────────────────────────┐
│                    K3S / MicroK8s Cluster                       │
│                                                                 │
│  ┌─────────────────┐      ┌──────────────────────────────────┐ │
│  │  GPU Operator   │      │     Local Registry               │ │
│  │  (KMM)          │─────▶│     (registry namespace)         │ │
│  │                 │ push │                                  │ │
│  │  1. Builds      │      │  registry:2 container            │ │
│  │     driver      │      │  ├── /var/lib/registry (PVC)     │ │
│  │     image       │      │  └── Port 5000                   │ │
│  └─────────────────┘      └──────────────────────────────────┘ │
│          │                              ▲                       │
│          │                              │                       │
│          ▼                              │                       │
│  ┌─────────────────┐                    │                       │
│  │  Worker Node    │────────────────────┘                       │
│  │                 │   2. Pull driver image                    │
│  │  3. Load amdgpu │                                           │
│  │     module      │                                           │
│  └─────────────────┘                                           │
└─────────────────────────────────────────────────────────────────┘
```

**Workflow:**
1. **KMM builds driver** - Compiles amdgpu kernel module matching node's kernel version
2. **Pushes to registry** - Stores built image in local registry
3. **Nodes pull image** - Worker nodes pull the driver image
4. **Loads module** - Driver loaded into kernel via DaemonSet

**Without a registry**, KMM has nowhere to store built driver images.

#### Components Deployed

| Component | Description |
|-----------|-------------|
| **Namespace** `registry` | Isolated namespace for registry components |
| **PVC** `registry-storage` | 50Gi persistent storage on the distribution's default provisioner (`local-path` on K3S, `microk8s-hostpath` on MicroK8s), not on NFS |
| **Deployment** `registry` | Docker Registry v2 container |
| **Service** `registry:5000` | ClusterIP service (internal access) |
| **registries.yaml** (K3S) / **hosts.toml** (MicroK8s) | containerd config to trust the registry |

#### Deploy Local Registry

The local registry is deployed as part of the storage installation when `install_local_registry: true`:

```bash
ansible-playbook playbooks/05_install_storage.yml --ask-become-pass
```

**Configuration options** (all optional overrides; the registry is deployed automatically when `rocm_install_method: "gpu-operator"`). `registry_storage_size`, `registry_service_type` and `registry_node_port` appear commented-out in `vars/configuration.yml`; `install_local_registry` and `registry_namespace` are not defined there and fall back to the defaults shown:
```yaml
install_local_registry: true        # default: true when rocm_install_method is "gpu-operator"
registry_namespace: "registry"      # default
registry_storage_size: "50Gi"       # default
registry_service_type: "ClusterIP"  # default; "NodePort" for external access
registry_node_port: 30500           # used only with NodePort
```

#### Registry Endpoints

| Access Type | Endpoint | Use Case |
|-------------|----------|----------|
| **Internal (in-cluster)** | `registry.registry.svc.cluster.local:5000` | DeviceConfig, pods |
| **NodePort (external)** | `<node-ip>:30500` | Push from outside cluster. Only available with `registry_service_type: "NodePort"` |

#### DeviceConfig and the Local Registry

With `rocm_install_method: "gpu-operator"` and the local registry enabled, the GPU Operator playbook sets `driver_image` automatically (`registry.registry.svc.cluster.local:5000/amdgpu-driver`; no tag, the GPU Operator manages tags). You only set `driver_image` yourself to use a different registry.

The generated DeviceConfig includes:
```yaml
spec:
  driver:
    enable: true
    blacklist: true
    image: registry.registry.svc.cluster.local:5000/amdgpu-driver
    imageRegistryTLS:
      insecure: true   # built-in local registry serves plain HTTP
    version: "31.40"
```

#### K3S Registry Configuration

The playbook configures K3S to trust the local registry by creating `/etc/rancher/k3s/registries.yaml` (it also adds the registry's cluster IP to `/etc/hosts` and restarts K3S):

```yaml
mirrors:
  "registry.registry.svc.cluster.local:5000":
    endpoint:
      - "http://registry.registry.svc.cluster.local:5000"
  "localhost:30500":
    endpoint:
      - "http://localhost:30500"
configs:
  "registry.registry.svc.cluster.local:5000":
    tls:
      insecure_skip_verify: true
  "localhost:30500":
    tls:
      insecure_skip_verify: true
```

This allows K3S containerd to pull from the insecure (HTTP) registry.

**MicroK8s:** the playbook instead writes `/var/snap/microk8s/current/args/certs.d/registry.registry.svc.cluster.local:5000/hosts.toml`.

#### Registry Comparison: OpenShift vs K3S / MicroK8s

| Feature | OpenShift Internal Registry | K3S / MicroK8s Local Registry |
|---------|----------------------------|-------------------|
| **Endpoint** | `image-registry.openshift-image-registry.svc:5000` | `registry.registry.svc.cluster.local:5000` |
| **Deployment** | Auto-deployed by OpenShift | Deployed via playbook |
| **Storage** | OpenShift PersistentVolume | PVC on `local-path` / `microk8s-hostpath` |
| **Authentication** | OpenShift RBAC integrated | No auth (insecure by default) |
| **TLS** | Built-in certificates | HTTP (insecure) or manual TLS |
| **Image Builder** | OpenShift builder service account | KMM uses any service account |

#### Manual Registry Operations

```bash
# Check registry is running
kubectl get pods -n registry
kubectl get pvc -n registry

# View registry logs
kubectl logs -n registry -l app=registry

# List images in registry (requires registry_service_type: "NodePort")
curl http://<node-ip>:30500/v2/_catalog

# List tags for an image
curl http://<node-ip>:30500/v2/amdgpu-driver/tags/list

# Push an image to registry (from node with docker)
docker tag myimage:latest <node-ip>:30500/myimage:latest
docker push <node-ip>:30500/myimage:latest

# Delete an image (deletion is enabled: REGISTRY_STORAGE_DELETE_ENABLED=true)
curl -X DELETE http://<node-ip>:30500/v2/myimage/manifests/<digest>
```

#### Troubleshooting Registry

```bash
# Check registry pod status
kubectl describe pod -n registry -l app=registry

# Check PVC is bound
kubectl get pvc -n registry

# Test connectivity from inside cluster
kubectl run test-registry --rm -i --restart=Never \
  --image=busybox \
  --command -- wget -qO- http://registry.registry.svc.cluster.local:5000/v2/_catalog

# Check the registry config
cat /etc/rancher/k3s/registries.yaml                                                          # K3S
cat "/var/snap/microk8s/current/args/certs.d/registry.registry.svc.cluster.local:5000/hosts.toml"  # MicroK8s

# Verify containerd can reach registry (use a tag from: curl .../v2/amdgpu-driver/tags/list)
sudo k3s crictl pull registry.registry.svc.cluster.local:5000/amdgpu-driver:<tag>             # K3S
sudo microk8s ctr image pull --plain-http registry.registry.svc.cluster.local:5000/amdgpu-driver:<tag>  # MicroK8s
```

### E. AMD GPU Metrics Exporter

The AMD GPU Operator includes a metrics exporter that exposes GPU metrics in Prometheus format.

#### E.1 Overview

The metrics exporter is deployed automatically when `metricsExporter.enable: true` in the DeviceConfig. It runs as a DaemonSet on GPU nodes and exposes metrics on port 5000.

#### E.2 Configuration

The DeviceConfig template configures the metrics exporter:

```yaml
metricsExporter:
  enable: true
  serviceType: ClusterIP  # or NodePort for external access
  image: docker.io/rocm/device-metrics-exporter:v1.5.1
```

#### E.3 Verify Metrics Exporter

```bash
# Check pod is running
kubectl get pods -n kube-amd-gpu | grep metrics

# Check service
kubectl get svc -n kube-amd-gpu | grep metrics

# Port-forward to access metrics
kubectl port-forward -n kube-amd-gpu svc/gpu-config-metrics-exporter 5000:5000 &

# Fetch all metrics
curl -s http://localhost:5000/metrics | head -100
```

#### E.4 Key GPU Metrics

| Metric | Description | Unit |
|--------|-------------|------|
| **Memory** | | |
| `gpu_total_vram` | Total VRAM capacity | MB |
| `gpu_used_vram` | Used VRAM | MB |
| `gpu_free_vram` | Free VRAM | MB |
| `gpu_total_visible_vram` | Total visible VRAM | MB |
| `gpu_vram_max_bandwidth` | Maximum VRAM bandwidth | GB/s |
| **Temperature** | | |
| `gpu_temperature` | GPU temperature | Celsius |
| `gpu_memory_temperature` | Memory temperature | Celsius |
| **Power** | | |
| `gpu_power_usage` | Current power draw | Watts |
| `gpu_power_cap` | Power cap limit | Watts |
| **Utilization** | | |
| `gpu_gfx_activity` | Graphics engine utilization | % (0-100) |
| `gpu_umc_activity` | Memory controller utilization | % (0-100) |
| **Clock** | | |
| `gpu_clock` | Clock frequencies (system, memory, fabric) | MHz |
| **ECC** | | |
| `gpu_ecc_correct_*` | Correctable ECC errors by block | count |
| `gpu_ecc_uncorrect_*` | Uncorrectable ECC errors by block | count |

#### E.5 Query Specific Metrics

```bash
# VRAM usage
curl -s http://localhost:5000/metrics | grep -E "^gpu_(free|total|used)_vram\{"

# Temperature
curl -s http://localhost:5000/metrics | grep "^gpu_temperature{"

# Power
curl -s http://localhost:5000/metrics | grep "^gpu_power_usage{"

# Utilization
curl -s http://localhost:5000/metrics | grep "^gpu_gfx_activity{"

# Clock frequencies
curl -s http://localhost:5000/metrics | grep "^gpu_clock{" | grep 'clock_type="memory"'
```

#### E.6 Metric Labels

Each metric includes labels for filtering:

| Label | Description | Example |
|-------|-------------|---------|
| `gpu_id` | GPU index | `0`, `1` |
| `hostname` | Node hostname | `dell-4acc-os` |
| `gpu_compute_partition_type` | Compute partition | `spx` |
| `gpu_memory_partition_type` | Memory partition | `nps1` |
| `namespace` | Pod namespace (if applicable) | `default` |
| `pod` | Pod name (if applicable) | `inference-server-xxx` |
| `container` | Container name (if applicable) | `vllm` |

#### E.7 Prometheus Integration

To scrape metrics with Prometheus, add a ServiceMonitor or scrape config:

```yaml
# ServiceMonitor for Prometheus Operator
apiVersion: monitoring.coreos.com/v1
kind: ServiceMonitor
metadata:
  name: gpu-metrics
  namespace: kube-amd-gpu
spec:
  selector:
    matchLabels:
      app.kubernetes.io/service: gpu-config-metrics-exporter
  endpoints:
  - port: exporter-port
    interval: 30s
```

Or add to Prometheus scrape config:

```yaml
scrape_configs:
  - job_name: 'gpu-metrics'
    kubernetes_sd_configs:
      - role: endpoints
        namespaces:
          names: [kube-amd-gpu]
    relabel_configs:
      - source_labels: [__meta_kubernetes_service_name]
        regex: gpu-config-metrics-exporter
        action: keep
```

#### E.8 View Metrics via CLI

These need the host ROCm tools, which the playbooks do not install; otherwise use the metrics exporter queries in Appendix E.5.

```bash
# Using rocm-smi on host
rocm-smi

# Using amd-smi for detailed info
amd-smi monitor

# Quick VRAM check
rocm-smi --showmeminfo vram
```

#### E.9 Generate Metrics Report

Use the automated validation playbook to generate comprehensive GPU metrics reports in JSON, Markdown, and HTML formats:

```bash
# Step 1: Start port-forward in a separate terminal ON THE GPU NODE
# (the playbook curls localhost:5000 on the node; reports are written on the controller)
kubectl port-forward -n kube-amd-gpu svc/gpu-config-metrics-exporter 5000:5000

# Step 2: Run the validation playbook
ansible-playbook playbooks/validate_gpu_metrics.yml --ask-become-pass
```

**Generated Reports:**

| Report | Path | Description |
|--------|------|-------------|
| JSON | `reports/gpu-metrics.json` | Raw data for programmatic use |
| Markdown | `reports/gpu-metrics.md` | Documentation-friendly format |
| HTML | `reports/gpu-metrics.html` | Visual dashboard with styling |

**Report Categories:**

The reports organize metrics into categories:
- **Memory**: Total/free/used VRAM, bandwidth
- **Temperature**: GPU and memory temperatures
- **Power**: Current power draw, power cap
- **Utilization**: Graphics and memory controller activity
- **Clock**: System, memory, and fabric clock speeds
- **ECC**: Correctable and uncorrectable error counts

**Sample Output:**

```
======================================
GPU Metrics Report Generated
======================================
Hostname: dell-4acc-os
Driver Version: 6.19.14.31400000
GPU Count: 2

Reports saved to:
  - reports/gpu-metrics.json
  - reports/gpu-metrics.md
  - reports/gpu-metrics.html
```

### F. KMM (Kernel Module Management) on K3S and MicroK8s

This appendix provides detailed guidance for deploying AMD GPU drivers via KMM on K3S and MicroK8s clusters. KMM is the cloud-native approach to driver management, eliminating the need for DKMS on the host.

> **Note:** Driver versions in this appendix (`31.40`, `31.50`, `31.60`) are examples. The shipped default is `amdgpu_version: "31.40"` in `vars/versions.yml`.

#### F.1 Overview

KMM (Kernel Module Management) is a Kubernetes operator that builds and loads kernel modules as container images. When used with the AMD GPU Operator, KMM:

1. **Builds the driver** - Compiles amdgpu kernel module inside a container matching your node's kernel
2. **Stores in registry** - Pushes the built image to a container registry
3. **Loads via DaemonSet** - Deploys driver loader pods that load the module into the kernel

```
┌─────────────────────────────────────────────────────────────────────────┐
│                            KMM Driver Build Flow                         │
├─────────────────────────────────────────────────────────────────────────┤
│                                                                          │
│  DeviceConfig         KMM Controller         Build Pod                   │
│  (driver.enable:true) ─────────────────▶  ┌──────────────────────────┐  │
│                       creates              │ 1. apt-get install       │  │
│                                            │    linux-headers         │  │
│                                            │    amdgpu-dkms           │  │
│                                            │                          │  │
│                                            │ 2. DKMS builds module    │  │
│                                            │    for kernel version    │  │
│                                            │                          │  │
│                                            │ 3. Package into image    │  │
│                                            │    with kmod tools       │  │
│                                            └───────────┬──────────────┘  │
│                                                        │                 │
│                                                        ▼                 │
│  Local Registry                               Push driver image          │
│  ┌──────────────────────────────────────────────────────────────────┐   │
│  │ registry.registry.svc.cluster.local:5000/amdgpu-driver:          │   │
│  │   ubuntu-24.04-6.8.0-138-generic-31.40                           │   │
│  └──────────────────────────────────────────────────────────────────┘   │
│                         │                                                │
│                         ▼                                                │
│  Driver Loader DaemonSet (per node)                                      │
│  ┌──────────────────────────────────────────────────────────────────┐   │
│  │ - Pulls driver image from registry                                │   │
│  │ - Copies .ko files to /opt/lib/modules/                           │   │
│  │ - Runs modprobe amdgpu                                            │   │
│  │ - Copies firmware to /lib/firmware/updates/amdgpu                 │   │
│  └──────────────────────────────────────────────────────────────────┘   │
│                                                                          │
└─────────────────────────────────────────────────────────────────────────┘
```

#### F.2 Prerequisites

| Requirement | Description |
|-------------|-------------|
| **Local Registry** | Required to store built driver images |
| **Default storage class** | Registry PVC uses `local-path` (K3S) or `microk8s-hostpath` (MicroK8s), not NFS |
| **Internet Access** | Build pod downloads from `repo.radeon.com` and Ubuntu repos |
| **Kernel Headers** | Available in Ubuntu repos for your kernel version |

#### F.3 Configuration

**Step 1: Enable KMM in configuration**

Edit `vars/configuration.yml`:

```yaml
# Enable KMM-managed drivers
rocm_install_method: "gpu-operator"

# Enable local registry for driver images
install_local_registry: true
registry_namespace: "registry"
registry_storage_size: "50Gi"
```

**Step 2: Set the driver version** (optional; the shipped default is `31.40`)

Edit `vars/versions.yml`:

```yaml
# IMPORTANT: Use repository path format, NOT package version
# Check available versions at: https://repo.radeon.com/amdgpu/
amdgpu_version: "31.40"  # example; repository path format, NOT "31.40.0"
```

**Version Format:**
| Format | Example | Used For |
|--------|---------|----------|
| Repository path | `31.40`, `31.50` | KMM builds (DeviceConfig) |
| Package version | `31.50.0.60800.137` | Direct DKMS install |

#### F.4 Installation

```bash
# 1. Deploy storage with local registry (required for KMM)
ansible-playbook playbooks/05_install_storage.yml --ask-become-pass

# 2. Install GPU operator with KMM enabled
ansible-playbook playbooks/06_install_gpu_operator.yml --ask-become-pass
```

The playbook will:
1. Install GPU Operator with KMM controller
2. Apply DeviceConfig with `driver.enable: true`
3. Wait up to ~5 minutes for the DeviceConfig to be Ready (it does not fail on timeout; the KMM build takes 5-15 minutes, so monitor it as in Appendix F.5)

#### F.5 Build Process

After DeviceConfig is applied, KMM automatically:

1. **Creates a Module CR** - Defines how to build the driver
2. **Spawns a build pod** - Runs kaniko to build the driver image
3. **Pushes to registry** - Stores in local registry with kernel-specific tag
4. **Creates driver loader** - DaemonSet that loads the module

**Monitor the build:**

```bash
# Watch for build pod
kubectl get pods -n kube-amd-gpu -w

# Follow build logs (takes 5-15 minutes)
kubectl logs -n kube-amd-gpu -l kmm.node.kubernetes.io/job-type=build -f

# Check Module status
kubectl get module -n kube-amd-gpu
```

**Build pod stages:**
1. `apt-get install linux-headers-$(uname -r)` - Install kernel headers
2. `apt-get install amdgpu-dkms` - Install driver package (triggers DKMS build)
3. Package modules and firmware into container image
4. Push to registry

#### F.6 Verification

After successful build, verify the driver is correctly loaded:

**Step 1: Verify kernel module is loaded**

```bash
# Check amdgpu module is loaded
lsmod | grep amdgpu

# Check the version of the loaded kernel module
cat /sys/module/amdgpu/version
# Expected output for the shipped 31.40: 6.19.14.31400000
# (modinfo reads the module file on the host, not the KMM-loaded module,
#  so use /sys/module/amdgpu/version to check what is loaded)
```

**Step 2: Verify Kubernetes sees the GPUs**

```bash
# Check node labels for GPU info
kubectl describe node | grep -i "amd.com/gpu"

# Key labels to verify:
#   amd.com/gpu: 2                    # Number of GPUs
#   amd.com/gpu.driver-version: 6.19.14   # Driver version
#   amd.com/gpu.vram: 144G            # VRAM per GPU
#   amd.com/gpu.device-id: 75a8       # MI350P device ID
```

**Step 3: Verify DeviceConfig status**

```bash
# Check DeviceConfig is Ready
kubectl get deviceconfig gpu-config -n kube-amd-gpu -o jsonpath='{.status.conditions}' | jq .

# Expected: "status": "True", "type": "Ready"
```

**Step 4: Verify KMM components**

```bash
# Check driver loader pod is running
kubectl get pods -n kube-amd-gpu -l kmm.node.kubernetes.io/role=module-loader

# Check Module CR status
kubectl get module -n kube-amd-gpu

# Check the built image tag
kubectl get module gpu-config -n kube-amd-gpu \
  -o jsonpath='{.spec.moduleLoader.container.kernelMappings[0].containerImage}'
# Expected: registry.registry.svc.cluster.local:5000/amdgpu-driver:ubuntu-24.04-<kernel>-31.40
```

**Step 5: Verify driver image in registry**

```bash
# List images in registry (requires registry_service_type: "NodePort")
curl http://<node-ip>:30500/v2/_catalog

# List tags for driver image
curl http://<node-ip>:30500/v2/amdgpu-driver/tags/list
```

**Quick validation script:**

```bash
#!/bin/bash
echo "=== Driver Version Check ==="
echo "Kernel module version: $(cat /sys/module/amdgpu/version)"
echo ""
echo "=== Kubernetes GPU Status ==="
kubectl describe node | grep -E "amd.com/gpu:|amd.com/gpu.driver-version"
echo ""
echo "=== DeviceConfig Status ==="
kubectl get deviceconfig gpu-config -n kube-amd-gpu \
  -o jsonpath='{.status.conditions[?(@.type=="Ready")].status}'
echo ""
echo "=== KMM Image Tag ==="
kubectl get module gpu-config -n kube-amd-gpu \
  -o jsonpath='{.spec.moduleLoader.container.kernelMappings[0].containerImage}'
echo ""
```

#### F.7 Driver Version Mapping

For driver version compatibility with ROCm, refer to:

https://rocm.docs.amd.com/en/latest/compatibility/compatibility-matrix.html

**Verify the mapping:**

```bash
# Check module version (direct DKMS install; with KMM use cat /sys/module/amdgpu/version)
modinfo amdgpu | grep -E "^version|^filename"

# Example output:
# filename:  /lib/modules/6.8.0-138-generic/updates/dkms/amdgpu.ko.zst
# version:   6.19.14.31400000
```

#### F.8 Troubleshooting KMM

**Build pod fails with 404 error:**

```
E: The repository 'https://repo.radeon.com/amdgpu/31.50.0/ubuntu noble Release' does not have a Release file.
```

**Fix:** Use repository path format (`31.50`) not package version (`31.50.0`):

```yaml
# vars/versions.yml
amdgpu_version: "31.50"  # Correct
# amdgpu_version: "31.50.0"  # Wrong - will 404
```

**DeviceConfig shows "already assigned":**

```
Validation failed: node xxx already assigned to DeviceConfig kube-amd-gpu/default
```

**Fix:** The playbook deletes the chart's auto-created `default` DeviceConfig before applying `gpu-config`. If you see this error (for example after a manual install, or if the operator recreated `default`), delete the conflicting DeviceConfig named in the message and re-run the playbook:

```bash
kubectl delete deviceconfig default -n kube-amd-gpu
# Re-run the GPU operator playbook to recreate
ansible-playbook playbooks/06_install_gpu_operator.yml --ask-become-pass
```

**Build pod stuck or slow:**

The build downloads ~250MB of packages. Check:

```bash
# Check build pod logs
kubectl logs -n kube-amd-gpu <build-pod-name> -f

# Check if build pod can reach internet
kubectl exec -n kube-amd-gpu <build-pod-name> -- wget -q --spider https://repo.radeon.com && echo "OK"
```

**Driver not loading after build succeeds:**

```bash
# Check driver loader pod
kubectl get pods -n kube-amd-gpu -l kmm.node.kubernetes.io/role=module-loader
kubectl logs -n kube-amd-gpu -l kmm.node.kubernetes.io/role=module-loader

# Check if inbox driver is blocking
lsmod | grep amdgpu
# If loaded from wrong path, may need reboot after blacklist takes effect
cat /etc/modprobe.d/blacklist-amdgpu-kmm.conf
sudo update-initramfs -u
sudo reboot
```

**"Exec format error" or "duplicate symbol" when loading driver:**

```
modprobe: ERROR: could not insert 'amdgpu': Exec format error
amddrm_suballoc_helper: exports duplicate symbol drm_suballoc_dump_debug_info (owned by drm_suballoc_helper)
```

**Cause:** The inbox kernel DRM modules (`drm_suballoc_helper`, `drm_display_helper`) conflict with AMD's out-of-tree modules (`amddrm_suballoc_helper`, etc.) which export the same symbols.

**Fix:** Blacklist the conflicting inbox DRM modules (the playbook does this automatically):

```bash
# Check what's loaded
lsmod | grep drm

# Create/verify blacklist
cat /etc/modprobe.d/blacklist-amdgpu-kmm.conf
# Should contain:
# blacklist amdgpu
# blacklist drm_suballoc_helper
# blacklist drm_display_helper

# If missing, create it
sudo tee /etc/modprobe.d/blacklist-amdgpu-kmm.conf << 'EOF'
blacklist amdgpu
blacklist drm_suballoc_helper
blacklist drm_display_helper
EOF

# Update initramfs and reboot
sudo update-initramfs -u
sudo reboot
```

**Image pull fails with "lookup registry... Try again":**

```
failed to do request: Head "https://registry.registry.svc.cluster.local:5000/...": dial tcp: lookup registry.registry.svc.cluster.local: Try again
```

**Cause:** The kubelet/containerd runs on the host and cannot resolve Kubernetes service DNS names.

**Fix:** The playbook adds an `/etc/hosts` entry automatically. To fix manually:

```bash
# Get registry ClusterIP
REGISTRY_IP=$(kubectl get svc registry -n registry -o jsonpath='{.spec.clusterIP}')

# Add to /etc/hosts
echo "$REGISTRY_IP registry.registry.svc.cluster.local" | sudo tee -a /etc/hosts

# Restart K3S
sudo systemctl restart k3s
# MicroK8s: sudo microk8s stop && sudo microk8s start
```

**Registry push fails:**

```bash
# Check registry is running
kubectl get pods -n registry
kubectl logs -n registry -l app=registry

# Check the registry config exists
cat /etc/rancher/k3s/registries.yaml                                                          # K3S
cat "/var/snap/microk8s/current/args/certs.d/registry.registry.svc.cluster.local:5000/hosts.toml"  # MicroK8s

# Test registry connectivity
kubectl run test --rm -i --restart=Never --image=busybox -- \
  wget -qO- http://registry.registry.svc.cluster.local:5000/v2/_catalog
```

#### F.9 Upgrading Driver Version

To upgrade the KMM-managed driver:

**Step 1: Update the version in `vars/versions.yml`**

```yaml
amdgpu_version: "31.60"  # New version
```

**Step 2: Reinstall the GPU Operator and monitor the new build**

```bash
# Uninstall current GPU operator
ansible-playbook playbooks/uninstall_gpu_operator.yml --ask-become-pass -e skip_confirmation=true

# Reinstall with new version
ansible-playbook playbooks/06_install_gpu_operator.yml --ask-become-pass

# Monitor new build
kubectl get pods -n kube-amd-gpu -w
kubectl logs -n kube-amd-gpu -l kmm.node.kubernetes.io/job-type=build -f
```

#### F.10 KMM vs Direct Driver Comparison

| Aspect | KMM (gpu-operator) | Direct (DKMS) |
|--------|-------------------|---------------|
| **Driver location** | Container image in registry | Host filesystem |
| **Build time** | 5-15 min per kernel version | During package install |
| **Kernel updates** | Auto-rebuilds for new kernels | Manual DKMS rebuild |
| **Rollback** | Set `amdgpu_version` back and re-apply the DeviceConfig | Reinstall package |
| **Multi-node** | Centralized build, distributed load | Build on each node |
| **Air-gapped** | Pre-build and push images | Mirror apt repos |
| **Reboot needed** | Only if inbox driver loaded | Yes, after DKMS install |

**When to use KMM:**
- Cloud-native/immutable infrastructure
- Centralized driver management
- Frequent kernel updates
- Multi-node GPU clusters

**When to use Direct:**
- Single-node or small clusters
- Stable kernel versions
- Simpler troubleshooting
- Air-gapped without registry

### G. References

- [K3S Documentation](https://k3s.io)
- [MicroK8s Documentation](https://microk8s.io/docs)
- [AMD ROCm Documentation](https://rocm.docs.amd.com/)
- [AMD GPU Operator Documentation](https://github.com/ROCm/gpu-operator)
- [AMD GPU Operator Helm Installation](https://instinct.docs.amd.com/projects/gpu-operator/en/latest/installation/kubernetes-helm.html)
- [KServe Documentation](https://kserve.github.io/website/)
- [AIM Engine Documentation](https://enterprise-ai.docs.amd.com/en/latest/aim-engine/README.html)
- [Gateway API Documentation](https://gateway-api.sigs.k8s.io/)

---

### H. Multi-Distribution Support

The playbooks support K3S and MicroK8s Kubernetes distributions, and existing clusters (`external`), through the `kubernetes_distribution` variable in `vars/configuration.yml`.

#### Supported Distributions

| Distribution | Value | Use Case |
|-------------|-------|----------|
| **K3S** | `k3s` | Lightweight, single-binary Kubernetes (default) |
| **MicroK8s** | `microk8s` | Canonical's Kubernetes for Ubuntu |
| **External** | `external` | Existing cluster not installed by this blueprint (set `kubeconfig_paths.external`, run with `--skip-tags k3s,microk8s`) |

#### Configuration

```yaml
# vars/configuration.yml

# Choose your Kubernetes distribution
kubernetes_distribution: "k3s"  # Options: k3s, microk8s, external
```

#### Distribution-Specific Settings

**K3S:**
```yaml
kubernetes_distribution: "k3s"
k3s_install_script_url: "https://get.k3s.io"
k3s_cluster_cidr: "10.42.0.0/16"
k3s_service_cidr: "10.43.0.0/16"
```

**MicroK8s:**
```yaml
kubernetes_distribution: "microk8s"
# microk8s_channel is set in vars/versions.yml
microk8s_addons:
  - dns
  - hostpath-storage
  - ingress  # Traefik
microk8s_cluster_cidr: "10.1.0.0/16"
microk8s_service_cidr: "10.152.183.0/24"
# Optional: microk8s_metallb_range, calico_ip_autodetection, microk8s_cluster_route_rules
```

`kserve_ingress_domain` (hostname suffix for model Ingresses) applies to both distributions. Both use Traefik as the ingress controller: built into K3S, the `ingress` addon on MicroK8s.

#### Kubeconfig Paths

| Distribution | Default Path |
|-------------|--------------|
| K3S | `/etc/rancher/k3s/k3s.yaml` |
| MicroK8s | `/var/snap/microk8s/current/credentials/client.config` |
| External | `/etc/kubernetes/admin.conf` (set `kubeconfig_paths.external` to your cluster's kubeconfig on the node) |

#### Key Differences

| Aspect | K3S | MicroK8s |
|--------|-----|----------|
| Install | `curl get.k3s.io \| sh` | `snap install microk8s --classic` |
| kubectl | System-wide | `microk8s kubectl` or alias |
| Base storage class | `local-path` | `microk8s-hostpath` (the NFS provisioner then adds `mlstorage`, the class the models use) |
| Service restart | `systemctl restart k3s` | `microk8s stop && microk8s start` |

#### Validation

The validation playbooks check the components of the distribution set in `kubernetes_distribution`:

```bash
# Full stack validation (works for both K3S and MicroK8s)
./scripts/validate-stack.sh
```

The validation reports show:
- Distribution type (K3S or MicroK8s)
- Distribution version
- Distribution-specific storage provisioner status
- Optional components marked as "OPTIONAL" (e.g., metrics-server on MicroK8s)

---

### Disclaimer

The information presented in this document is for informational purposes only and may contain technical inaccuracies, omissions, and typographical errors. The information contained herein is subject to change and may be rendered inaccurate for many reasons, including but not limited to product and roadmap changes, component and motherboard version changes, new model and/or product releases, product differences between differing manufacturers, software changes, BIOS flashes, firmware upgrades, or the like. Any computer system has risks of security vulnerabilities that cannot be completely prevented or mitigated. AMD assumes no obligation to update or otherwise correct or revise this information. However, AMD reserves the right to revise this information and to make changes from time to time to the content hereof without obligation of AMD to notify any person of such revisions or changes.

---
### Trademarks and Product Names

AMD, the AMD Arrow logo, AMD Instinct, AMD EPYC, ROCm, and combinations thereof are trademarks of Advanced Micro Devices, Inc.

Kubernetes® is a registered trademark of The Linux Foundation in the United States and/or other countries. K3s® and MicroK8s® are registered trademarks of their respective owners.

Docker and the Docker logo are trademarks or registered trademarks of Docker, Inc. in the United States and/or other countries. Docker, Inc. and other parties may also have trademark rights in other terms used herein.

Ubuntu is a registered trademark of Canonical Ltd. Red Hat and OpenShift are trademarks or registered trademarks of Red Hat, Inc. or its subsidiaries in the United States and other countries.

---
**Last Updated:** December 2026

**Version:** 1.7
