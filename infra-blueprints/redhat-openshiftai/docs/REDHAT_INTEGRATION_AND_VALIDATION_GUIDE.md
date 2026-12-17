<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# Red Hat OpenShift AI Integration and Validation Guide with AMD GPU

A comprehensive step-by-step guide for deploying and validating Red Hat OpenShift AI with AMD Instinct GPU support on x86 servers.

This guide provides **two installation methods**:
- **Ansible Playbooks** (Recommended) - Automated, repeatable deployments
- **Manual CLI** - Direct `oc` commands for learning or custom deployments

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
   - 3.4 [Run the Pre-flight Checks](#34-run-the-pre-flight-checks)
4. [Verify Cluster Access](#4-verify-cluster-access)
   - 4.1 [Method A: Ansible Playbook Validation](#41-method-a-ansible-playbook-validation)
   - 4.2 [Method B: Manual CLI Validation](#42-method-b-manual-cli-validation)
   - 4.3 [Health Assertions](#43-health-assertions)
5. [Install AI/GPU Components](#5-install-aigpu-components)
   - 5.1 [Component Installation Order](#51-component-installation-order)
   - 5.2 [Method A: Ansible Playbook (Recommended)](#52-method-a-ansible-playbook-recommended)
   - 5.3 [Method B: Manual CLI Installation](#53-method-b-manual-cli-installation)
   - 5.4 [Verify GPU Detection](#54-verify-gpu-detection)
   - 5.5 [Verify AI Components](#55-verify-ai-components)
6. [Configure Red Hat OpenShift AI for Model Deployment](#6-configure-red-hat-openshift-ai-for-model-deployment)
   - 6.1 [Overview](#61-overview)
   - 6.2 [Create Required Secrets](#62-create-required-secrets)
   - 6.3 [Method A: Ansible Playbook](#63-method-a-ansible-playbook)
   - 6.4 [Method B: Manual CLI](#64-method-b-manual-cli)
   - 6.5 [Storage for Model Cache](#65-storage-for-model-cache)
   - 6.6 [Deploy Models via RHOAI Dashboard](#66-deploy-models-via-rhoai-dashboard)
   - 6.7 [Deploy Models via CLI](#67-deploy-models-via-cli)
   - 6.8 [Monitor Deployment](#68-monitor-deployment)
   - 6.9 [Test Model Endpoint](#69-test-model-endpoint)
   - 6.10 [Validate AIM Deployments](#610-validate-aim-deployments)
   - 6.11 [Generate Consolidated Report](#611-generate-consolidated-report)
7. [Appendix](#appendix)
   - A. [Troubleshooting](#a-troubleshooting)
   - B. [Teardown](#b-teardown)
   - C. [DNS Configuration for Routes](#c-dns-configuration-for-routes)
   - D. [AMD GPU Metrics](#d-amd-gpu-metrics)
   - E. [Kernel Module Management (KMM) and AMD GPU Driver](#e-kernel-module-management-kmm-and-amd-gpu-driver)
   - F. [Model Deployment via RHOAI Dashboard](#f-model-deployment-via-rhoai-dashboard)
   - G. [References](#g-references)

---

## 1. Overview

This guide provides detailed instructions for deploying an AI/ML infrastructure using:

- **Red Hat OpenShift Container Platform (OCP)** - Enterprise Kubernetes platform
- **Red Hat OpenShift AI (RHOAI)** - AI/ML platform for model training and inference
- **AMD Instinct GPUs** - High-performance accelerators for AI workloads
- **AMD Inference Microservice (AIM)** - Optimized LLM inference containers

### Architecture Summary

```
+-------------------------------------------------------------------------+
|                        Red Hat OpenShift Cluster                        |
+-------------------------------------------------------------------------+
|  +------------------+  +------------------+  +------------------+       |
|  |  OpenShift AI    |  | KServe           |  | Gateway API      |       |
|  |  (RHOAI)         |  | (Standard /      |  | (built into      |       |
|  |  - Dashboard     |  |  RawDeployment)  |  |  OpenShift)      |       |
|  |  - Model Registry|  | - vLLM / AIM     |  | - Dashboard      |       |
|  |                  |  |                  |  |   ingress        |       |
|  +------------------+  +------------------+  +------------------+       |
+-------------------------------------------------------------------------+
|  +------------------+  +------------------+  +------------------+       |
|  |  AMD GPU         |  | Node Feature     |  | Kernel Module    |       |
|  |  Operator        |  | Discovery        |  | Management       |       |
|  |  - ROCm Driver   |  | (NFD)            |  | (KMM)            |       |
|  |  - Device Plugin |  |                  |  |                  |       |
|  +------------------+  +------------------+  +------------------+       |
+-------------------------------------------------------------------------+
|                    Red Hat Enterprise Linux CoreOS                      |
+-------------------------------------------------------------------------+
|  +------------------------------------------------------------------+  |
|  |                       x86 Server (UEFI)                           |  |
|  |  +------------+  +------------+  +------------+  +------------+   |  |
|  |  | AMD        |  | AMD        |  | AMD        |  | AMD        |   |  |
|  |  | Instinct   |  | Instinct   |  | Instinct   |  | Instinct   |   |  |
|  |  | MI350P     |  | MI350P     |  | MI350P     |  | MI350P     |   |  |
|  |  +------------+  +------------+  +------------+  +------------+   |  |
|  +------------------------------------------------------------------+  |
+-------------------------------------------------------------------------+
```

### Deployment Topology Options

| Topology | Control Plane | Workers | Use Case |
|----------|--------------|---------|----------|
| **Single-Node OpenShift (SNO)** | 1 | 0 | Development, PoC, Edge |
| **Compact Cluster** | 3 | 0 | Small production |
| **Standard Cluster** | 3 | 2+ | Production with GPU workers |

This guide focuses on **Single-Node OpenShift (SNO)** deployment, which is ideal for:
- Proof of concept and development
- Resource-constrained environments
- Edge deployments
- Quick validation of AI workloads

---

## 2. Prerequisites

### 2.1 Hardware Requirements

#### Provisioning Host (Control Machine)

The provisioning host is where you run Ansible playbooks to orchestrate the deployment.

| Component | Minimum | Recommended |
|-----------|---------|-------------|
| CPU | 4 cores | 8 cores |
| RAM | 8 GB | 16 GB |
| Disk | 100 GB | 200 GB |
| OS | RHEL 9.x | RHEL 10.x |
| Network | 1 GbE | 10 GbE |

#### SNO Node (Single-Node OpenShift)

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

> **Note:** The AMD AIM serving runtimes in this guide are configured for **gfx950** (`PYTORCH_ROCM_ARCH=gfx950`). On MI325X or MI300X (gfx942), change that value before deploying (see Section 6.4). This configuration has been tested on MI350P.


### 2.2 Software Requirements

#### Provisioning Host Software

| Software | Version | Purpose |
|----------|---------|---------|
| RHEL | 9.x or 10.x (tested: 10.3 Beta) | Host operating system |
| Ansible Core | 2.14+ (tested: 2.16.18) | Automation engine |
| `oc` and `jq` | Match your cluster; any recent `jq` | Cluster access and JSON processing (checked by pre-flight) |
| Python | 3.12.13 | Ansible runtime |

#### Required Credentials

| Credential | Source | Purpose |
|------------|--------|---------|
| Cluster-admin kubeconfig | Your OpenShift cluster | `oc` access (`KUBECONFIG` or `~/.kube/config`) |
| HuggingFace Token (optional) | [huggingface.co](https://huggingface.co/settings/tokens) | Gated model downloads (`huggingface_token`) |
| Docker Hub Credentials (optional) | docker.io | Avoid the anonymous pull rate limit for AIM images (`dockerhub_username`, `dockerhub_token`) |

### 2.3 Tested Configuration

This guide has been validated with the following hardware and software configuration.

#### Hardware Configuration

**Provisioning Host:**

| Component | Specification |
|-----------|--------------|
| CPU | 1x AMD EPYC 9355P (32 cores, 64 threads) |
| RAM | 754 GB |
| Root Disk | 894 GB NVMe |
| Data Disk | 1.7 TB NVMe |
| OS | RHEL 10.3 Beta |

**SNO Node:**

| Component | Specification |
|-----------|--------------|
| CPU | 2x AMD EPYC 9275F (48 cores total, 96 threads) |
| RAM | 2.2 TB |
| Root Disk | 894 GB NVMe |
| Data Disk | 1.7 TB NVMe |
| GPU | 2x AMD Instinct MI350P (Device ID: 75a8) |
| OS | Red Hat Enterprise Linux CoreOS 9.8 |
| BMC | Redfish-compliant |

#### Software Stack

| Component | Version | Notes |
|-----------|---------|-------|
| OpenShift Container Platform | 4.22.0 | Single Node OpenShift |
| Red Hat Enterprise Linux CoreOS | 9.8 | Immutable OS |
| Kubernetes | v1.35.5 | Bundled with OCP |
| Red Hat OpenShift AI | 3.4.6 | Self-managed (`stable-3.4` channel) |
| AMD GPU Operator | 1.5.2 | OLM (certified-operators, `alpha` channel) |
| AMD GPU Driver | 31.30 | ROCm amdgpu driver built by KMM; amdgpu kernel module 6.19.4 |
| vLLM | 0.19.x | LLM inference engine (AMD AIM image; the version varies by model image) |
| PyTorch | 2.10.0 | Deep learning framework (AMD AIM image) |
| KServe | 0.17.0 | Model serving (shipped with RHOAI 3.4.6) |
| Node Feature Discovery | 4.22.0 | Hardware detection |
| Kernel Module Management | 2.7.1 | Driver lifecycle |

---

## 3. Setup Environment

### 3.1 Choose Your Installation Method

| Method | Best For | Requirements |
|--------|----------|--------------|
| **Ansible Playbooks** | Production, repeatable deployments | Ansible Core 2.14+, oc, jq |
| **Manual CLI** | Learning, custom deployments, troubleshooting | oc |

### 3.2 Install Required Tools

#### For Both Methods

```bash
# Install OpenShift CLI
curl -LO https://mirror.openshift.com/pub/openshift-v4/clients/ocp/latest/openshift-client-linux.tar.gz
tar -xzf openshift-client-linux.tar.gz
sudo mv oc kubectl /usr/local/bin/

# Verify installation
oc version
```

> **Note:** Use an `oc` version that matches your cluster. The Ansible method only checks that `oc` is installed.

#### Cluster-Admin Access for `oc`

`deploy.sh` fails without cluster-admin access. Log in as `kubeadmin` with the password the OpenShift installer wrote to `<install dir>/auth/kubeadmin-password`, or point `KUBECONFIG` at the installer's admin kubeconfig (default `~/.kube/config`):

```bash
oc login https://api.<cluster-domain>:6443 -u kubeadmin \
  -p "$(cat <install dir>/auth/kubeadmin-password)"
# or: export KUBECONFIG=<install dir>/auth/kubeconfig
oc whoami                               # kube:admin (or system:admin with the kubeconfig)
oc auth can-i '*' '*'                   # should print "yes"
```

#### For Ansible Playbooks (Recommended)

```bash
# Get the blueprints repository and go to this blueprint
git clone https://github.com/amd-enterprise-ai/solution-blueprints.git
cd solution-blueprints/infra-blueprints/redhat-openshiftai

# Install Ansible Core and jq
sudo dnf install -y ansible-core python3-pip jq
```

The playbooks use only built-in Ansible modules, so no extra collections are needed.

### 3.3 Configure Variables (Ansible Method Only)

If using Ansible playbooks, review the inventory and configure the variables. There is no provisioning-host setup step: install `oc`, `jq` and `ansible-core` yourself (Section 3.2). The playbooks install onto an **existing** cluster; there are no network, BMC or DNS variables.

#### 3.3.0 Review the Inventory

All playbooks run on the local machine against the `local` group in `inventory.ini` (the default inventory in `ansible.cfg`):

```ini
[local]
localhost ansible_connection=local ansible_python_interpreter=/usr/bin/python3
```

No sudo (BECOME) password is needed. The playbooks talk to the cluster with `oc` and `$KUBECONFIG`.

#### 3.3.1 Configure secrets.yml (Optional)

All values are optional:

```bash
cp vars/secrets.yml.example vars/secrets.yml
```

Edit `vars/secrets.yml` and set what you need:

- **`huggingface_token`**: stored as the secret `hf-token` in the `ai-workloads` project; needed only for gated models
- **`dockerhub_username` / `dockerhub_token`**: stored as the pull secret `dockerhub-pull-secret`. The AIM images (`docker.io/amdenterpriseai/*`) are public, so credentials only avoid Docker Hub's anonymous rate limit

**Optional but Recommended**: Encrypt the secrets file:

```bash
ansible-vault encrypt vars/secrets.yml
```

If encrypted, add `--ask-vault-pass` when you run `ansible-playbook` directly. Only the Step 3 playbook (`03_setup_openshift_ai.yml`) reads `secrets.yml`; Steps 1 and 2 do not.

#### 3.3.2 Configure configuration.yml

Edit `vars/configuration.yml`. The defaults work for a single-node cluster with an extra data disk; review these:

- **`gpu_enabled`**: install KMM, the image registry, the amdgpu blacklist and the AMD GPU Operator (default: `true`; set `false` for a cluster without AMD GPUs)
- **`gpu_machineconfig_pool`**: MachineConfigPool that gets the amdgpu blacklist and is **rebooted** (default: `auto` = `master` on a single-node cluster, otherwise `worker`)
- **`model_storage_backend`**: `lvms` (default), `nfs`, `storageclass` or `none` (Section 6.5)
- **`lvms_device_paths`**: free disk for LVMS (default: `["/dev/nvme1n1"]`); used only with the `lvms` backend. Find available disks: `oc debug node/<node-name> -- chroot /host lsblk`
- **`model_cache_size`**: size of the AI model cache PVC (default: `500Gi`)
- **`gateway_domain`**: domain of the RHOAI dashboard gateway (default: empty = the cluster apps domain)
- **`kubeconfig_path`**: defaults to `$KUBECONFIG`, then `~/.kube/config`

#### 3.3.3 Review versions.yml (Optional)

The `vars/versions.yml` file contains the channels for the OLM-managed operators and the AMD driver version:

| Variable | Default | Component |
|----------|---------|-----------|
| `nfd_channel` | `stable` | Node Feature Discovery |
| `kmm_channel` | `stable` | Kernel Module Management |
| `amd_gpu_operator_channel` | `alpha` | AMD GPU Operator (installs latest available version) |
| `amd_kmm_driver_version` | `31.30` | AMD GPU driver built by KMM |
| `lvms_operator_channel` | `stable-4.22` | LVM Storage (must match the OCP minor version) |
| `rhoai_channel` | `stable-3.4` | Red Hat OpenShift AI |

### 3.4 Run the Pre-flight Checks

Log in as cluster-admin first (Section 3.2). The pre-flight checks use `$KUBECONFIG`, falling back to `~/.kube/config` (`kubeconfig_path` in `vars/configuration.yml`). They make no changes to the cluster.

#### Method A: Ansible Playbook

```bash
./scripts/deploy.sh --tags step1     # or: ansible-playbook playbooks/01_preflight.yml
```

`deploy.sh` first checks that `ansible-playbook`, `oc` and `jq` are on the PATH and that `oc whoami` works, then asks for confirmation (`-y` skips the prompt). The playbook then checks:

| Check | Fails when |
|-------|-----------|
| `oc` and `jq` are on the PATH | A tool is missing |
| The kubeconfig file exists | The file in `kubeconfig_path` is missing |
| Cluster access (`oc whoami`) | Not logged in, or the API is unreachable |
| Cluster-admin (`oc auth can-i '*' '*' --all-namespaces`) | The answer is not `yes` |
| All nodes are Ready | Any node is not `Ready` |
| `redhat-operators` and `certified-operators` catalogs in `openshift-marketplace` | A catalog is not `READY` (NFD, KMM and OpenShift AI come from `redhat-operators`; the AMD GPU Operator from `certified-operators`) |
| AMD GPUs (PCI vendor `1002`) on the nodes, through a read-only `oc debug node` | Never fails; warns when no GPU is found (only when `gpu_enabled: true`) |

The summary prints the user, OpenShift version, node count, apps domain, catalog states, AMD GPUs per node and the model storage backend.

#### Method B: Manual CLI

```bash
oc auth can-i '*' '*' --all-namespaces     # yes
oc get clusterversion                       # AVAILABLE=True
oc get nodes                                # all Ready
oc get co                                   # no DEGRADED operators
oc get catalogsource -n openshift-marketplace redhat-operators certified-operators \
  -o custom-columns=NAME:.metadata.name,STATE:.status.connectionState.lastObservedState   # READY
oc debug node/<node-name> -- chroot /host sh -c 'grep -l 0x1002 /sys/bus/pci/devices/*/vendor'   # AMD PCI devices
```

---

## 4. Verify Cluster Access

This guide assumes you have an operational Red Hat OpenShift cluster (Single-Node or multi-node) with:
- Cluster accessible via `oc` CLI
- Administrative access (kubeadmin or cluster-admin role)
- Network connectivity to cluster API and routes

> **Note:** This blueprint does not install OpenShift. If you don't have a cluster yet, install one first; consult [Red Hat's official installation documentation](https://docs.redhat.com/en/documentation/openshift_container_platform/) and engage Red Hat support for architecture planning.

### 4.1 Method A: Ansible Playbook Validation

Run the cluster validation playbook for comprehensive health checks with generated reports:

```bash
# Run validation
ansible-playbook playbooks/validate_cluster.yml

# or run all validations at once (Section 6.11)
./scripts/validate-stack.sh
```

#### What This Playbook Validates

The report's **Cluster Components** table, from the validated cluster:

| Component | Version | Status | Remarks |
|-----------|---------|--------|---------|
| **Red Hat Enterprise Linux CoreOS** | Red Hat Enterprise Linux CoreOS 9.8.20260520-0 (Plow) | Ready | Node: sno-0.sno.ocp.local |
| **Kernel** | 5.14.0-687.11.1.el9_8.x86_64 | Ready | amd64 |
| **Red Hat OpenShift Container Platform** | 4.22.0 | Available | Single Node OpenShift (SNO) (1 node) |
| **Kubernetes (kubelet)** | v1.35.5 | Ready | Node sno-0.sno.ocp.local |
| **Container Runtime** | cri-o://1.35.3-13.rhaos4.22.git5a749ba.el9 | Ready | - |
| **Helm** | v3.21.2 | Installed | - |
| **Cluster Operators** | 34/34 Available | Healthy | 0 degraded |
| **API Server** | 4.22.0 | Available | - |
| **etcd** | - | Healthy | 1 members are available |
| **Authentication** | - | Available | - |
| **Network (OVNKubernetes)** | - | Available | Cluster: 10.128.0.0/14, Service: 172.30.0.0/16 |
| **Ingress** | - | Available | apps.sno.ocp.local |
| **Storage** | - | Available | lvms-vg1 |
| **Image Registry** | - | Available | Managed |
| **Console** | - | Available | https://console-openshift-console.apps.sno.ocp.local |
| **AMD GPU** | AMD Instinct MI350P | Ready | 2 total, 2 allocatable, gfx950 (75a8) |
| **GPU Device Plugin** | - | Running | 0 pod(s) using GPU |
| **GPU Driver (KMM)** | 6.19.4 | Loaded | SR-IOV: True |

#### Generated Reports

| Report | Location | Description |
|--------|----------|-------------|
| **JSON** | `reports/cluster-status.json` | Machine-readable cluster state |
| **Markdown** | `reports/cluster-status-<timestamp>.md` | Human-readable summary |
| **HTML** | `reports/cluster-status-<timestamp>.html` | Visual dashboard report |

### 4.2 Method B: Manual CLI Validation

Verify cluster health using direct `oc` commands:

```bash
# Verify nodes are ready
oc get nodes
# All nodes should show STATUS=Ready

# Check cluster version
oc get clusterversion
# Should show AVAILABLE=True

# Check all cluster operators
oc get co
# All operators should show AVAILABLE=True, PROGRESSING=False, DEGRADED=False
# (right after install or an upgrade, wait until PROGRESSING settles to False)

# Check for any degraded operators
oc get co -o json | jq -r '.items[] | select(any(.status.conditions[]; .type=="Degraded" and .status=="True")) | .metadata.name'
# Should return empty (no degraded operators)

# Verify API server is responding
oc whoami
oc cluster-info

# Check etcd health
oc get etcd cluster -o jsonpath='{.status.conditions[?(@.type=="EtcdMembersAvailable")].status}'
# Should return "True"

# Check MachineConfigPool status
oc get mcp
# Should show UPDATED=True, UPDATING=False, DEGRADED=False

# Check image registry status
oc get configs.imageregistry.operator.openshift.io/cluster -o jsonpath='{.spec.managementState}'
# "Managed" = registry running; "Removed" = default on bare metal until storage is configured;
# "Unmanaged" is also possible. AI image builds need "Managed".

# Get console URL
oc whoami --show-console
```

### 4.3 Health Assertions

Before proceeding, verify:

- All cluster operators are `Available=True`
- etcd is healthy with quorum
- All nodes are in `Ready` state
- MachineConfigPool is not updating or degraded

**Note:** GPU device plugin and driver status will show "Not Installed" until you complete Section 5 (Install AI/GPU Components).

If all checks pass, the cluster is ready for AI/GPU component installation.

---

## 5. Install AI/GPU Components

### 5.1 Component Installation Order

The playbook installs components in dependency order:

```
+------------------------------------------------------------------+
| Step 1: Node Feature Discovery (NFD)                              |
|   - Detects GPU hardware                                          |
|   - Labels nodes with GPU capabilities                            |
+------------------------------------------------------------------+
                                 |
                                 v
+------------------------------------------------------------------+
| Step 2: Kernel Module Management (KMM)                            |
|   - Manages out-of-tree kernel modules                            |
|   - Required for GPU driver loading                               |
+------------------------------------------------------------------+
                                 |
                                 v
+------------------------------------------------------------------+
| Step 3: Image Registry                                            |
|   - Enable internal registry                                      |
|   - Required for GPU driver builds                                |
+------------------------------------------------------------------+
                                 |
                                 v
+------------------------------------------------------------------+
| Step 4: amdgpu Kernel Module Blacklist                            |
|   - MachineConfig to blacklist in-kernel amdgpu                   |
|   - Node reboots automatically (~5-10 minutes)                    |
+------------------------------------------------------------------+
                                 |
                                 v
+------------------------------------------------------------------+
| Step 5: AMD GPU Operator                                          |
|   - Installed via OLM (certified-operators)                       |
|   - Builds and loads ROCm drivers                                 |
|   - Deploys device plugin and metrics exporter                    |
+------------------------------------------------------------------+
                                 |
                                 v
+------------------------------------------------------------------+
| Step 6: Red Hat OpenShift AI (RHOAI)                              |
|   - RHOAI Operator                                                |
|   - DataScienceCluster with KServe in Standard (RawDeployment)    |
|   - GatewayConfig for the RHOAI dashboard                         |
+------------------------------------------------------------------+
```

### 5.2 Method A: Ansible Playbook (Recommended)

All six components are installed by Step 2 of `site.yml` (`playbooks/02_install_ai_components.yml`). Step 1 is the pre-flight check (Section 3.4).

#### Install All Components

```bash
./scripts/deploy.sh --tags step2     # or: ansible-playbook site.yml --tags step2
# equivalent: ansible-playbook playbooks/02_install_ai_components.yml
```

`deploy.sh` asks for confirmation before it starts, because step 2 reboots the GPU nodes; add `-y` to skip the prompt.

> **Note:** Steps 2-5 (KMM, image registry, amdgpu blacklist and AMD GPU Operator) only run when `gpu_enabled: true` in `vars/configuration.yml`. With `false`, those tasks (including `--tags kmm`, `--tags gpu-operator` and so on) are skipped without an error. NFD is not gated by `gpu_enabled`.

> **Note:** The amdgpu blacklist MachineConfig **reboots the nodes** of the pool set by `gpu_machineconfig_pool` (`auto`: `master` on a single-node cluster, `worker` otherwise). After the reboot, KMM builds the AMD GPU driver on the cluster; the playbook waits up to about 30 minutes for `amd.com/gpu` to appear on the nodes. If the driver build fails, fix the cause and re-run the step; the playbook cleans up the failed build and rebuilds the driver.

#### Install Individual Components

You can install components individually using tags:

```bash
# Step 1: Node Feature Discovery (NFD)
ansible-playbook playbooks/02_install_ai_components.yml --tags nfd

# Step 2: Kernel Module Management (KMM)
ansible-playbook playbooks/02_install_ai_components.yml --tags kmm

# Step 3: Image Registry
ansible-playbook playbooks/02_install_ai_components.yml --tags image-registry

# Step 4: amdgpu Kernel Module Blacklist
ansible-playbook playbooks/02_install_ai_components.yml --tags gpu-blacklist

# Step 5: AMD GPU Operator
ansible-playbook playbooks/02_install_ai_components.yml --tags gpu-operator

# Step 6: Red Hat OpenShift AI (RHOAI)
ansible-playbook playbooks/02_install_ai_components.yml --tags openshift-ai

# Steps 1-5 together (all GPU components, including NFD)
ansible-playbook playbooks/02_install_ai_components.yml --tags gpu
```

### 5.3 Method B: Manual CLI Installation

For manual installation using direct `oc` commands, follow the steps below. Execute each step in order.

#### Step 1: Install Node Feature Discovery (NFD)

Per AMD OpenShift guide: Use Red Hat's NFD Operator for GPU detection.

```bash
# Create namespace with cluster monitoring
cat <<EOF | oc apply -f -
apiVersion: v1
kind: Namespace
metadata:
  name: openshift-nfd
  labels:
    openshift.io/cluster-monitoring: "true"
EOF

# Create OperatorGroup
cat <<EOF | oc apply -f -
apiVersion: operators.coreos.com/v1
kind: OperatorGroup
metadata:
  name: nfd-operator-group
  namespace: openshift-nfd
spec:
  targetNamespaces:
    - openshift-nfd
EOF

# Subscribe to operator
cat <<EOF | oc apply -f -
apiVersion: operators.coreos.com/v1alpha1
kind: Subscription
metadata:
  name: nfd
  namespace: openshift-nfd
spec:
  channel: stable
  installPlanApproval: Automatic
  name: nfd
  source: redhat-operators
  sourceNamespace: openshift-marketplace
EOF

# Wait for operator
oc wait csv -n openshift-nfd \
  -l operators.coreos.com/nfd.openshift-nfd \
  --for=jsonpath='{.status.phase}'=Succeeded --timeout=300s

# Create NFD instance with AMD GPU detection rules
cat <<EOF | oc apply -f -
apiVersion: nfd.openshift.io/v1
kind: NodeFeatureDiscovery
metadata:
  name: amd-gpu-operator-nfd-instance
  namespace: openshift-nfd
spec:
  workerConfig:
    configData: |
      core:
        sleepInterval: 60s
      sources:
        pci:
          deviceClassWhitelist:
            - "0200"
            - "03"
            - "12"
          deviceLabelFields:
            - "vendor"
            - "device"
        custom:
        - name: amd-gpu
          labels:
            feature.node.kubernetes.io/amd-gpu: "true"
          matchAny:
            - matchFeatures:
                - feature: pci.device
                  matchExpressions:
                    vendor: {op: In, value: ["1002"]}
                    device: {op: In, value: [
                      "75a3", "75a8", "75a0", "74a5", "74a2",
                      "74a0", "74a1", "74a9", "740f", "7408",
                      "740c", "738c", "738e"
                    ]}
        - name: amd-vgpu
          labels:
            feature.node.kubernetes.io/amd-vgpu: "true"
          matchAny:
            - matchFeatures:
                - feature: pci.device
                  matchExpressions:
                    vendor: {op: In, value: ["1002"]}
                    device: {op: In, value: [
                      "75b3", "75b8", "75b0", "74b9", "74b6",
                      "74b5", "74bd", "7410"
                    ]}
EOF
```

#### Step 2: Install Kernel Module Management (KMM)

```bash
# Create namespace
cat <<EOF | oc apply -f -
apiVersion: v1
kind: Namespace
metadata:
  name: openshift-kmm
EOF

# Create OperatorGroup
cat <<EOF | oc apply -f -
apiVersion: operators.coreos.com/v1
kind: OperatorGroup
metadata:
  name: kernel-module-management
  namespace: openshift-kmm
EOF

# Subscribe to operator
cat <<EOF | oc apply -f -
apiVersion: operators.coreos.com/v1alpha1
kind: Subscription
metadata:
  name: kernel-module-management
  namespace: openshift-kmm
spec:
  channel: stable
  installPlanApproval: Automatic
  name: kernel-module-management
  source: redhat-operators
  sourceNamespace: openshift-marketplace
EOF

# Wait for operator
oc wait csv -n openshift-kmm \
  -l operators.coreos.com/kernel-module-management.openshift-kmm \
  --for=jsonpath='{.status.phase}'=Succeeded --timeout=600s
```

#### Step 3: Enable Image Registry

The image registry is required for KMM to store built GPU driver images. See [Appendix E](#e-kernel-module-management-kmm-and-amd-gpu-driver) for details on how KMM uses the registry.

```bash
# Enable registry with emptyDir storage
oc patch configs.imageregistry.operator.openshift.io/cluster \
  --type merge \
  --patch '{"spec":{"managementState":"Managed","storage":{"emptyDir":{}}}}'

# Wait for registry pods
oc wait pod -n openshift-image-registry \
  -l docker-registry=default --for=condition=Ready --timeout=300s
```

> **Note:** For production multi-node clusters, use persistent storage (PVC with ReadWriteMany) instead of `emptyDir`.

#### Step 4: Blacklist In-Kernel amdgpu Module

> **WARNING:** This will cause the node to reboot automatically.

```bash
cat <<EOF | oc apply -f -
apiVersion: machineconfiguration.openshift.io/v1
kind: MachineConfig
metadata:
  labels:
    machineconfiguration.openshift.io/role: master   # use "worker" for GPU worker nodes
  name: amdgpu-module-blacklist
spec:
  config:
    ignition:
      version: 3.2.0
    storage:
      files:
        - path: "/etc/modprobe.d/amdgpu-blacklist.conf"
          mode: 420
          overwrite: true
          contents:
            source: "data:text/plain;base64,YmxhY2tsaXN0IGFtZGdwdQo="
EOF

# Wait for node reboot and MCP update (5-10 minutes)
oc get mcp master -w     # use worker for GPU worker nodes
# Wait until UPDATED=True and UPDATING=False
```

#### Step 5: Install AMD GPU Operator via OLM

The AMD GPU Operator is available in the certified-operators catalog. This follows AMD's official OpenShift installation guide and provides:

- **Native OpenShift integration** - Uses OLM for lifecycle management
- **Automatic updates** - Operator updates managed by OLM
- **Red Hat certified** - Available in the certified-operators catalog
- **Simplified installation** - No manual Helm chart management required

Reference: https://instinct.docs.amd.com/projects/gpu-operator/en/latest/installation/openshift-olm.html

```bash
# Create namespace
cat <<EOF | oc apply -f -
apiVersion: v1
kind: Namespace
metadata:
  name: openshift-amd-gpu
  labels:
    openshift.io/cluster-monitoring: "true"
EOF

# Create OperatorGroup (AllNamespaces mode: the operator's CSV does not support
# OwnNamespace, so do not set targetNamespaces)
cat <<EOF | oc apply -f -
apiVersion: operators.coreos.com/v1
kind: OperatorGroup
metadata:
  name: amd-gpu-operator-group
  namespace: openshift-amd-gpu
spec: {}
EOF

# Subscribe to AMD GPU Operator
cat <<EOF | oc apply -f -
apiVersion: operators.coreos.com/v1alpha1
kind: Subscription
metadata:
  name: amd-gpu-operator
  namespace: openshift-amd-gpu
spec:
  channel: alpha
  installPlanApproval: Automatic
  name: amd-gpu-operator
  source: certified-operators
  sourceNamespace: openshift-marketplace
EOF

# Wait for operator CSV to be ready
oc wait csv -n openshift-amd-gpu \
  -l operators.coreos.com/amd-gpu-operator.openshift-amd-gpu \
  --for=jsonpath='{.status.phase}'=Succeeded --timeout=600s

# Wait for DeviceConfig CRD to be available
oc get crd deviceconfigs.amd.com

# Wait for the builder ServiceAccount registry credentials (needed by the KMM driver build)
until oc get sa builder -n openshift-amd-gpu -o jsonpath='{.imagePullSecrets[*].name}' | grep -q dockercfg; do sleep 10; done

# Create DeviceConfig
# Note: driver version "31.30" matches vars/versions.yml
cat <<EOF | oc apply -f -
apiVersion: amd.com/v1alpha1
kind: DeviceConfig
metadata:
  name: test-cr
  namespace: openshift-amd-gpu
spec:
  driver:
    enable: true
    useSourceImage: true
    image: image-registry.openshift-image-registry.svc:5000/openshift-amd-gpu/amdgpu_kmod
    version: "31.30"
  devicePlugin:
    enableDevicePlugin: true
    enableNodeLabeller: true
  metricsExporter:
    enable: true
    prometheus:
      serviceMonitor:
        enable: true
        interval: "60s"
        attachMetadata:
          node: true
  selector:
    "feature.node.kubernetes.io/amd-gpu": "true"
EOF
```

> **Note:** The driver version `31.30` specified above corresponds to the AMD KMM driver version defined in `vars/versions.yml`. Ensure this matches the version in your configuration.

#### Step 6: Install Red Hat OpenShift AI

```bash
# Create namespace
cat <<EOF | oc apply -f -
apiVersion: v1
kind: Namespace
metadata:
  name: redhat-ods-operator
  labels:
    openshift.io/cluster-monitoring: "true"
EOF

# Create OperatorGroup
cat <<EOF | oc apply -f -
apiVersion: operators.coreos.com/v1
kind: OperatorGroup
metadata:
  name: rhods-operator-group
  namespace: redhat-ods-operator
spec: {}
EOF

# Subscribe to operator
cat <<EOF | oc apply -f -
apiVersion: operators.coreos.com/v1alpha1
kind: Subscription
metadata:
  name: rhods-operator
  namespace: redhat-ods-operator
spec:
  channel: stable-3.4
  installPlanApproval: Automatic
  name: rhods-operator
  source: redhat-operators
  sourceNamespace: openshift-marketplace
EOF

# Wait for operator
oc wait csv -n redhat-ods-operator \
  -l operators.coreos.com/rhods-operator.redhat-ods-operator \
  --for=jsonpath='{.status.phase}'=Succeeded --timeout=600s

# Create DSCInitialization
cat <<EOF | oc apply -f -
apiVersion: dscinitialization.opendatahub.io/v2
kind: DSCInitialization
metadata:
  name: default-dsci
spec:
  applicationsNamespace: redhat-ods-applications
  monitoring:
    managementState: Managed
    namespace: redhat-ods-monitoring
  trustedCABundle:
    managementState: Managed
EOF

sleep 30

# Create DataScienceCluster
# KServe runs in Standard (RawDeployment) mode — the only mode in RHOAI 3.x
cat <<EOF | oc apply -f -
apiVersion: datasciencecluster.opendatahub.io/v2
kind: DataScienceCluster
metadata:
  name: default-dsc
spec:
  components:
    dashboard:
      managementState: Managed
    workbenches:
      managementState: Removed
    kserve:
      managementState: Managed
      rawDeploymentServiceConfig: Headless
      modelsAsService:
        managementState: Removed
      wva:
        managementState: Removed
    aipipelines:
      managementState: Removed
    ray:
      managementState: Removed
    trainingoperator:
      managementState: Removed
    trainer:
      managementState: Removed
    modelregistry:
      managementState: Managed
EOF

sleep 60

# Create GatewayConfig (RHOAI dashboard ingress via OpenShift's built-in Gateway API)
# Replace apps.sno.ocp.local with your cluster's apps domain:
#   oc get ingresses.config.openshift.io cluster -o jsonpath='{.spec.domain}'
# (Method A renders cluster-config/operators/openshift-ai/gatewayconfig.yaml with that domain
#  automatically, or with gateway_domain from vars/configuration.yml if set.)
cat <<EOF | oc apply -f -
apiVersion: services.platform.opendatahub.io/v1alpha1
kind: GatewayConfig
metadata:
  name: default-gateway
spec:
  domain: apps.sno.ocp.local
  authProxyTimeout: 5s
  certificate:
    secretName: data-science-gatewayconfig-tls
    type: OpenshiftDefaultIngress
  cookie:
    expire: 24h0m0s
    refresh: 1h0m0s
  enableK8sTokenValidation: true
  verifyProviderCertificate: true
EOF

oc wait gatewayconfig default-gateway --for=condition=Ready --timeout=300s

# Verify KServe is ready
oc get datasciencecluster default-dsc \
  -o jsonpath='{.status.conditions[?(@.type=="KserveReady")].status}'
```

#### Quick Verification

After completing all 6 steps, verify the installation with these commands:

```bash
# Check all operators are ready
oc get csv -A | grep -E '(nfd|kmm|gpu|rhods)' | grep Succeeded

# Check NFD instance and pods
oc get nodefeaturediscovery -n openshift-nfd
oc get pods -n openshift-nfd

# Check NFD detected the AMD GPU (nodes should be listed)
oc get nodes -l feature.node.kubernetes.io/amd-gpu=true

# Check KMM operator pods
oc get pods -n openshift-kmm

# Check image registry pod and service
oc get pods -n openshift-image-registry -l docker-registry=default
oc get service -n openshift-image-registry image-registry

# Check the in-kernel amdgpu module is blacklisted
oc debug node/<node-name> -- chroot /host cat /etc/modprobe.d/amdgpu-blacklist.conf

# Check GPU operator pods
oc get pods -n openshift-amd-gpu

# Check the DeviceConfig exists
oc get deviceconfig -n openshift-amd-gpu

# Check the driver loaded and the node advertises GPUs (should be > 0)
oc get nodes -o jsonpath='{.items[*].status.capacity.amd\.com/gpu}{"\n"}'

# Check RHOAI
oc get datasciencecluster default-dsc

# Check RHOAI dashboard gateway
oc get gatewayconfig default-gateway
```

**If all commands show healthy status**, proceed to Section 5.4 for detailed GPU verification and Section 5.5 for AI components validation.

**If any component shows errors**, check the troubleshooting section in [Appendix A](#a-troubleshooting).

### 5.4 Verify GPU Detection

Run these verification commands regardless of which installation method you used.

```bash
# Check GPU node labels
oc get nodes -o yaml | grep amd.com/gpu
```

Example output:

```
      amd.com/gpu.cu-count: "128"
      amd.com/gpu.device-id: "75a8"
      amd.com/gpu.driver-version: "6.19.4"
      amd.com/gpu.family: "AI"
      amd.com/gpu.product-name: "AMD_Instinct_MI350P"
      amd.com/gpu.simd-count: "512"
      amd.com/gpu.vram: "144G"
      beta.amd.com/gpu.cu-count: "128"
      beta.amd.com/gpu.cu-count.128: "2"
      beta.amd.com/gpu.device-id: "75a8"
      beta.amd.com/gpu.device-id.75a8: "2"
      beta.amd.com/gpu.family: "AI"
      beta.amd.com/gpu.family.AI: "2"
      beta.amd.com/gpu.product-name: "AMD_Instinct_MI350P"
      beta.amd.com/gpu.product-name.AMD_Instinct_MI350P: "2"
      beta.amd.com/gpu.simd-count: "512"
      beta.amd.com/gpu.simd-count.512: "2"
      beta.amd.com/gpu.vram: "144G"
      beta.amd.com/gpu.vram.144G: "2"
      amd.com/gpu: "2"
```

```bash
# Verify GPU operator pods
oc get pods -n openshift-amd-gpu
```

Example output:

```
NAME                                                   READY   STATUS
amd-gpu-operator-controller-manager-5dccb4cbf8-th5qn   1/1     Running
test-cr-device-plugin-jfjmq                             1/1     Running
test-cr-metrics-exporter-46zh5                          1/1     Running
test-cr-node-labeller-zqfjc                             1/1     Running
```

```bash
# Check GPU resources on node
oc describe node sno-0.sno.ocp.local | grep -A 5 "Allocatable:"
```

Example output:

```
Allocatable:
  amd.com/gpu:        2
  cpu:                95500m
  ephemeral-storage:  862137112786
  hugepages-1Gi:      0
  hugepages-2Mi:      0
```

```bash
# Verify device plugin is running
oc get daemonset -n openshift-amd-gpu
```

Example output:

```
NAME                    DESIRED CURRENT READY UP-TO-DATE AVAILABLE AGE
test-cr-device-plugin   1       1       1     1          1         3d5h
  NODE SELECTOR:
    feature.node.kubernetes.io/amd-gpu=true,
    kmm.node.kubernetes.io/openshift-amd-gpu.test-cr.ready=

test-cr-metrics-exporter 1      1       1     1          1         3d5h
  NODE SELECTOR:
    feature.node.kubernetes.io/amd-gpu=true,
    kmm.node.kubernetes.io/openshift-amd-gpu.test-cr.ready=

test-cr-node-labeller   1       1       1     1          1         3d5h
  NODE SELECTOR:
    feature.node.kubernetes.io/amd-gpu=true
```

### 5.5 Verify AI Components

#### Method A: Ansible Playbook

```bash
ansible-playbook playbooks/validate_ai_components.yml
# optional: --tags nfd|kmm|gpu|gpu-operator|gpu-driver|hardware-profile|gateway|openshift-ai|kserve|image-registry
```

The playbook checks NFD, KMM, the image registry, the AMD GPU Operator and driver, the Hardware Profile, the dashboard gateway, the RHOAI operator, the DataScienceCluster (KServe, Dashboard, ModelRegistry, deployment mode).

> **Note:** The Hardware Profile is created by Step 3 (`--tags step3`, Section 6.3), so that check does not pass after Step 2 alone.

Reports generated in `reports/`:
- `ai-components-<timestamp>.html`
- `ai-components-<timestamp>.md`
- `ai-components.json` (latest run; read by `validate_stack.yml`, Section 6.11)

#### Method B: Manual CLI

```bash
# Check all operator subscriptions
oc get csv -A | grep -E '(nfd|kmm|gpu|rhods)'

# Verify DataScienceCluster status (condition, status, reason)
oc get datasciencecluster default-dsc \
  -o jsonpath='{range .status.conditions[*]}{.type}{"\t"}{.status}{"\t"}{.reason}{"\n"}{end}' | column -t
```

Example output:

```
Ready                                        True
ProvisioningSucceeded                        True
ComponentsReady                              True
AIPipelinesReady                             False  Removed
DashboardReady                               True
FeastOperatorReady                           False  Removed
KserveLLMInferenceServiceDependencies        False  Subscription not found
KserveLLMInferenceServiceWideEPDependencies  False  Subscription not found
KserveReady                                  True
KueueReady                                   False  Removed
LlamaStackOperatorReady                      False  Removed
MLflowOperatorReady                          False  Removed
ModelControllerReady                         True
ModelRegistryReady                           True
ModelsAsServiceReady                         False  Removed
RayReady                                     False  Removed
SparkOperatorReady                           False  Removed
TrainerReady                                 False  Removed
TrainingOperatorReady                        False  Removed
TrustyAIReady                                False  Removed
WorkbenchesReady                             False  Removed
```

> **Note:** The DataScienceCluster reports a condition for every RHOAI component, including those it does not deploy. Components set to `Removed` in the DataScienceCluster (Section 5.3) report `False` with reason `Removed`; this is expected. The two `KserveLLMInferenceService*` conditions report `False` (`Subscription not found`); this is expected, because they only apply to llm-d distributed inference, which this guide does not set up. Single-node vLLM serving is unaffected.

```bash
# Verify KServe deployment mode
oc get configmap inferenceservice-config -n redhat-ods-applications \
  -o jsonpath='{.data.deploy}'
```

Example output:

```
{
  "defaultDeploymentMode": "RawDeployment"
}
```

```bash
# Verify the RHOAI dashboard gateway (OpenShift built-in Gateway API)
oc get gateway data-science-gateway -n openshift-ingress
```

Example output:

```
NAME                   CLASS                        ADDRESS                                                                               PROGRAMMED   AGE
data-science-gateway   data-science-gateway-class   data-science-gateway-data-science-gateway-class.openshift-ingress.svc.cluster.local   True         19d
```

---

## 6. Configure Red Hat OpenShift AI for Model Deployment

### 6.1 Overview

This section configures the following components:

| Step | Component | Description |
|------|-----------|-------------|
| 1 | **ai-workloads namespace** | Project for model deployments (labelled `opendatahub.io/dashboard=true`) |
| 2 | **Secrets** | `hf-token` and, optionally, `dockerhub-pull-secret` |
| 3 | **AMD Instinct Hardware Profile** | Hardware profile (CPU, memory, `amd.com/gpu`) selectable in the RHOAI Deploy-model wizard |
| 4 | **AMD AIM Serving Runtime Templates** | Pre-configured model runtimes for vLLM |
| 5 | **Model cache storage** | The `ai-model-cache` PVC (Section 6.5) |

Steps 1-4 are `site.yml --tags step3` (`playbooks/03_setup_openshift_ai.yml`); step 5 is `--tags step4` (`playbooks/04_setup_model_storage.yml`).

### 6.2 Create Required Secrets

The secrets are created in the `ai-workloads` namespace. Create it first (the manifest is idempotent, and Sections 6.3 and 6.4 apply the same one):

```bash
oc apply -f cluster-config/applications/ai-workloads/namespace.yaml
```

With Method A (Section 6.3), set `huggingface_token`, `dockerhub_username` and `dockerhub_token` in `vars/secrets.yml` (`cp vars/secrets.yml.example vars/secrets.yml`) and the playbook creates the secrets for you. The manual commands below are the equivalent.

#### HuggingFace Token (for gated models)

```bash
oc create secret generic hf-token \
  --from-literal=token=<your-huggingface-token> \
  -n ai-workloads
```

#### Docker Hub Pull Secret (optional)

The AIM images (`docker.io/amdenterpriseai/*`) are public. Credentials only avoid Docker Hub's anonymous pull rate limit.

```bash
oc create secret docker-registry dockerhub-pull-secret \
  --docker-server=docker.io \
  --docker-username=<your-dockerhub-username> \
  --docker-password=<your-dockerhub-token> \
  -n ai-workloads
oc secrets link default dockerhub-pull-secret --for=pull -n ai-workloads
```

### 6.3 Method A: Ansible Playbook

```bash
./scripts/deploy.sh --tags step3     # or: ansible-playbook site.yml --tags step3
# equivalent: ansible-playbook playbooks/03_setup_openshift_ai.yml
```

`--tags setup` is also accepted. Add `--ask-vault-pass` to the `ansible-playbook` command only if you encrypted `vars/secrets.yml`.

This playbook creates the namespace, the `hf-token` and `dockerhub-pull-secret` secrets (from `vars/secrets.yml`, if set), and the hardware profile, and applies all `amd-aim-*-template.yaml` templates from `cluster-config/applications/ai-workloads/serving-templates/`.

To apply templates separately:

```bash
oc apply -f cluster-config/applications/ai-workloads/serving-templates/
```

### 6.4 Method B: Manual CLI

```bash
# Step 1: Create ai-workloads namespace
# (labelled opendatahub.io/dashboard=true so it appears as a project in the RHOAI dashboard)
oc apply -f cluster-config/applications/ai-workloads/namespace.yaml

# Step 2: Create AMD Instinct Hardware Profile
# (same as cluster-config/applications/ai-workloads/hardware-profile.yaml)
cat <<EOF | oc apply -f -
apiVersion: infrastructure.opendatahub.io/v1
kind: HardwareProfile
metadata:
  name: amd-instinct-gpu
  namespace: redhat-ods-applications
  labels:
    opendatahub.io/dashboard: "true"
  annotations:
    opendatahub.io/display-name: "AMD Instinct GPU"
    opendatahub.io/description: "AMD Instinct GPU for KServe single-model serving (MI300X, MI325X, MI350P/X)"
    opendatahub.io/disabled: "false"
spec:
  identifiers:
    - displayName: CPU
      identifier: cpu
      resourceType: CPU
      minCount: "2"
      defaultCount: "16"
      maxCount: "64"
    - displayName: Memory
      identifier: memory
      resourceType: Memory
      minCount: "8Gi"
      defaultCount: "128Gi"
      maxCount: "512Gi"
    - displayName: AMD GPU
      identifier: amd.com/gpu
      resourceType: Accelerator
      minCount: "1"
      defaultCount: "1"
      maxCount: "8"
  scheduling:
    type: Node
    node:
      nodeSelector: {}
      tolerations: []
EOF

# Verify
oc get hardwareprofile amd-instinct-gpu -n redhat-ods-applications

# Step 3: Apply the AMD AIM Serving Runtime Templates
oc apply -f cluster-config/applications/ai-workloads/serving-templates/
```

#### Example: Serving Runtime Template

For reference, the Gemma 4 26B template (`amd-aim-google-gemma-4-26b-template.yaml`). The outer `Template` lives in `redhat-ods-applications` and appears in the dashboard's "Serving runtime" dropdown; the `ServingRuntime` inside it is created in the project you pick when you deploy a model:

```yaml
apiVersion: template.openshift.io/v1
kind: Template
metadata:
  name: amd-aims-google-gemma-4-26b
  namespace: redhat-ods-applications
  labels:
    opendatahub.io/dashboard: "true"
  annotations:
    openshift.io/display-name: "AMD AIM Google Gemma 4 26B A4B IT Runtime"
    # single = KServe single-model serving (RawDeployment / Standard mode), not ModelMesh:
    opendatahub.io/modelServingSupport: '["single"]'
    opendatahub.io/apiProtocol: "REST"
    # optional hint so the wizard suggests the AMD GPU:
    opendatahub.io/recommended-accelerators: '["amd.com/gpu"]'
objects:
  - apiVersion: serving.kserve.io/v1alpha1
    kind: ServingRuntime
    metadata:
      # NOTE: no namespace here — the template instantiates it into the
      # project you pick in the Deploy-model wizard (e.g. ai-workloads).
      name: amd-aims-google-gemma-4-26b-runtime
      labels:
        opendatahub.io/dashboard: "true"
      annotations:
        opendatahub.io/template-display-name: "AMD AIM Google Gemma 4 26B A4B IT Runtime"
        opendatahub.io/template-name: "amd-aims-google-gemma-4-26b"
        # Declares to the dashboard which accelerator this runtime supports, so
        # selecting the amd.com/gpu accelerator profile doesn't raise the
        # "runtime doesn't support the selected accelerator" warning. Must live
        # on the ServingRuntime (not the outer Template) — the wizard reads it here.
        opendatahub.io/recommended-accelerators: '["amd.com/gpu"]'
    spec:
      # NOTE on security: the container runs NON-ROOT under the default
      # restricted-v2 SCC with an arbitrary UID from the namespace range.
      # Caches on the ai-model-cache PVC are writable because restricted-v2
      # also assigns the namespace fsGroup, which the kubelet applies to the
      # volume. No anyuid SCC or dedicated ServiceAccount is needed.
      # For faster pod starts set, on the InferenceService:
      #   spec.predictor.securityContext.fsGroupChangePolicy: OnRootMismatch
      # (ServingRuntime has no pod securityContext field; the CLI manifests in
      # cli-model-deployments/ already set it.)
      protocolVersions:
        - v1
      supportedModelFormats:
        # OpenShift AI 3.4 Dashboard creates InferenceServices with modelFormat: vLLM
        # even when using AIM runtimes, so we must support both aim and vLLM
        - name: vLLM
          version: "1"
          autoSelect: true
        - name: aim
          version: "1"
          autoSelect: true
      volumes:
        # Writable PVC mount for cache (vLLM, HuggingFace)
        # Models are already downloaded to hub/ directory on this PVC
        - name: model-cache
          persistentVolumeClaim:
            claimName: ai-model-cache
        # Scratch space for compiler temp files (TMPDIR); not persisted
        - name: scratch
          emptyDir:
            sizeLimit: 10Gi
      containers:
        - name: kserve-container
          image: docker.io/amdenterpriseai/aim-google-gemma-4-26b-a4b-it:2026.22.1
          imagePullPolicy: IfNotPresent
          # Non-root: OpenShift assigns a UID from the namespace range (restricted-v2 SCC).
          # No anyuid SCC or dedicated ServiceAccount is needed.
          securityContext:
            runAsNonRoot: true
            allowPrivilegeEscalation: false
            capabilities:
              drop: ["ALL"]
            seccompProfile:
              type: RuntimeDefault
          env:
            - name: PYTORCH_ROCM_ARCH
              value: gfx950
            # Set HOME to PVC for persistent cache (aiter, pip, etc.)
            - name: HOME
              value: /workspace/model-cache/
            # HuggingFace cache on PVC (writable, persisted, models already in hub/)
            # Mounted by OpenShift AI at /mnt/models
            - name: AIM_ALLOW_UNOPTIMIZED
              value: "true"
            - name: HF_HOME
              value: /workspace/model-cache/
            - name: HF_DATASETS_CACHE
              value: /workspace/model-cache/
            # vLLM cache on PVC (writable, persisted across restarts)
            - name: AITER_JIT_DIR
              value: /workspace/model-cache/.aiter
            # Triton / XDG caches on the PVC too (persisted; the default
            # locations are not writable for a non-root user)
            - name: TRITON_CACHE_DIR
              value: /workspace/model-cache/.triton
            - name: XDG_CACHE_HOME
              value: /workspace/model-cache/.cache
            # Compiler temp files (hipcc/clang) on the scratch emptyDir
            - name: TMPDIR
              value: /scratch
            - name: VLLM_CACHE_ROOT
              value: /workspace/model-cache/vllm-cache
            - name: HF_TOKEN
              valueFrom:
                secretKeyRef:
                  name: hf-token
                  key: token
                  # Only gated models need a token; without the hf-token secret
                  # HF_TOKEN is left unset instead of blocking the pod from starting.
                  optional: true
          volumeMounts:
            # This overrides KServe's read-only mount with a writable one
            - name: model-cache
              mountPath: /workspace/model-cache
            - name: scratch
              mountPath: /scratch
          startupProbe:
            httpGet:
              path: /health
              port: 8000
            periodSeconds: 20
            failureThreshold: 180        # ~60 min first-boot compile budget (aiter JIT + vLLM)
          readinessProbe:
            httpGet:
              path: /health
              port: 8000
            periodSeconds: 10
            failureThreshold: 3
          livenessProbe:
            httpGet:
              path: /health
              port: 8000
            periodSeconds: 30
            failureThreshold: 3
          ports:
            - containerPort: 8000
              name: http
              protocol: TCP
          resources:
            requests:
              cpu: "8"
              # 26B model with BF16 precision
              memory: 48Gi
              amd.com/gpu: "1"
            limits:
              cpu: "32"
              memory: 64Gi
              amd.com/gpu: "1"
```

To add another model, copy a template file in `cluster-config/applications/ai-workloads/serving-templates/` (keep the `amd-aim-<model>-template.yaml` file name, which the playbook looks for) and change the template and runtime names, the display names, the image and the resources, then apply it.

Available AIM templates (in `cluster-config/applications/ai-workloads/serving-templates/`):

| Template | Model | Image (`docker.io/amdenterpriseai/...`) |
|----------|-------|-------|
| `amd-aims-google-gemma-4-26b` | Google Gemma 4 26B A4B IT | `aim-google-gemma-4-26b-a4b-it:2026.22.1` |
| `amd-aims-google-gemma-4-31b` | Google Gemma 4 31B IT | `aim-google-gemma-4-31b-it:0.13.0-preview` |

Template names (`metadata.name`) use the `amd-aims-` prefix; the file names in the directory use `amd-aim-...-template.yaml`.

> **Note (MI325X / MI300X):** All templates and example manifests set `PYTORCH_ROCM_ARCH=gfx950`, the GFX target of MI355X, MI350X and MI350P. On MI325X or MI300X, set it to `gfx942` (Section 2.1) in the template before applying it, or in the example manifest before deploying. Otherwise kernels compiled at startup target the wrong architecture. gfx942 has not been tested with this configuration.

### 6.5 Storage for Model Cache

AIM containers download model weights on first boot. Persistent storage is required to cache these models across pod restarts.

**Storage Options:**

The backend is selected with `model_storage_backend` in `vars/configuration.yml`:

| Option | `model_storage_backend` | Best For | Access Mode |
|--------|-------------------------|----------|-------------|
| **LVMS** (default) | `lvms` | SNO deployments, local NVMe/SSD | RWO |
| **NFS** | `nfs` (set `nfs_server`, `nfs_path`) | Multi-node or existing NFS infrastructure | RWX |
| **Existing StorageClass** | `storageclass` (set `model_cache_storage_class`) | Any CSI class | Per class (`model_cache_access_mode`) |
| **None** | `none` | Bring your own PVC named `ai-model-cache` | n/a |

#### Option 1: LVMS Storage (Recommended for SNO)

**Use this option for Single-Node OpenShift deployments.**

LVMS provides in-cluster storage using local disks with high performance and zero external dependencies.

**What this creates:**
- LVMS Operator in `openshift-storage` namespace
- LVMCluster using your available disk (e.g., `/dev/nvme1n1`)
- StorageClass (`lvms-vg1`)
- PersistentVolumeClaim (`ai-model-cache`) in `ai-workloads` namespace

**Prerequisites:**
- Available disk device on SNO node (unmounted, not in use)
- Disk must not be partitioned or in use

**Find available disks:**
```bash
oc debug node/<node-name> -- chroot /host lsblk
```

**Advantages:**
- 2-3x faster model loading (local NVMe vs network NFS)
- No external dependencies
- In-cluster management via operator
- RWO sufficient for SNO (all pods on same node)

**Limitations:**
- Storage is local to each node: a volume lives on one node's disk, so a model pod runs on the node that holds its PVC
- Cannot be shared across nodes (RWO only)

##### Method A: Ansible Playbook

Set in `vars/configuration.yml`: `model_storage_backend: "lvms"` (the default) and the free disk in `lvms_device_paths`:
```yaml
model_storage_backend: "lvms"
lvms_device_paths:
  - "/dev/nvme1n1"  # CHANGE: Your data disk
```

Optional: `lvms_device_class_name` (`vg1`), `lvms_thin_pool_size_percent` (90), `lvms_overprovision_ratio` (10), `model_cache_size` (`500Gi`), `ai_model_cache_pvc_name` (`ai-model-cache`). The operator channel is `lvms_operator_channel` in `vars/versions.yml`.

Run step 4:
```bash
./scripts/deploy.sh --tags step4     # or: ansible-playbook site.yml --tags step4
```

Step 4 (`04_setup_model_storage.yml`) runs `setup_lvms_storage.yml` when `model_storage_backend` is `lvms`. You can also run that playbook directly.

##### Method B: Manual CLI

```bash
# Step 1: Create openshift-storage namespace
cat <<EOF | oc apply -f -
apiVersion: v1
kind: Namespace
metadata:
  name: openshift-storage
  labels:
    openshift.io/cluster-monitoring: "true"
    pod-security.kubernetes.io/enforce: privileged
    pod-security.kubernetes.io/audit: privileged
    pod-security.kubernetes.io/warn: privileged
EOF

# Step 2: Create OperatorGroup for LVMS
cat <<EOF | oc apply -f -
apiVersion: operators.coreos.com/v1
kind: OperatorGroup
metadata:
  name: openshift-storage-operatorgroup
  namespace: openshift-storage
spec:
  targetNamespaces:
    - openshift-storage
EOF

# Step 3: Subscribe to LVMS Operator
cat <<EOF | oc apply -f -
apiVersion: operators.coreos.com/v1alpha1
kind: Subscription
metadata:
  name: lvms-operator
  namespace: openshift-storage
spec:
  channel: stable-4.22
  installPlanApproval: Automatic
  name: lvms-operator
  source: redhat-operators
  sourceNamespace: openshift-marketplace
EOF

# Step 4: Wait for LVMS Operator to be ready
# (OLM needs a few seconds to create the CSV; oc wait fails if it does not exist yet)
until oc get csv -n openshift-storage -l operators.coreos.com/lvms-operator.openshift-storage -o name | grep -q .; do sleep 5; done
oc wait csv -n openshift-storage \
  -l operators.coreos.com/lvms-operator.openshift-storage \
  --for=jsonpath='{.status.phase}'=Succeeded --timeout=600s

# Step 5: Create LVMCluster
# IMPORTANT: Update device paths to match your available disks
cat <<EOF | oc apply -f -
apiVersion: lvm.topolvm.io/v1alpha1
kind: LVMCluster
metadata:
  name: lvms-cluster
  namespace: openshift-storage
spec:
  storage:
    deviceClasses:
      - name: vg1
        default: true
        thinPoolConfig:
          name: thin-pool-1
          sizePercent: 90
          overprovisionRatio: 10
        deviceSelector:
          paths:
            - /dev/nvme1n1  # CHANGE: Your data disk path
EOF

# Step 6: Wait for LVMCluster to be ready
oc get lvmcluster lvms-cluster -n openshift-storage -w
# Wait until STATUS shows "Ready" (Ctrl+C to exit watch)

# Step 7: Verify StorageClass was created
oc get storageclass lvms-vg1

# Step 8: Create ai-workloads namespace (if not exists)
oc apply -f cluster-config/applications/ai-workloads/namespace.yaml

# Step 9: Create PersistentVolumeClaim for AI model cache
cat <<EOF | oc apply -f -
apiVersion: v1
kind: PersistentVolumeClaim
metadata:
  name: ai-model-cache
  namespace: ai-workloads
  labels:
    purpose: ai-models
spec:
  accessModes:
    - ReadWriteOnce
  storageClassName: lvms-vg1
  resources:
    requests:
      storage: 500Gi
EOF

# Step 10: Verify PVC (will be Pending until first pod uses it)
oc get pvc ai-model-cache -n ai-workloads
```

> **Note:** The PVC will remain in `Pending` state with LVMS's `WaitForFirstConsumer` binding mode. It will automatically bind when the first pod (model deployment) uses it.

---

#### Option 2: NFS Storage (Multi-node clusters)

**Use this option if you need multi-node support or prefer external storage.**

Set in `vars/configuration.yml`:

```yaml
model_storage_backend: "nfs"
nfs_server: "<nfs-host-ip>"
nfs_path: "/exports/ai-models"
```

Then run step 4:

```bash
./scripts/deploy.sh --tags step4     # or: ansible-playbook site.yml --tags step4
```

This creates:
- PersistentVolume `ai-model-cache-pv` (RWX, Retain, NFS 4.1, size `model_cache_size`)
- PersistentVolumeClaim `ai-model-cache` in the `ai-workloads` namespace (empty `storageClassName`, bound by the label `storage: nfs-ai-models`)

The NFS export must already exist and allow read-write access from the nodes. The playbook does not install an NFS server.

**Advantages:**
- Works for both SNO and multi-node clusters (RWX)
- Data persists independently of cluster

**Limitations:**
- External dependency on an NFS server
- Network overhead (slower than local storage)

---

#### Option 3: Existing StorageClass

**Use this option to cache models on a CSI StorageClass that already exists in the cluster.**

Set in `vars/configuration.yml`:

```yaml
model_storage_backend: "storageclass"
model_cache_storage_class: "<storage-class-name>"
model_cache_access_mode: "ReadWriteOnce"   # default
```

Then run step 4 (`./scripts/deploy.sh --tags step4`). The playbook creates the `ai-model-cache` PVC from `cluster-config/storage/storageclass-pvc.yaml` and waits for it to bind, unless the class uses `WaitForFirstConsumer`.

> **Note:** To bring your own PVC, set `model_storage_backend: "none"` and create a PVC named `ai-model-cache` in `ai-workloads` yourself.

> **Note:** With the `lvms` or `storageclass` backend, the playbook also creates a copy of the model cache StorageClass named by `extra_storage_class` (default `mlstorage`) for AMD Solution Blueprints. It is not created for `nfs` or `none`.

---

#### Verify Storage

```bash
# For LVMS
oc get storageclass lvms-vg1
oc get lvmcluster -n openshift-storage
oc get pvc -n ai-workloads

# For NFS
oc get pv ai-model-cache-pv
oc get pvc -n ai-workloads

# For an existing StorageClass (Pending is expected for WaitForFirstConsumer classes)
oc get pvc ai-model-cache -n ai-workloads

# PVC should show STATUS=Bound for NFS, and for LVMS after setup_lvms_storage.yml
# (its test pod binds the PVC). After LVMS Method B the PVC stays Pending
# (WaitForFirstConsumer) until the first model pod uses it.
```

---

### 6.6 Deploy Models via RHOAI Dashboard

#### Access the Dashboard

In RHOAI 3.x the dashboard is served through the `data-science-gateway` route:

```bash
# Get dashboard URL
oc get route data-science-gateway -n openshift-ingress \
  -o jsonpath='{.spec.host}'
# Open in browser:
# https://rh-ai.apps.sno.ocp.local
```

The legacy `rhods-dashboard-redhat-ods-applications.apps.sno.ocp.local` URL still works, but it only redirects to `rh-ai.apps.sno.ocp.local`, which in turn redirects to the OpenShift login page (`oauth-openshift.apps.sno.ocp.local`). **All of these hostnames must resolve from your client machine.**

> **Note:** If using `/etc/hosts` for DNS (see [Appendix C](#c-dns-configuration-for-routes)), add the following entries (replace `10.216.177.163` with your SNO node IP):
> ```
> 10.216.177.163  rh-ai.apps.sno.ocp.local
> 10.216.177.163  oauth-openshift.apps.sno.ocp.local
> 10.216.177.163  rhods-dashboard-redhat-ods-applications.apps.sno.ocp.local
> 10.216.177.163  console-openshift-console.apps.sno.ocp.local
> 10.216.177.163  downloads-openshift-console.apps.sno.ocp.local
> ```

#### Deploy a Model

Screenshots of each step are in [Appendix F](#f-model-deployment-via-rhoai-dashboard).

1. Navigate to **AI hub** -> **Models** -> **Deploy model**

2. **Step 1 - Model details:**
   - **Model location:** Select `URI`
   - **URI:** `pvc://ai-model-cache`
   - Check **Create a connection to this location**
   - **Name:** `gemma-4-26b`
   - **Model type:** `Generative AI model (Example, LLM)`
   - Click **Next**

   The wizard requires a model location. The AIM runtime does not read it: it downloads the weights itself and caches them on the `ai-model-cache` PVC.

3. **Step 2 - Model deployment:**
   - **Project:** Select `ai-workloads`
   - **Model deployment name:** `gemma-4-26b`
   - **Hardware profile:** Select `AMD Instinct GPU`. Its defaults (16 CPU cores, 128 GiB memory, 1 AMD GPU) fit the AIM templates; expand **Customize resource requests and limits** only to change them
   - **Deployment resource:** Select **Manual selection** and choose `amd-aims-google-gemma-4-26b-runtime` (shown as **Global-scoped**). **Automatic selection** picks Red Hat's *vLLM AMD GPU ServingRuntime for KServe* instead of the AIM runtime
   - **Number of replicas to deploy:** `1`
   - Click **Next**

4. **Step 3 - Advanced settings:**
   - Check **Make model deployment available through an external route**
   - Keep **Require token authentication** checked, with the service account name `default-token`. The token is created when the model is deployed; it is shown in the model's details in the RHOAI dashboard and stored in the secret `default-token-<name>-sa` (Section 6.9)
   - Click **Next**

   Send the token with each request:

   ```bash
   curl -sk https://<model-route>/v1/models -H "Authorization: Bearer <token>"
   ```

   > **Warning:** If you uncheck **Require token authentication**, the model is served on an external route with **no authentication**. Anyone who can resolve `*.apps.<cluster-domain>` can send requests to the model and consume GPU capacity. Do this only on an isolated lab network.

5. **Step 4 - Review:** Check the settings (hardware profile `amd-instinct-gpu`, deployment resource `amd-aims-google-gemma-4-26b-runtime`, external route and token authentication **Yes**) and click **Deploy model**

The deployment appears under **AI hub** -> **Models** -> **Deployments**; it is ready when its **Status** shows **Ready**.

### 6.7 Deploy Models via CLI

Pre-configured deployment files are in `examples/model-deployments/`. Each file is a single Kubernetes `List` that holds the ServingRuntime and the InferenceService.

> **Warning:** The example manifests set `networking.kserve.io/visibility: exposed`, which publishes each model on an external route with **no authentication**. Anyone who can resolve `*.apps.<cluster-domain>` can send requests to the model and consume GPU capacity. Use them as-is only on an isolated lab network. For shared or production environments, remove the `networking.kserve.io/visibility: exposed` label to keep the model cluster-internal, or deploy it from the RHOAI dashboard with **Token authentication** enabled (Section 6.6).

#### Available Models

| Model | File | Size | Precision |
|-------|------|------|-----------|
| Google Gemma 4 26B A4B IT | `google-gemma-4-26b.yaml` | 26B (A4B) | bf16 |
| Meta Muse Glimmer 30B (dense vision-language) | `meta-models-muse-glimmer-30b.yaml` | 30B | bf16 |

#### Method A: Deploy with the Helper Script

```bash
./scripts/deploy-models.sh              # interactive menu
./scripts/deploy-models.sh list         # available models
./scripts/deploy-models.sh deploy google-gemma-4-26b
./scripts/deploy-models.sh test google-gemma-4-26b
./scripts/deploy-models.sh delete google-gemma-4-26b
```

The script needs `oc`, `jq` and `curl`. `deploy` renders the manifest with `NAMESPACE` (default `ai-workloads`) and `PVC_NAME` (default `ai-model-cache`), checks the prerequisites and waits until the model is Ready (`TIMEOUT`, default 2700 seconds). `test` calls `/v1/models` and a chat completion.

#### Method B: Deploy from the Example File

```bash
oc apply -f examples/model-deployments/google-gemma-4-26b.yaml
```

The file is a single Kubernetes `List` that holds the ServingRuntime and the InferenceService. It uses the `ai-model-cache` PVC, the optional `hf-token` secret, and the same resource settings as the serving runtime template. To change the model, copy the file and edit the image, names and resources.

#### Delete a Deployment

```bash
# Delete by script
./scripts/deploy-models.sh delete google-gemma-4-26b

# Delete by file
oc delete -f examples/model-deployments/google-gemma-4-26b.yaml

# Or delete by resource name
oc delete inferenceservice google-gemma-4-26b -n ai-workloads
oc delete servingruntime amd-aims-google-gemma-4-26b-runtime -n ai-workloads
```

### 6.8 Monitor Deployment

```bash
# Watch InferenceService status
oc get isvc -n ai-workloads -w

# Check predictor pods
oc get pods -n ai-workloads

# View logs (the first start can take 15-45 minutes, depending on the model)
oc logs -n ai-workloads -l serving.kserve.io/inferenceservice=<inferenceservice-name> -f
```

#### First Boot Timeline

| Phase | Duration | Activity |
|-------|----------|----------|
| Pod Scheduling | 1-2 min | GPU resources allocated |
| Model Download | 10-20 min | Weights downloaded from HuggingFace |
| JIT Compilation | 5-10 min | AMD AITER/vLLM kernel compilation |
| Ready | - | Model serving requests |

**Subsequent restarts**: 3-5 minutes (cached weights and kernels)

### 6.9 Test Model Endpoint

The model's route hostname (`<name>-ai-workloads.apps.<cluster-domain>`) must resolve from your client; with `/etc/hosts`, add an entry for each model (Appendix C). Alternatively, add `--resolve <route-host>:443:<node-ip>` to each `curl` command.

#### Models Without Token Authentication (CLI Examples)

```bash
# Get the model URL (replace <name> with the InferenceService name, for example google-gemma-4-26b)
export MODEL_URL=$(oc get inferenceservice <name> -n ai-workloads -o jsonpath='{.status.url}')

# List available models and note the model id
curl -sk ${MODEL_URL}/v1/models

# Chat completion (use the id returned above as "model")
curl -sk ${MODEL_URL}/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{
    "model": "<model-id>",
    "messages": [{"role": "user", "content": "Hello, how are you?"}],
    "max_tokens": 100
  }'
```

Or let the script do it: `./scripts/deploy-models.sh test <name>` runs the `/v1/models` and chat requests.

#### Models With Token Authentication (Dashboard Deployments)

With **Require token authentication** checked (Section 6.6), the dashboard stores the token in the secret `<service-account-name>-<name>-sa`, which is `default-token-<name>-sa` with the default service account name. Send it with every request:

```bash
# Get the model URL and the token (replace <name> with the deployment name, for example gemma-4-26b)
export MODEL_URL=$(oc get inferenceservice <name> -n ai-workloads -o jsonpath='{.status.url}')
export TOKEN=$(oc get secret default-token-<name>-sa -n ai-workloads -o jsonpath='{.data.token}' | base64 -d)

# Without the token the endpoint returns HTTP 401
curl -sk -o /dev/null -w "%{http_code}\n" ${MODEL_URL}/v1/models

# List available models and note the model id (for example google/gemma-4-26B-A4B-it)
curl -sk ${MODEL_URL}/v1/models -H "Authorization: Bearer ${TOKEN}"

# Chat completion
curl -sk ${MODEL_URL}/v1/chat/completions \
  -H "Authorization: Bearer ${TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "<model-id>",
    "messages": [{"role": "user", "content": "Hello, how are you?"}],
    "max_tokens": 100
  }'
```

### 6.10 Validate AIM Deployments

```bash
ansible-playbook playbooks/validate_aim_deployment.yml
# or validate another project: -e aim_namespace=<project>
# or run all validations: ./scripts/validate-stack.sh
```

Reports generated in `reports/`:
- `aim-deployment-<timestamp>.html`
- `aim-deployment-<timestamp>.md`
- `aim-deployment.json` (latest run; read by `validate_stack.yml`, Section 6.11)

The deployment health is HEALTHY only when at least one InferenceService exists and all InferenceServices are Ready.

### 6.11 Generate Consolidated Report

Run all validations and generate a consolidated stack report:

```bash
ansible-playbook playbooks/validate_stack.yml
# or: ./scripts/validate-stack.sh
# or: ./scripts/deploy.sh --tags step5
```

This runs all three validation playbooks (cluster, AI components, AIM deployments) and generates:
- Individual reports in `reports/` (see Sections 4.1, 5.5 and 6.10)
- Consolidated HTML report: `reports/stack-validation-<timestamp>.html`
- Consolidated JSON report: `reports/stack-validation-<timestamp>.json`

The consolidated report includes:
- Overall stack health status: HEALTHY only when the cluster, the AI components **and** the AIM deployments are all HEALTHY
- Cluster validation results
- AI component versions
- AIM deployment status

#### Compare Multiple Runs

Each run writes a new timestamped `stack-validation-<timestamp>.json` in `reports/`. Keep and compare these files to see trends across runs.

---

## Appendix

### A. Troubleshooting

#### LVMS Storage Issues

##### LVMCluster stuck in "Progressing" state

**Symptom:**
```
Warning  ResourceReconciliationIncomplete  LVMClusterReconciler  csi node does not have driver topolvm.io
```

**Diagnose:**
```bash
# Check vg-manager pod status
oc get pods -n openshift-storage

# Check vg-manager logs for errors (no output means no errors found)
oc logs -n openshift-storage -l app.kubernetes.io/name=vg-manager --tail=200 | grep -iE 'error|fail'

# Check LVMCluster status
oc describe lvmcluster -n openshift-storage
```

##### "Cannot use /dev/nvme1n1: device is partitioned"

**Cause:** The disk has GPT partition table signatures even if no partitions exist.

**Diagnose:**
```bash
# Check for existing signatures
oc debug node/<node-name> -- chroot /host wipefs /dev/nvme1n1
```

**Fix:**
```bash
# Wipe all signatures from the disk (WARNING: destroys all data)
oc debug node/<node-name> -- chroot /host wipefs -a /dev/nvme1n1

# Delete and recreate LVMCluster
oc delete lvmcluster lvms-cluster -n openshift-storage
sleep 10
ansible-playbook playbooks/setup_lvms_storage.yml
```

##### LVMS PVC stuck in Pending

**Diagnose:**
```bash
# Check PVC status
oc describe pvc ai-model-cache -n ai-workloads

# Check StorageClass exists
oc get storageclass | grep lvms

# Check LVMCluster is Ready
oc get lvmcluster -n openshift-storage
```

**Common causes:**
- LVMCluster not Ready → wait or check vg-manager logs
- StorageClass not created → LVMCluster needs to be Ready first
- Disk not available → verify device path in `vars/configuration.yml`

##### Find available disks on SNO node

```bash
# List all block devices
oc debug node/<node-name> -- chroot /host lsblk -d -o NAME,SIZE,TYPE,FSTYPE,MOUNTPOINT

# Check for existing LVM
oc debug node/<node-name> -- chroot /host pvs
oc debug node/<node-name> -- chroot /host vgs
```

---

#### GPU Not Detected

```bash
# Check NFD detected the GPU (the node should be listed)
oc get nodes -l feature.node.kubernetes.io/amd-gpu=true

# Check the AMD labels set by the node labeller (printed once per node)
oc get nodes -o json | jq '.items[].metadata.labels | with_entries(select(.key | contains("amd.com")))'

# Check GPU operator logs
oc logs -n openshift-amd-gpu deployment/amd-gpu-operator-controller-manager

# Check GPU operator CSV status
oc get csv -n openshift-amd-gpu

# Check the DeviceConfig, the KMM Module and the driver build
# (a successful install shows no Build; a Failed Build means the driver did not build)
oc get deviceconfig,module -n openshift-amd-gpu
oc get builds -n openshift-amd-gpu

# Check the node advertises GPUs (should be greater than 0)
oc describe node | grep 'amd.com/gpu'

# Verify MachineConfig applied
oc get mc | grep amdgpu-module-blacklist
oc get mcp master      # use worker for GPU worker nodes
```

For driver build and module loading problems, see [Appendix E](#e-kernel-module-management-kmm-and-amd-gpu-driver). The internal image registry must be `Managed` and running for the driver build to succeed (`oc get configs.imageregistry.operator.openshift.io/cluster -o jsonpath='{.spec.managementState}'`).

#### Model Deployment Stuck

```bash
# Check InferenceService status
oc describe isvc <model-name> -n ai-workloads

# Check predictor pod events
oc describe pod -n ai-workloads -l serving.kserve.io/inferenceservice=<model-name>

# Check if a GPU is free: compare capacity and allocated GPUs
oc describe node | grep 'amd.com/gpu'

# Check PVC is bound (models need storage)
oc get pvc -n ai-workloads

# Check the secrets exist (hf-token is needed only for gated models; dockerhub-pull-secret is optional and only avoids
# Docker Hub rate limits. Each exists only if you set it in vars/secrets.yml)
oc get secret hf-token dockerhub-pull-secret -n ai-workloads
```

> **Note:** On first boot a model can take 15-45 minutes, depending on its size, to become Ready while it downloads weights and compiles kernels (see Section 6.8). Check the predictor logs before assuming the deployment is stuck.

### B. Teardown

`./scripts/destroy.sh` runs all four steps below in the right order and prompts once (`-y` or `--no-prompt` skips the prompt). Use `--tags models,setup,components,storage` to select parts; they always run in that order. Other arguments pass through to `ansible-playbook`, for example `-e delete_ai_namespace=true` or `-e model_all_namespaces=true`. After removing the components (which reboots the GPU nodes), it waits for the nodes to be Ready before removing the storage. The OpenShift cluster and the `ai-workloads` project are kept; to remove the project, run `oc delete project ai-workloads`.

To run the steps yourself, use the order below and stop at the step you need. Model deployments must always be removed first: running model pods hold the GPUs, keep the `amdgpu` kernel module loaded, and mount the `ai-model-cache` PVC. Removing any of those underneath them leaves pods that fail on their next restart. Storage goes last on purpose: OpenShift AI's model registry can use the same StorageClass.

| Step | Playbook | Removes |
|------|----------|---------|
| 1 | `uninstall_model_deployments.yml` | InferenceServices and ServingRuntimes in `ai_namespace` (default `ai-workloads`); waits until the GPUs are released |
| 2 | `uninstall_openshift_ai_setup.yml` | AMD AIM serving runtime templates, HardwareProfile `amd-instinct-gpu`, legacy anyuid SCC bindings and the `aim-runtime` ServiceAccount |
| 3 | `uninstall_ai_components.yml` | OpenShift AI, AMD GPU Operator, KMM, NFD, rendered manifests in `work_dir`, orphaned webhooks, amdgpu blacklist (ends with a node reboot) |
| 4 | `uninstall_model_storage.yml` | `ai-model-cache` PVC and the storage backend (LVMS: LVMCluster and operator; NFS: PV; StorageClass: PVC) |

#### Step 1: Remove Model Deployments

```bash
ansible-playbook playbooks/uninstall_model_deployments.yml
```

This deletes the InferenceServices (and LLMInferenceServices, if the CRD exists) and their ServingRuntimes in the blueprint namespace (`ai_namespace`, default `ai-workloads`), whether they were deployed from the CLI or the dashboard. Other projects are left alone. The playbook waits until the model pods have terminated, then shows the `amd.com/gpu` allocation per node, which should be 0. If any InferenceService or model pod is still present after 5 minutes, the playbook fails and shows the commands to investigate. Do not continue with the next steps until it succeeds.

Options:

```bash
# Another namespace (default: ai_namespace)
ansible-playbook playbooks/uninstall_model_deployments.yml -e ai_namespace=<project>

# All user namespaces (always pauses 30 seconds after listing)
ansible-playbook playbooks/uninstall_model_deployments.yml -e model_all_namespaces=true

# Keep the ServingRuntimes
ansible-playbook playbooks/uninstall_model_deployments.yml -e delete_serving_runtimes=false

# Skip the confirmation pause
ansible-playbook playbooks/uninstall_model_deployments.yml -e skip_confirm=true
```

To remove a single model while keeping the rest of the stack:

```bash
# Delete a specific model deployment
./scripts/deploy-models.sh delete google-gemma-4-26b
# or
oc delete -f examples/model-deployments/google-gemma-4-26b.yaml

# Or delete by name
oc delete inferenceservice google-gemma-4-26b -n ai-workloads
oc delete servingruntime amd-aims-google-gemma-4-26b-runtime -n ai-workloads
# (The route is owned by the InferenceService and is removed with it.)
```

#### Step 2: Remove OpenShift AI Workload Configuration

```bash
ansible-playbook playbooks/uninstall_openshift_ai_setup.yml
```

This removes:
- AMD Instinct Hardware Profile (`amd-instinct-gpu`)
- AMD AIM Serving Runtime Templates
- legacy anyuid SCC bindings and the `aim-runtime` service account in `ai-workloads`, if present from older installs (AIM now runs non-root)

This playbook does **not** delete model deployments; complete Step 1 first. The `ai-workloads` namespace, its secrets and the `ai-model-cache` PVC are kept; Step 4 removes the PVC and, with `-e delete_ai_namespace=true` on the LVMS backend, the namespace.

#### Step 3: Remove AI Components (GPU Operator, OpenShift AI, etc.)

```bash
ansible-playbook playbooks/uninstall_ai_components.yml
```

This removes, in this order:
- InferenceServices in `ai_namespace` (safety net; Step 1 should already have removed them). The playbook stops first if InferenceServices exist in other projects, or if any pod still requests `amd.com/gpu`; use `-e model_all_namespaces=true` to include other projects' InferenceServices
- OpenShift AI (DataScienceCluster, DSCInitialization, operator, `redhat-ods-*` namespaces)
- AMD GPU Operator (DeviceConfig, subscription, CSV, OperatorGroup, `openshift-amd-gpu` namespace)
- Kernel Module Management (`openshift-kmm`, KMM CRDs)
- Node Feature Discovery (`openshift-nfd`, NFD labels on nodes)
- Rendered manifests in `work_dir` (full run only)
- Orphaned admission webhook configurations left behind by removed operators (runs on every invocation, whatever the tags; it only deletes configurations whose services are in namespaces that no longer exist)
- amdgpu kernel module blacklist (last, because it triggers a node reboot)

OpenShift Serverless and Service Mesh 3.x (legacy clusters only) are not touched unless you run with `--tags serverless` or `--tags servicemesh`.

The internal image registry is **not** removed: other workloads may need it, and the playbook leaves it running. To disable it yourself:

```bash
oc patch configs.imageregistry.operator.openshift.io/cluster --type merge --patch '{"spec":{"managementState":"Removed"}}'
```

To remove only some components, use tags:

```bash
ansible-playbook playbooks/uninstall_ai_components.yml --tags openshift-ai   # InferenceServices and OpenShift AI
ansible-playbook playbooks/uninstall_ai_components.yml --tags gpu            # InferenceServices, GPU Operator, KMM, NFD, amdgpu blacklist
ansible-playbook playbooks/uninstall_ai_components.yml --tags gpu-operator   # InferenceServices and GPU Operator
ansible-playbook playbooks/uninstall_ai_components.yml --tags kmm            # KMM only
ansible-playbook playbooks/uninstall_ai_components.yml --tags nfd            # NFD only
```

> **Note:** Model deployments must be gone before OpenShift AI and the AMD GPU Operator are removed:
> - The AMD GPU kernel module (`amdgpu`) cannot be unloaded while model pods are using the GPU, which would leave the DeviceConfig finalizer hanging with `modprobe: FATAL: Module amdgpu is in use`. The playbook stops before deleting the DeviceConfig if any pod still requests an AMD GPU.
> - InferenceService finalizers can only be cleared by the KServe controller. If OpenShift AI is removed first, the InferenceService stays stuck in deletion. As a fallback, this playbook clears those finalizers automatically.

#### Step 4: Remove Model Cache Storage

The playbook reads `model_storage_backend` from `vars/configuration.yml` (Section 6.5) and removes what that backend created:

- `lvms`: the `ai-model-cache` PVC, the LVMCluster, the LVMS operator and the `lvms-<device class>` StorageClass
- `nfs`: the PVC and the PV `ai-model-cache-pv`. The data on the NFS export is kept
- `storageclass`: the PVC and the extra StorageClass labelled `app.kubernetes.io/managed-by=redhat-openshiftai-blueprint`
- `none`: nothing

Step 3 ends with a node reboot. Its wait for the MachineConfigPool does not fail the playbook if the update is still in progress, so confirm the node has settled before continuing (`destroy.sh` does this wait for you). For LVMS this matters most: deleting the LVMCluster needs the LVMS `vg-manager` pod running to clean up the volume group.

```bash
oc get mcp master                    # UPDATED=True, UPDATING=False (use worker for GPU worker nodes)
oc get nodes                         # STATUS=Ready
oc get pods -n openshift-storage     # lvms-operator and vg-manager Running (LVMS only)
```

```bash
ansible-playbook playbooks/uninstall_model_storage.yml

# LVMS backend only: also delete the ai-workloads namespace
ansible-playbook playbooks/uninstall_model_storage.yml -e delete_ai_namespace=true
```

The LVMS teardown pauses for 10 seconds before deleting anything (press Ctrl+C to abort; `-e skip_confirm=true` skips the pause). It stops if PVCs of other workloads still use the LVMS StorageClasses; override with `-e force_lvms_removal=true`. If the playbook times out waiting for the PVC or LVMCluster to be deleted, the LVMS pods are usually still starting after the reboot; run it again.

To delete the namespace manually on any backend:

```bash
oc delete namespace ai-workloads
```

### C. DNS Configuration for Routes

OpenShift routes require DNS resolution to access services like the OpenShift console, RHOAI dashboard, and model endpoints. There are two methods to configure DNS:

#### Method 1: /etc/hosts (Recommended for Testing)

The simplest approach is to add entries to your local `/etc/hosts` file. This is ideal for development and testing environments.

Add the following entries to `/etc/hosts` on your client machine (replace IP with your SNO node IP):

```
# OpenShift AI dashboard (RHOAI 3.x gateway) and OpenShift login
10.216.177.163  rh-ai.apps.sno.ocp.local
10.216.177.163  oauth-openshift.apps.sno.ocp.local
10.216.177.163  rhods-dashboard-redhat-ods-applications.apps.sno.ocp.local

# OpenShift web console
10.216.177.163  console-openshift-console.apps.sno.ocp.local
10.216.177.163  downloads-openshift-console.apps.sno.ocp.local

# Model Endpoints (add as you deploy models)
10.216.177.163  <model-name>-ai-workloads.apps.sno.ocp.local
```

Why each entry is needed:

| Hostname | Purpose |
|---|---|
| `rh-ai.apps.sno.ocp.local` | RHOAI 3.x dashboard (served by the `data-science-gateway`) |
| `oauth-openshift.apps.sno.ocp.local` | OpenShift login; both the dashboard and the console redirect here |
| `rhods-dashboard-redhat-ods-applications.apps.sno.ocp.local` | Legacy dashboard URL; redirects to `rh-ai.apps.sno.ocp.local` |
| `console-openshift-console.apps.sno.ocp.local` | OpenShift web console |
| `downloads-openshift-console.apps.sno.ocp.local` | CLI downloads linked from the console |

> **Note (Windows/WSL):** If your browser runs on Windows, add the entries to `C:\Windows\System32\drivers\etc\hosts` (edit as Administrator). The WSL `/etc/hosts` file does not affect Windows browsers.

To find routes that need DNS entries:

```bash
oc get routes -A -o jsonpath='{range .items[*]}{.spec.host}{"\n"}{end}'
```

The list also includes routes the console links to, such as the monitoring pages (`prometheus-k8s-openshift-monitoring`, `thanos-querier-openshift-monitoring`, `alertmanager-main-openshift-monitoring`) and `model-catalog`. Add them if you open those pages.

**Pros:** Simple, no additional setup required
**Cons:** Must manually add each new route

#### Method 2: DNS Server with Wildcard (Production)

For production environments or frequent model deployments, set up a DNS server with wildcard support. This eliminates the need to manually add entries for each route.

This blueprint does not provision DNS. Create these records in your corporate DNS (or any DNS server that your clients use):

- `api.<cluster-domain>` → the cluster API address
- `*.apps.<cluster-domain>` → the cluster ingress address (wildcard: all routes, including new model endpoints, work automatically)

Find the apps domain with `oc get ingresses.config.openshift.io cluster -o jsonpath='{.spec.domain}'`.

**Pros:** All routes work automatically, no manual updates
**Cons:** Requires DNS server setup

### D. AMD GPU Metrics

The AMD GPU Operator includes a Device Metrics Exporter that exports GPU telemetry to Prometheus. These metrics are available in the OpenShift monitoring stack.

#### Enable Metrics Exporter

Metrics are enabled in the DeviceConfig CR, rendered from `templates/deviceconfig.yaml.j2` (driver version from `amd_kmm_driver_version` in `vars/versions.yml`):

```yaml
spec:
  metricsExporter:
    enable: true
    prometheus:
      serviceMonitor:
        enable: true
        interval: "60s"
        attachMetadata:
          node: true
```

Verify the namespace is labeled for cluster monitoring:

```bash
oc get namespace openshift-amd-gpu -o jsonpath='{.metadata.labels.openshift\.io/cluster-monitoring}'
# Should output: true
```

> **Note:** The namespace was created with this label in Section 5.3, Step 5 (Install AMD GPU Operator via OLM). If the output is empty, add the label manually:
> ```bash
> oc label namespace openshift-amd-gpu openshift.io/cluster-monitoring=true
> ```

#### View Metrics in OpenShift Console

1. Navigate to **Observe** → **Metrics**
2. Enter a PromQL query (e.g., `gpu_used_vram`)
3. Metrics appear once the ServiceMonitor target is healthy

#### Key GPU Metrics

| Metric | Description |
|--------|-------------|
| **Power & Temperature** | |
| `gpu_package_power` | Current GPU package power (W) |
| `gpu_average_package_power` | Average GPU package power (W) (not exported on every GPU or exporter version) |
| `gpu_edge_temperature` | GPU edge temperature (°C) (not exported on every GPU or exporter version) |
| `gpu_junction_temperature` | GPU junction/hotspot temperature (°C) |
| `gpu_memory_temperature` | GPU memory temperature (°C) |
| `gpu_hbm_temperature` | HBM memory temperature (°C) (not exported on every GPU or exporter version) |
| **Utilization** | |
| `gpu_gfx_activity` | Graphics engine utilization (%) |
| `gpu_umc_activity` | Unified Memory Controller activity (%) |
| `gpu_mma_activity` | Matrix Math Accelerator activity (%) (not exported on every GPU or exporter version) |
| **Memory** | |
| `gpu_total_vram` | Total VRAM capacity (MB) |
| `gpu_used_vram` | Used VRAM (MB) |
| `gpu_free_vram` | Free VRAM (MB) |
| `gpu_vram_max_bandwidth` | Maximum VRAM bandwidth (GB/s) (not exported on every GPU or exporter version) |
| **Clock & Voltage** | |
| `gpu_clock` | Current GPU clock frequency (MHz) |
| `gpu_min_clock` | Minimum GPU clock frequency (MHz) |
| `gpu_max_clock` | Maximum GPU clock frequency (MHz) |
| `gpu_voltage` | Current GPU voltage (mV) (not exported on every GPU or exporter version) |
| **PCIe** | |
| `pcie_bandwidth` | Current PCIe bandwidth (Mb/s) |
| `pcie_speed` | Current PCIe link speed |
| **ECC Errors** | |
| `gpu_ecc_correct_*` | Correctable ECC errors by component |
| `gpu_ecc_uncorrect_*` | Uncorrectable ECC errors by component |
| **Health** | |
| `gpu_health` | Overall GPU health status |
| `gpu_energy_consumed` | Total energy consumed (µJ) |

#### Example PromQL Queries

```promql
# GPU memory utilization percentage
(gpu_used_vram / gpu_total_vram) * 100

# Average GPU temperature across all GPUs
avg(gpu_junction_temperature)

# Total power consumption
sum(gpu_package_power)

# GPUs with high temperature (>80°C)
gpu_junction_temperature > 80
```

The metrics available depend on the GPU model and the exporter version. A metric marked above may be absent from Prometheus on your cluster. List the ones your exporter exposes with `gpu_` or `pcie_` in **Observe** → **Metrics**, or see the [AMD Device Metrics Exporter documentation](https://github.com/ROCm/device-metrics-exporter).

#### Optional: GPU Alerts

`cluster-config/operators/amd-gpu-operator/prometheusrule-gpu.yaml` defines alerts based on the exporter metrics above. The playbooks do not apply it. To enable the alerts:

```bash
oc apply -f cluster-config/operators/amd-gpu-operator/prometheusrule-gpu.yaml
```

| Alert | Condition |
|-------|-----------|
| `AMDGPUHighTemperature` | `gpu_junction_temperature` > 85 °C for 5 minutes |
| `AMDGPUCriticalTemperature` | `gpu_junction_temperature` > 95 °C for 2 minutes |
| `AMDGPUVRAMNearlyExhausted` | VRAM usage > 99% for 10 minutes |
| `AMDGPUMetricsMissing` | No GPU metrics for 10 minutes (exporter or driver problem) |

> **Note:** vLLM pre-allocates about 95% of GPU memory (`--gpu-memory-utilization 0.95`), so VRAM usage of 95-97% is normal on a GPU that is serving a model.

### E. Kernel Module Management (KMM) and AMD GPU Driver

The AMD GPU Operator uses Kernel Module Management (KMM) to build, sign, and load the `amdgpu` kernel module on OpenShift nodes. This section explains how the driver is loaded and where it comes from.

#### How KMM Works

KMM is an OpenShift operator that manages out-of-tree kernel modules. For AMD GPUs, it:

1. **Builds the driver** from a source container image matching the CoreOS kernel version
2. **Stores the built image** in OpenShift's internal registry
3. **Loads the module** on nodes that match the selector criteria
4. **Manages lifecycle** including upgrades and node reboots

#### Driver Source and Build Process

The AMD GPU Operator configures KMM via the DeviceConfig CR, rendered from `templates/deviceconfig.yaml.j2`:

```yaml
spec:
  driver:
    enable: true
    useSourceImage: true
    image: image-registry.openshift-image-registry.svc:5000/openshift-amd-gpu/amdgpu_kmod
    version: "31.30"
```

| Field | Description |
|-------|-------------|
| `useSourceImage: true` | Build driver from AMD's source container rather than using pre-built binaries |
| `image` | Destination in OpenShift's internal registry where the built driver is stored |
| `version` | AMD GPU driver version (31.30 corresponds to ROCm 7.1+). Configured in `vars/versions.yml` |

#### Driver Source Container

The AMD GPU Operator **automatically detects** the CoreOS version on the node and constructs the source image URL:

```
docker.io/rocm/amdgpu-driver:coreos-<os-version>-<driver-version>
```

For example, on RHCOS 9.8 with driver version 31.30:
- **Image**: `docker.io/rocm/amdgpu-driver:coreos-9.8-31.30`
- **Contents**: Kernel module source code and build scripts for the `amdgpu` driver

The operator queries the node's OS version label and uses the `version` field from DeviceConfig to determine which source image to pull. This ensures compatibility without manual configuration.

#### Build Workflow

```
┌─────────────────────────────────────────────────────────────────────────┐
│                        KMM Driver Build Workflow                        │
├─────────────────────────────────────────────────────────────────────────┤
│                                                                         │
│  1. AMD GPU Operator detects CoreOS version from node labels            │
│                     │                                                   │
│                     ▼                                                   │
│  2. Operator creates Module CR for KMM with source image:               │
│     rocm/amdgpu-driver:coreos-<os-ver>-<driver-ver>                     │
│                     │                                                   │
│                     ▼                                                   │
│  3. KMM pulls source image from docker.io/rocm/                         │
│                     │                                                   │
│                     ▼                                                   │
│  4. KMM spawns build pod that compiles amdgpu.ko for RHCOS kernel       │
│                     │                                                   │
│                     ▼                                                   │
│  5. Built image pushed to internal registry:                            │
│     image-registry.openshift-image-registry.svc:5000/                   │
│     openshift-amd-gpu/amdgpu_kmod:coreos-<os>-<kernel>-<driver-ver>     │
│                     │                                                   │
│                     ▼                                                   │
│  6. KMM runs a worker pod on matching nodes to load the module          │
│                     │                                                   │
│                     ▼                                                   │
│  7. Module loaded: modprobe amdgpu                                      │
│                                                                         │
└─────────────────────────────────────────────────────────────────────────┘
```

#### Verify Driver Loading

```bash
# Check KMM Module status
oc get module -n openshift-amd-gpu

# Check if driver build completed (Build STATUS should be "Complete";
# KMM deletes the Build once the image is pushed, so "No resources found"
# after a successful install is expected)
oc get builds -n openshift-amd-gpu

# Check if driver is loaded on node
oc debug node/<node-name> -- chroot /host lsmod | grep amdgpu

# View KMM logs
oc get pods -n openshift-kmm
oc logs -n openshift-kmm <kmm-controller-pod>

# Check built driver image in internal registry
oc get imagestream -n openshift-amd-gpu
```

#### Troubleshooting KMM

| Issue | Diagnosis | Solution |
|-------|-----------|----------|
| Build pod fails | `oc logs -n openshift-amd-gpu <build-pod>` | Check kernel version compatibility |
| Module not loading | `oc describe module -n openshift-amd-gpu` | Verify node selector matches |
| Image pull error | Check `oc get events -n openshift-amd-gpu` | Verify registry access and pull secrets |
| Driver source image not found | `oc get events -n openshift-amd-gpu`; check the Module build args with `oc get module -n openshift-amd-gpu -o yaml` | The operator builds the source image tag from the node's CoreOS version and the DeviceConfig `version`. Set `version` to a driver version that has a matching `docker.io/rocm/amdgpu-driver:coreos-<os-version>-<version>` tag |
| Build `Failed (PushImageToRegistryFailed)`, build log ends with `authentication required` | `oc get build -n openshift-amd-gpu <build> -o jsonpath='{.spec.output.pushSecret}'` is empty | The Build was created before the `builder` ServiceAccount had its registry credentials (new namespace, often right after the blacklist reboot). Re-run `ansible-playbook playbooks/02_install_ai_components.yml --tags gpu-operator`: it waits for the credentials and, when a Build has failed and no node exposes `amd.com/gpu`, deletes the failed builds and recreates the DeviceConfig so KMM rebuilds |

#### Image Registry Requirements

KMM requires the OpenShift internal image registry to store built driver images. The registry must be enabled **before** installing the AMD GPU Operator.

**Registry URL:**
```
image-registry.openshift-image-registry.svc:5000
```

**Storage Considerations:**

| Environment | Storage Type | Behavior |
|-------------|--------------|----------|
| Single-Node OpenShift (SNO) | `emptyDir` | Driver images are ephemeral and rebuilt after node reboots. Acceptable for dev/test. |
| Production Multi-Node | PVC (ReadWriteMany) | Driver images persist across pod restarts. Required for production. |

For production storage configuration, see [Red Hat's image registry documentation](https://docs.redhat.com/en/documentation/openshift_container_platform/4.22/html/registry/index).

**Verify Registry Status:**

```bash
# Check registry management state
oc get configs.imageregistry.operator.openshift.io/cluster -o jsonpath='{.spec.managementState}'

# Check registry pods
oc get pods -n openshift-image-registry

# View built driver images (after GPU operator is installed)
oc get imagestream -n openshift-amd-gpu
```

Expected output after GPU driver is built:

```
NAME          IMAGE REPOSITORY                                                                  TAGS
amdgpu_kmod   image-registry.openshift-image-registry.svc:5000/openshift-amd-gpu/amdgpu_kmod   coreos-9.8-5.14.0-687.11.1.el9_8.x86_64-31.30
```

#### Why Source Build vs Pre-built?

The `useSourceImage: true` approach is preferred because:

1. **Kernel compatibility**: Driver is compiled against the exact kernel running on your nodes
2. **Security**: No need for unsigned pre-built modules
3. **Flexibility**: Works across different RHCOS versions
4. **Supportability**: Red Hat-supported workflow for out-of-tree drivers

### F. Model Deployment via RHOAI Dashboard

Screenshots of the dashboard steps in Section 6.6, deploying Google Gemma 4 26B as `gemma-4-26b`.

#### Step 1: Model Details

Navigate to **AI hub** → **Models** → **Deploy model**, then set:
- **Model location:** `URI`
- **URI:** `pvc://ai-model-cache`
- Check **Create a connection to this location**
- **Name:** `gemma-4-26b`
- **Model type:** `Generative AI model (Example, LLM)`

![Model Deploy Step 1: Model details](model_deploy_2.png)

#### Step 2: Model Deployment

- **Project:** `ai-workloads`
- **Model deployment name:** `gemma-4-26b`
- **Hardware profile:** `AMD Instinct GPU` (defaults: 16 CPU cores, 128 GiB memory, 1 AMD GPU)
- **Number of replicas to deploy:** `1`

![Model Deploy Step 2: Model deployment](model_deploy_3.png)

Under **Deployment resource**, select **Manual selection** and choose `amd-aims-google-gemma-4-26b-runtime` (**Global-scoped**). **Automatic selection** would pick Red Hat's *vLLM AMD GPU ServingRuntime for KServe* instead of the AIM runtime.

![Model Deploy Step 2: Select the AIM serving runtime](model_deploy_4.png)

#### Step 3: Advanced Settings

- Check **Make model deployment available through an external route**
- Keep **Require token authentication** checked, with the service account name `default-token`. The token is created when the model is deployed

![Model Deploy Step 3: Advanced settings](model_deploy_5.png)

#### Step 4: Review and Deploy

Check the settings and click **Deploy model**:

![Model Deploy Step 4: Review](model_deploy_6.png)

The deployment appears under **AI hub** → **Models** → **Deployments**. It is ready when its **Status** shows **Ready**:

![Model deployment Ready](model_deploy_7.png)

### G. References

- [Red Hat OpenShift Documentation](https://docs.redhat.com/en/documentation/openshift_container_platform/)
- [Red Hat OpenShift AI Documentation](https://docs.redhat.com/en/documentation/red_hat_openshift_ai_self-managed/)
- [AMD ROCm Documentation](https://rocm.docs.amd.com/)
- [AMD GPU Operator Documentation](https://instinct.docs.amd.com/projects/gpu-operator/)
- [KServe Documentation](https://kserve.github.io/website/)

---

**Document Version:** 1.6

**Last Updated:** Dec 2026

### Disclaimer

This document has been produced by Advanced Micro Devices, Inc. (AMD) and reflects AMD's independent analysis, testing, and documentation. The information contained herein has been developed without input, review, or endorsement from Red Hat, Inc., The Linux Foundation, Docker, Inc., Hugging Face, Inc., or any other third-party vendors, partners, or organizations mentioned in this document. Any references to third-party products, services, or trademarks are provided solely for technical guidance and integration purposes and do not imply endorsement, sponsorship, or affiliation.

The information presented in this document is for informational purposes only and may contain technical inaccuracies, omissions, and typographical errors. The information contained herein is subject to change and may be rendered inaccurate for many reasons, including but not limited to product and roadmap changes, component and motherboard version changes, new model and/or product releases, product differences between differing manufacturers, software changes, BIOS flashes, firmware upgrades, or the like. Any computer system has risks of security vulnerabilities that cannot be completely prevented or mitigated. AMD assumes no obligation to update or otherwise correct or revise this information. However, AMD reserves the right to revise this information and to make changes from time to time to the content hereof without obligation of AMD to notify any person of such revisions or changes.

---

### Trademarks and Product Names

Red Hat, Red Hat Enterprise Linux, Red Hat OpenShift, and Red Hat Ansible
are trademarks of Red Hat, LLC, registered in the United States and other
countries. Red Hat OpenShift AI, Red Hat OpenShift Container Platform, Red Hat
OpenShift Service Mesh, Red Hat OpenShift Serverless, and Red Hat Enterprise
Linux CoreOS are trademarks of Red Hat, LLC or its subsidiaries.

All other product names, trademarks, registered trademarks, and service marks mentioned herein are the property of their respective owners.

---

© 2026 Advanced Micro Devices, Inc. All rights reserved.
