<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# K3s / MicroK8s Deployment Guide

This Infra Blueprint is a reference deployment that turns an AMD Instinct GPU node running Ubuntu into a Kubernetes cluster ready for Solution Blueprints. Run it with `./scripts/deploy.sh` from `infra-blueprints/k3s-microk8s`. Every step is idempotent, so you can re-run the deployment or run single steps with tags.

For prerequisites and all settings, see the [overview](./README.md). For manual installation, troubleshooting and teardown, see the [integration and validation guide](./K3S_MICROK8S_INTEGRATION_AND_VALIDATION_GUIDE.md).

## Default Deployment

From `infra-blueprints/k3s-microk8s`:

```bash
# 1. Install the Ansible collections
ansible-galaxy install -r requirements.yml

# 2. Describe your GPU node
cp inventory.ini.example inventory.ini        # add the node's IP and SSH user

# 3. Configure: set rocm_gfx_arch for your GPU, point nfs_storage_path at a data disk
vi vars/configuration.yml

# 4. Optional secrets: Hugging Face token for gated models, Docker Hub credentials
cp vars/secrets.yml.example vars/secrets.yml
vi vars/secrets.yml

# 5. Preview, then deploy
./scripts/deploy-dry-run.sh
./scripts/deploy.sh
```

**MI300X/MI325X users:** set `rocm_gfx_arch: gfx942`. The default, `gfx950`, is for MI350P/MI350X/MI355X.

The full installation takes about 20-30 minutes. It takes longer if the driver build (5-15 minutes) or a reboot is needed. Add `-y` (or `--no-prompt`) to skip the confirmation prompt. The wrapper passes every other argument to `ansible-playbook`.

## Choosing Options

Set these in `vars/configuration.yml`, or pass them on the command line with `-e name=value`. All settings are listed in the [configuration reference](#configuration-reference).

### Kubernetes distribution

`kubernetes_distribution` is `k3s` (default) or `microk8s`. Keep it consistent with the node in `inventory.ini`: the deployment uses it to find the kubeconfig and to decide which cluster to install. Use one node per run when you manage several clusters.

### Driver mode

`rocm_install_method` controls who installs the AMD GPU driver:

- `gpu-operator` (default): the GPU Operator builds and loads the driver through KMM, using a local registry for the driver images. The build takes 5-15 minutes.
- `direct`: the driver is installed on the host with DKMS, which requires a reboot. The deployment handles the reboot.

### Existing cluster

To install only the GPU, storage and AIM layers on a cluster that already exists:

- **K3s or MicroK8s:** set `install_kubernetes: false`. The cluster install, firewall, addon and network changes are then skipped. Fetching the kubeconfig to your machine and the Helm install still run.
- **Any other cluster:** set `install_kubernetes: false` as above, then:
  1. Set `kubernetes_distribution: "external"` in `vars/configuration.yml`.
  2. Point `kubeconfig_paths.external` in `vars/configuration.yml` at the cluster's kubeconfig on the node.
  3. Make sure the cluster's own `kubectl` is on the node's PATH; the deployment uses it as-is.
  4. Skip the cluster step: `ansible-playbook site.yml --skip-tags k3s,microk8s --ask-become-pass`.

### Storage

By default an in-cluster NFS provisioner backs the `mlstorage` StorageClass, which Solution Blueprints expect.

- Put the NFS data on a larger disk: `nfs_storage_path: "/mnt/disk0/nfs"` (a local filesystem, not an NFS mount).
- Use an existing NFS server: `install_nfs_storage: false`, then set `external_nfs_server` and `external_nfs_path`.

### Local node

To run the deployment on the GPU node itself, use this inventory:

```ini
[gpu_nodes]
localhost ansible_connection=local ansible_user=amd
```

### Multi-NIC MicroK8s nodes

Set `calico_ip_autodetection` (for example `cidr=192.168.100.0/24` or `interface=eth0`) to select the right network. `microk8s_cluster_route_rules` (default `auto`) adds the routing rules that hosts with per-NIC policy routing need.

### Running single steps

The reference deployment installs the cluster and everything above it, step by step. Each step has a step tag and a component tag:

| Step | Tag | Component tag | Installs |
| --- | --- | --- | --- |
| 1 | `step1` | `preflight` | Pre-flight checks (OS, GPU, resources) |
| 2 | `step2` | `driver` | AMD GPU driver on the host (skipped when the GPU Operator manages the driver) |
| 3 | `step3` | `k3s` or `microk8s` | K3s or MicroK8s cluster |
| 4 | `step4` | `platform` | cert-manager, Gateway API |
| 5 | `step5` | `storage` | NFS provisioner backing the `mlstorage` StorageClass, local registry for driver images |
| 6 | `step6` | `gpu-operator` | AMD GPU Operator (device plugin, node labeller, metrics exporter) |
| 7 | `step7` | `kserve` | KServe |
| 8 | `step8` | `aim` | AIM Engine, namespaces and secrets for Solution Blueprints |
| 9 | `step9` | `validate` | Validation reports (HTML, Markdown, JSON) |

```bash
ansible-playbook site.yml --tags step4 --ask-become-pass     # steps are step1 ... step9
./scripts/deploy.sh --tags "kserve"                          # or a component tag
ansible-playbook site.yml --skip-tags driver --ask-become-pass
```

## Connecting to the Cluster

The deployment fetches the cluster's kubeconfig to the machine where you ran it: `~/.kube/k3s-aim-config` for K3s or `~/.kube/microk8s-aim-config` for MicroK8s. The server address is set to the inventory host. If `~/.kube/config` does not exist, it is created from this file; an existing one is never overwritten. Each run rewrites the `*-aim-config` file, and with several nodes in `inventory.ini` the last node wins.

```bash
export KUBECONFIG=~/.kube/k3s-aim-config      # microk8s: ~/.kube/microk8s-aim-config
kubectl get nodes
kubectl get storageclass mlstorage
kubectl get pods -n aim-system
```

Wait until the node is `Ready` and all pods are `Running`.

## Deploying Models

The `blueprints` namespace is prepared with the `hf-token` secret (if you set a token). To deploy one of the example models:

```bash
./scripts/deploy-models.sh                                   # interactive menu
# or apply a manifest directly:
kubectl apply -f examples/aim-engine-model-deployments/google-gemma-3-27b.yaml
kubectl apply -f examples/kserve-model-deployments/model-cache-pvc.yaml   # KServe direct only
kubectl apply -f examples/kserve-model-deployments/mistral-small-3-2-24b.yaml
```

AIM Engine is the recommended method: it picks the GPU profile and manages the model cache. KServe direct gives full control over the serving spec. The first start downloads the model weights, which takes 15-30 minutes. Later restarts use the cache.

Test a deployed model (waits until it is ready, then sends `/v1/models` and a chat request):

```bash
./examples/test-inference.sh google-gemma-3-27b              # name from the example manifest
```

### Reaching a model

KServe creates a Traefik Ingress for every model, with a stable hostname:

| Deployment | Hostname |
|------------|----------|
| AIM Engine | `<aimservice-name>.<namespace>.local`, for example `google-gemma-3-27b.blueprints.local` |
| KServe direct | `<isvc-name>-<namespace>.local`, for example `mistral-small-3-2-24b-blueprints.local` |

The suffix `.local` is `kserve_ingress_domain`. Add the hostname to `/etc/hosts` or pass it as a header:

```bash
echo "<node-ip> google-gemma-3-27b.blueprints.local" | sudo tee -a /etc/hosts
curl http://google-gemma-3-27b.blueprints.local/v1/models

curl -H 'Host: google-gemma-3-27b.blueprints.local' http://<node-ip>/v1/models     # without /etc/hosts
```

To avoid the ingress, port-forward the model's service: `kubectl port-forward -n blueprints svc/<model>-predictor 8080:80`. For AIM Engine models the service name has a hash suffix, so list it with `kubectl get svc -n blueprints | grep predictor`.

## Deploying a Solution Blueprint

Deploy into the prepared namespace. The default `mlstorage` StorageClass, the AIM Engine and the GPU resource are already in place, so the blueprints work with their default values:

```bash
name="my-deployment"
namespace="blueprints"
helm template $name oci://registry-1.docker.io/amdenterpriseai/<chart> \
  | kubectl apply -f - -n $namespace
```

See [Deploying Solution Blueprints with Helm](https://enterprise-ai.docs.amd.com/en/latest/solution-blueprints/deployment.html) for the available options.

## Configuration Reference

### configuration.yml

All settings in `vars/configuration.yml`. Component versions are not set here; they are pinned in `vars/versions.yml`, including the MicroK8s snap channel (`microk8s_channel`).

| Variable | Description | Default | Typical / supported values |
|--|--|--|--|
| `kubernetes_distribution` | Kubernetes distribution to install | `k3s` | `k3s`, `microk8s` |
| `install_kubernetes` | Install a cluster. Set `false` to use an existing one | `true` | `true`, `false` |
| `install_nfs_storage` | Deploy the in-cluster NFS provisioner. Set `false` to use an existing StorageClass or external NFS | `true` | `true`, `false` |
| `blueprint_namespaces` | Namespaces that get the `hf-token` and registry secrets | `[blueprints]` | List of namespace names |
| `rocm_gfx_arch` | GPU architecture of your nodes. **Set this to match your hardware** | `gfx950` | `gfx942` (MI300X, MI300A, MI325X), `gfx950` (MI350P, MI350X, MI355X) |
| `rocm_install_method` | Who installs the AMD GPU driver | `gpu-operator` | `gpu-operator` (operator builds and loads the driver, build takes 5-15 min), `direct` (driver installed on the host with DKMS, reboot required) |
| `rocm_reboot_required` | Reboot after a host driver install | `true` | `true`, `false` |
| `reboot_timeout` | Seconds to wait for the node to come back after reboot | `600` | Integer |
| `storage_class_name` | StorageClass name that Solution Blueprints expect | `mlstorage` | Keep the default unless you also override `storageClassName` in every blueprint |
| `nfs_storage_size` | Size of the in-cluster NFS volume | `500Gi` | Kubernetes quantity, such as `500Gi`, `1Ti` |
| `nfs_storage_path` | Host path for NFS data. **Point this at a large data disk**; the shipped value is the reference lab's disk and is created on the root filesystem if it does not exist | `/scratch/` | Absolute path such as `/mnt/disk0/nfs`, or `""` for the distribution's default provisioner (`local-path` on K3s, `microk8s-hostpath` on MicroK8s) |
| `external_nfs_server` | External NFS server. Used when `install_nfs_storage: false` | unset | IP or hostname |
| `external_nfs_path` | Export path on the external NFS server | unset | Path such as `/exports/k3s` |
| `k3s_install_options` | Extra flags for the K3s installer | `""` | For example `--disable traefik --disable servicelb` |
| `k3s_cluster_cidr` | K3s pod network | `10.42.0.0/16` | Any CIDR that does not overlap your network |
| `k3s_service_cidr` | K3s service network | `10.43.0.0/16` | Any CIDR that does not overlap your network |
| `microk8s_addons` | MicroK8s addons to enable | `dns`, `hostpath-storage`, `ingress` | List of MicroK8s addon names |
| `microk8s_cluster_cidr` | MicroK8s pod network | `10.1.0.0/16` | Any CIDR that does not overlap your network |
| `microk8s_service_cidr` | MicroK8s service network | `10.152.183.0/24` | Any CIDR that does not overlap your network |
| `calico_ip_autodetection` | Calico interface selection, for multi-NIC nodes | `first-found` | `first-found`, `interface=eth0` (regex allowed), `cidr=192.168.100.0/24`, `can-reach=192.168.100.1`, `skip-interface=backend.*` |
| `microk8s_cluster_route_rules` | Add `to <pod/service CIDR> lookup main` ip rules on hosts with per-NIC policy routing, so the API server can reach admission webhooks | `"auto"` (apply only if source-based ip rules are detected) | `"auto"`, `true`, `false` |
| `microk8s_cluster_route_rule_priority` | Priority of those ip rules (the service rule uses this value + 1) | `50` | Any value lower than the host's per-NIC rule priorities |
| `microk8s_metallb_range` | MetalLB address pool for external access | `""` (MetalLB skipped) | `192.168.1.200-192.168.1.210`, or a single IP as `192.168.1.200-192.168.1.200` |
| `kserve_ingress_domain` | Hostname suffix for model Ingresses. AIM Engine models get `<aimservice-name>.<namespace>.<domain>`, KServe direct models `<isvc-name>-<namespace>.<domain>` | `local` | DNS suffix such as `local` or `models.example.org` |
| `setup_local_kubectl` | On the machine running Ansible: install kubectl and fetch the cluster's kubeconfig to `~/.kube/<distribution>-aim-config` (server address set to the inventory host). `~/.kube/config` is created from it only if it does not exist | `true` | `true`, `false` |
| `kubeconfig_path` | Kubeconfig on the node | Set from `kubernetes_distribution` | Override only for a custom path |
| `driver_image` | Driver image repository, without tag (`gpu-operator` mode) | Local in-cluster registry | For example `docker.io/username/amdgpu-driver` |
| `driver_registry_secret` | Pull secret for a private driver image | unset | Secret name in `kube-amd-gpu` |
| `metrics_exporter_service_type` | Expose GPU metrics outside the cluster | `ClusterIP` | `ClusterIP`, `NodePort` |
| `metrics_exporter_node_port` | Port when the exporter is a `NodePort` | unset | `30000`-`32767`, for example `32500` |
| `registry_storage_size` | Size of the local driver-image registry | `50Gi` | Kubernetes quantity |
| `registry_service_type` | Local registry service type | `ClusterIP` | `ClusterIP`, `NodePort` |
| `registry_node_port` | Port when the registry is a `NodePort` | unset | `30000`-`32767`, for example `30500` |

Variables marked "unset" are commented out in the file. Uncomment them to use them. The `k3s_*` settings apply only when `kubernetes_distribution: k3s`, and the `microk8s_*` and `calico_*` settings only when it is `microk8s`.

### secrets.yml

Tokens and credentials in `vars/secrets.yml`, created from `vars/secrets.yml.example`. All values are optional for a first deployment with public images.

| Variable | Description | Typical / supported values |
|--|--|--|
| `huggingface_token` | Hugging Face token. Stored as secret `hf-token` in each blueprint namespace. Required for gated models such as Llama and Gemma | A read-access token starting with `hf_`, created at [huggingface.co/settings/tokens](https://huggingface.co/settings/tokens). Accept each gated model's license first |
| `dockerhub_username` | Docker Hub user for pulling private AIM images | Your Docker Hub username |
| `dockerhub_token` | Docker Hub access token. Used to create the `silogenai-registry` pull secret | A token starting with `dckr_pat_`, created at [hub.docker.com/settings/security](https://hub.docker.com/settings/security) |
| `aim_image_registry` | Registry that AIM images are pulled from | `amdenterpriseai` (public, no credentials), `silogenai` (private, needs the Docker Hub credentials above) |
| `http_proxy`, `https_proxy`, `no_proxy` | Proxy settings for environments without direct internet access | `http://proxy.example.com:8080`; `no_proxy` is a comma-separated list such as `localhost,127.0.0.1,.local,10.0.0.0/8` |

The proxy settings are commented out in the example file. Uncomment them to use them.
