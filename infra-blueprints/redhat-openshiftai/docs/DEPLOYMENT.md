<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# Red Hat OpenShift AI Deployment Guide

This deployment is built with [Ansible](https://docs.ansible.com/). It installs onto an **existing** Red Hat OpenShift cluster: the deployment runs on your machine and applies everything through `oc`, so no SSH access to the nodes is needed. The recommended way to run it is the `./scripts/deploy.sh` wrapper from `infra-blueprints/redhat-openshiftai`. Every step is idempotent, so you can re-run it safely or run single steps with tags.

For prerequisites and the required settings, see the [overview and quick start](./README.md).

## Default Deployment

From `infra-blueprints/redhat-openshiftai`:

```bash
# 1. Log in as kubeadmin (password from the installer), or export KUBECONFIG=<install dir>/auth/kubeconfig
oc login https://api.<cluster-domain>:6443 -u kubeadmin -p "$(cat <install dir>/auth/kubeadmin-password)"

# 2. Configure: model_storage_backend and its settings (LVMS disk, NFS export, or StorageClass)
vi vars/configuration.yml

# 3. Secrets: Hugging Face token (optional Docker Hub credentials against pull rate limits)
cp vars/secrets.yml.example vars/secrets.yml
vi vars/secrets.yml

# 4. Deploy
./scripts/deploy.sh
```

The full run takes about 20-45 minutes. Most of that is the node reboot after the amdgpu blacklist (the API is unreachable for 5-10 minutes on Single-Node OpenShift) and the first driver build (up to 15 minutes). Add `-y` (or `--no-prompt`) to skip the confirmation prompt; every other argument is passed to `ansible-playbook`.

`deploy.sh` runs `site.yml`, which you can also run directly: `ansible-playbook site.yml`.

The deployment runs in five steps, each with a tag (`step1` ... `step5`): pre-flight checks, components, setup, storage, and validation. See [Running single steps](#running-single-steps) for what each installs and removes.

## Deployed Stack

The blueprint builds the stack bottom-up:

| Layer | Component | Namespace | Role |
|-------|-----------|-----------|------|
| Node | amdgpu blacklist (MachineConfig) | cluster-scoped | Disables the in-kernel amdgpu driver so the operator can load its own. Reboots the GPU nodes |
| GPU discovery | Node Feature Discovery (Red Hat) | `openshift-nfd` | Labels nodes that have AMD Instinct GPUs (`feature.node.kubernetes.io/amd-gpu=true`) |
| Driver | Kernel Module Management (Red Hat) + internal image registry | `openshift-kmm`, `openshift-image-registry` | Builds the amdgpu driver for the node's CoreOS kernel, stores the image, and loads the module |
| GPU | AMD GPU Operator (certified) | `openshift-amd-gpu` | DeviceConfig: driver, device plugin (`amd.com/gpu`), node labeller, metrics exporter and ServiceMonitor |
| AI platform | Red Hat OpenShift AI | `redhat-ods-operator`, `redhat-ods-applications` | Dashboard, model registry, and KServe in RawDeployment mode; the dashboard gateway uses OpenShift's built-in Gateway API |
| Model serving | KServe InferenceServices with AMD AIM runtimes | `ai-workloads` | vLLM-based AIM containers on the GPUs, exposed through OpenShift Routes |
| Storage | Model cache PVC `ai-model-cache` | `ai-workloads` | Shared cache for model weights and compiled kernels (LVMS, NFS, or a StorageClass) |

## Choosing Options

Set these in `vars/configuration.yml`, or pass them on the command line with `-e name=value`.

### Model cache storage

Every model mounts the PVC `ai-model-cache` in `ai-workloads` for its weights, Hugging Face cache, and compiled kernels. Choose the backend with `model_storage_backend`:

| Backend | What step 4 creates | Use for |
|---------|---------------------|---------|
| `lvms` (default) | LVMS Operator, an LVMCluster on `lvms_device_paths`, and the PVC from its StorageClass `lvms-vg1` | Single-Node OpenShift with a free local disk (ReadWriteOnce, node-local) |
| `nfs` | PersistentVolume for `nfs_server:nfs_path` and the PVC bound to it | Multi-node clusters or shared caches (ReadWriteMany) |
| `storageclass` | PVC from `model_cache_storage_class` | Clusters with OpenShift Data Foundation or another CSI driver |
| `none` | Nothing | You create the `ai-model-cache` PVC yourself |

The LVMS disk must exist on the node and be unused; list the disks with `oc debug node/<node> -- chroot /host lsblk`. Model caches take 30-150 GB per model.

### StorageClass for AMD Solution Blueprints

The AMD Solution Blueprints request a StorageClass named `mlstorage` by default. With the `lvms` and `storageclass` backends, step 4 creates `mlstorage` as a copy of the model cache's StorageClass (`lvms-vg1`, or `model_cache_storage_class`). It reads the provisioner, parameters, reclaim policy, binding mode, volume expansion, mount options, and topology restrictions from the cluster, so its volumes come from the same storage. Re-running step 4 updates the copy when the source changes; existing volumes are not affected.

Change the name with `extra_storage_class`, or set it to `""` to skip. A `mlstorage` class that this blueprint did not create is left untouched. The class is labelled `app.kubernetes.io/managed-by: redhat-openshiftai-blueprint` and removed by `destroy.sh --tags storage`. With LVMS, the removal stops while solution blueprint PVCs still use it.

### GPU nodes and the node reboot

The amdgpu blacklist MachineConfig is applied to the MachineConfigPool in `gpu_machineconfig_pool`. With `auto` (default) that is `master` on a single-node cluster and `worker` otherwise. Every node in that pool reboots once. On a cluster where the GPUs are on only some workers, create a custom MachineConfigPool for them first and set `gpu_machineconfig_pool` to its name.

### OpenShift AI only

Set `gpu_enabled: false` to install only Node Feature Discovery and OpenShift AI, for example on a cluster that already runs the AMD GPU Operator.

### GPU architecture

The AIM serving runtimes set `PYTORCH_ROCM_ARCH=gfx950` (MI350P, MI350X, MI355X). On MI300X or MI325X, change it to `gfx942` in the files under `examples/model-deployments/` and `cluster-config/applications/ai-workloads/serving-templates/` before deploying models.

### Running single steps

```bash
ansible-playbook site.yml --tags step2      # a step: step1 ... step5
./scripts/deploy.sh --tags components       # a part, with the same tag as destroy.sh
./scripts/deploy.sh --tags setup,storage    # several in one run; they always run in step order
```

Each step has a step tag (`step1` ... `step5`) and a component tag. Where `destroy.sh` has a tag of the same name, the component can be deployed and removed by name.

| Step | Tag | Component Tag | `deploy.sh` installs | `destroy.sh` removes |
| --- | --- | --- | --- | --- |
| 1 | `step1` | `preflight` | Pre-flight checks: cluster-admin access, nodes Ready, operator catalogs, AMD GPUs on the nodes | Not a `destroy.sh` tag: it only checks, so there is nothing to remove |
| 2 | `step2` | `components` | Node Feature Discovery, KMM, internal image registry, amdgpu blacklist (node reboot), AMD GPU Operator, OpenShift AI with KServe | OpenShift AI, the AMD GPU Operator, KMM, NFD, and the amdgpu blacklist (the GPU nodes reboot) |
| 3 | `step3` | `setup` | `ai-workloads` project, `hf-token` (if a token is set) and image pull secrets, AMD Instinct GPU hardware profile, AIM serving runtime templates | AIM serving runtime templates and the AMD Instinct GPU hardware profile |
| 4 | `step4` | `storage` | Model cache PVC `ai-model-cache` on LVMS, NFS, or an existing StorageClass, and the `mlstorage` StorageClass for Solution Blueprints (`lvms` and `storageclass` backends) | The model cache PVC and the `mlstorage` StorageClass; with LVMS also the LVMCluster and operator |
| 5 | `step5` | `validate` | Validation reports (HTML, Markdown, JSON) | Not a `destroy.sh` tag: it only reports, so there is nothing to remove (old files in `reports/` stay) |
| none | none | `models` | Not a deploy tag: deploy models with `scripts/deploy-models.sh` or the dashboard (see [Deploying Models](#deploying-models)) | InferenceServices and ServingRuntimes in the blueprint project |

```bash
./scripts/deploy.sh --tags setup      # deploy one part ...
./scripts/destroy.sh --tags setup     # ... and remove it again
```

## Advanced Configuration

Only `lvms_device_paths` and `model_cache_size` usually need changing (see [Configuration](./README.md#configuration)). Any variable can also be passed on the command line with `-e name=value`.

### `vars/configuration.yml`

The main settings:

| Variable | Description | Default | Typical / supported values |
|--|--|--|--|
| `kubeconfig_path` | Kubeconfig of a cluster-admin user | `$KUBECONFIG`, then `~/.kube/config` | Path |
| `gpu_enabled` | Install KMM, the image registry, the amdgpu blacklist, and the AMD GPU Operator | `true` | `true`, `false` (OpenShift AI only) |
| `gpu_machineconfig_pool` | MachineConfigPool of the GPU nodes; the amdgpu blacklist reboots its nodes | `auto` | `auto` (`master` on Single-Node OpenShift, else `worker`), `master`, `worker` |
| `ai_namespace` | Project for the models, secrets, and the cache PVC | `ai-workloads` | Project name |
| `gateway_domain` | Domain of the OpenShift AI dashboard gateway | `""` (the cluster's apps domain) | DNS domain |
| `model_storage_backend` | Storage for the model cache PVC | `lvms` | `lvms`, `nfs`, `storageclass`, `none` |
| `model_cache_size` | Size of the model cache PVC | `500Gi` | Kubernetes quantity |
| `extra_storage_class` | StorageClass for AMD Solution Blueprints, created as a copy of the model cache's class (`lvms`, `storageclass`) | `mlstorage` | StorageClass name, `""` to skip |
| `lvms_device_paths` | Free disks for LVMS (`lvms`) | `[/dev/nvme1n1]` | Device paths on the node |
| `nfs_server`, `nfs_path` | NFS export for the model cache (`nfs`) | unset | IP or hostname, export path |
| `model_cache_storage_class` | StorageClass for the PVC (`storageclass`) | unset | StorageClass name |
| `model_cache_access_mode` | Access mode for the StorageClass PVC | `ReadWriteOnce` | `ReadWriteOnce`, `ReadWriteMany` |

### `vars/secrets.yml`

Copy it from `vars/secrets.yml.example`. It is listed in `.gitignore`; never commit it.

| Variable | Description | Default |
|--|--|--|
| `huggingface_token` | Stored as secret `hf-token` (key `token`) in `ai_namespace` (default `ai-workloads`). Needed only for gated models | `""` (secret not created) |
| `dockerhub_username`, `dockerhub_token` | Optional. The AIM images (`docker.io/amdenterpriseai/*`) are public; credentials only avoid Docker Hub's anonymous pull rate limit. Stored as pull secret `dockerhub-pull-secret` in `ai-workloads` | `""` |

## Connecting to OpenShift AI

```bash
# Dashboard URL (log in with your OpenShift user)
echo "https://$(oc get route -n openshift-ingress data-science-gateway -o jsonpath='{.spec.host}')"

# GPUs available for scheduling
oc get nodes -o custom-columns=NAME:.metadata.name,GPUS:.status.allocatable.amd\\.com/gpu
```

The dashboard is served at `https://rh-ai.apps.<cluster-domain>`, and logging in redirects to the OpenShift OAuth server at `oauth-openshift.apps.<cluster-domain>`. Without a wildcard DNS record for `*.apps.<cluster-domain>`, add both names to `/etc/hosts` on the machine that runs the browser.

1. Get the host names and the ingress IP. On Single-Node OpenShift the ingress IP is the node IP; on a multi-node cluster use the ingress VIP or load balancer address instead.

   ```bash
   DASHBOARD=$(oc get route -n openshift-ingress data-science-gateway -o jsonpath='{.spec.host}')
   OAUTH=$(oc get route -n openshift-authentication oauth-openshift -o jsonpath='{.spec.host}')
   INGRESS_IP=$(oc get nodes -o jsonpath='{.items[0].status.addresses[?(@.type=="InternalIP")].address}')
   echo "$INGRESS_IP $DASHBOARD $OAUTH"
   ```

2. Add the printed line to `/etc/hosts` (on Windows: `C:\Windows\System32\drivers\etc\hosts`, edited as Administrator):

   ```bash
   echo "$INGRESS_IP $DASHBOARD $OAUTH" | sudo tee -a /etc/hosts
   # for example: 10.216.177.163 rh-ai.apps.sno.ocp.local oauth-openshift.apps.sno.ocp.local
   ```

3. Open `https://<DASHBOARD>` and log in with your OpenShift user. The cluster uses a self-signed certificate by default, so accept the browser warning for both host names.

Each model Route (`<model>-ai-workloads.apps.<cluster-domain>`) and the OpenShift console (`console-openshift-console.apps.<cluster-domain>`) need the same kind of entry if you call them from that machine.

## Deploying Models

The `ai-workloads` project is prepared with the `ai-model-cache` PVC and, from `vars/secrets.yml`, the optional `hf-token` secret (created only when `huggingface_token` is set; needed only for gated models) and the optional `dockerhub-pull-secret`. The AIM images are public (`docker.io/amdenterpriseai/*`), so no registry credentials are required.

### Command line

```bash
./scripts/deploy-models.sh                            # interactive menu: deploy, list, test, delete
./scripts/deploy-models.sh deploy google-gemma-4-26b  # deploy and wait until Ready
./scripts/deploy-models.sh test google-gemma-4-26b    # /v1/models and a chat completion

# or apply a manifest directly
oc apply -f examples/model-deployments/google-gemma-4-26b.yaml
oc get inferenceservice -n ai-workloads -w
```

`test` (and the `curl` calls in [Calling a model](#calling-a-model)) reach the model through its Route, so the Route host, `<model>-ai-workloads.apps.<cluster-domain>`, must resolve on the machine where you run them. Without a wildcard DNS record for `*.apps.<cluster-domain>`, add it to the hosts file as described in [Connecting to OpenShift AI](#connecting-to-openshift-ai) (the ingress IP is the node IP on Single-Node OpenShift):

```bash
MODEL_HOST=$(oc get inferenceservice google-gemma-4-26b -n ai-workloads -o jsonpath='{.status.url}' | sed 's|https://||')
INGRESS_IP=$(oc get nodes -o jsonpath='{.items[0].status.addresses[?(@.type=="InternalIP")].address}')
echo "$INGRESS_IP $MODEL_HOST" | sudo tee -a /etc/hosts
# for example: 10.216.177.163 google-gemma-4-26b-ai-workloads.apps.sno.ocp.local
```

The example models are Google Gemma 4 26B A4B (`google-gemma-4-26b`) and Meta Muse Glimmer 30B (`meta-models-muse-glimmer-30b`). The dashboard has serving runtime templates for Gemma 4 26B and 31B. Each manifest in `examples/model-deployments/` holds a ServingRuntime and an InferenceService. The first start downloads the model weights, which takes 15-45 minutes depending on the model; later restarts use the cache.

### OpenShift AI dashboard

Open the dashboard and log in with your OpenShift user. [Connecting to OpenShift AI](#connecting-to-openshift-ai) has the URL and the hosts-file entries you may need. Then:

1. Go to **AI hub > Models > Deploy model**.
2. Model location: URI `pvc://ai-model-cache`.
3. Project `ai-workloads`, hardware profile **AMD Instinct GPU**, and one of the **AMD AIM** serving runtimes.
4. Review and deploy.

### Calling a model

The InferenceServices are labelled `networking.kserve.io/visibility: exposed`, so OpenShift creates a Route for each model:

```bash
URL=$(oc get inferenceservice google-gemma-4-26b -n ai-workloads -o jsonpath='{.status.url}')
curl -sk "$URL/v1/models"
MODEL=$(curl -sk "$URL/v1/models" | jq -r '.data[0].id')     # the model name the server expects
curl -sk "$URL/v1/chat/completions" -H 'Content-Type: application/json' \
  -d "{\"model\": \"$MODEL\", \"messages\": [{\"role\": \"user\", \"content\": \"Hello\"}], \"max_tokens\": 600}"
```

Reasoning models such as Muse Glimmer spend tokens on thinking first. With a small `max_tokens` the answer comes back with `content: null`, so use 600 or more.

## Deploying Solution Blueprints

The cluster can run [AMD Solution Blueprints](https://github.com/amd-enterprise-ai/solution-blueprints), which are Helm charts. This example installs the LLM Chat blueprint (Open WebUI). It needs [Helm](https://helm.sh/docs/intro/install/) 3 (tested with v3.22.1) and `kubectl` next to `oc`.

Two settings are specific to OpenShift. Open WebUI runs as a random non-root user, so it cannot write its secret key file or data to the image's default directory: `WEBUI_SECRET_KEY` and `DATA_DIR=/workload` (the chart's writable volume) avoid that. The chart's volumes use the StorageClass `mlstorage`, which the model storage setup creates.

```bash
name="my-deployment"
namespace="my-namespace"
kubectl create namespace $namespace
KEY=$(openssl rand -hex 32)       # signs Open WebUI sessions; keep it to reuse on later runs
```

**Use a model that is already deployed.** Point the chart at the Service of an AIM from [Deploying Models](#deploying-models); only Open WebUI is deployed and no extra GPU is used. The Muse Glimmer Service is headless, so use the container port `8000`, not `80`:

```bash
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-llm-chat \
  --set llm.existingService=meta-models-muse-glimmer-30b-predictor.ai-workloads.svc.cluster.local:8000 \
  --set env_vars.WEBUI_SECRET_KEY=$KEY \
  --set env_vars.DATA_DIR=/workload \
  | kubectl apply -f - -n $namespace
```

**Let the chart deploy the model.** Set the AIM image with `llm.image`. The chart's default image has no profile for the MI350P, so use an image that supports your GPU, here Gemma 4 26B. The pod takes 1 GPU and downloads about 52 GB of weights on first start (up to an hour), so the scratch volume is enlarged. The `llm.env_vars` settings move the caches and the model download to the writable volume:

```bash
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-llm-chat \
  --set llm.image=docker.io/amdenterpriseai/aim-google-gemma-4-26b-a4b-it:2026.22.1 \
  --set llm.storage.ephemeral.quantity=100Gi \
  --set llm.env_vars.HOME=/workload \
  --set llm.env_vars.HF_HOME=/workload/hf \
  --set llm.env_vars.AITER_JIT_DIR=/workload/.aiter \
  --set llm.env_vars.TRITON_CACHE_DIR=/workload/.triton \
  --set llm.env_vars.XDG_CACHE_HOME=/workload/.cache \
  --set llm.env_vars.VLLM_CACHE_ROOT=/workload/vllm-cache \
  --set llm.env_vars.PYTORCH_ROCM_ARCH=gfx950 \
  --set env_vars.WEBUI_SECRET_KEY=$KEY \
  --set env_vars.DATA_DIR=/workload \
  | kubectl apply -f - -n $namespace
```

`PYTORCH_ROCM_ARCH=gfx950` is for MI350P, MI350X and MI355X; use `gfx942` on MI300X or MI325X.

Use the same `name` to switch between the two; `kubectl apply` does not delete resources that are no longer rendered, so delete the old model with `kubectl delete deployment,service llm-$name -n $namespace`.

Open the UI with a port-forward and go to http://localhost:8080:

```bash
kubectl get pods -n $namespace
kubectl port-forward -n $namespace svc/aimsb-llm-chat-$name 8080:80
```

To remove the blueprint, render the chart with the same `name` and delete what it renders. This also frees the GPU if the chart deployed the model. `destroy.sh` does not remove it:

```bash
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-llm-chat \
  | kubectl delete -f - -n $namespace
```

The `--set` options are not needed, since resource names depend only on `$name`. Delete the namespace as well with `kubectl delete namespace $namespace` if nothing else uses it.

## Clean Up

To remove everything in one run, the parts always run in dependency order:

```bash
./scripts/destroy.sh -y
```

To remove the parts one at a time, run them in this order:

```bash
./scripts/destroy.sh --tags models -y        # 1. models
./scripts/destroy.sh --tags setup -y         # 2. serving runtimes and hardware profile
./scripts/destroy.sh --tags components -y    # 3. operators (the GPU nodes reboot)
./scripts/destroy.sh --tags storage -y       # 4. model cache storage
```

Several tags can go in one run, for example `--tags models,setup`. They always run in the order above, whatever order you list them in.

What each tag removes is listed in the `destroy.sh` column of the table in [Running single steps](#running-single-steps).

`storage` goes last because OpenShift AI can use the same StorageClass. `components` waits until the GPU nodes have rebooted before it finishes, so you can run `storage` right after it.

Before you run it:

- **Models:** `models` removes the model deployments only in the `ai_namespace` project. Models in other projects are kept unless you pass `-e model_all_namespaces=true`. `components` stops if other projects still have InferenceServices, or if any pod still requests AMD GPUs; remove those first.
- **Model registry:** `components` also deletes the `rhoai-model-registries` namespace with the OpenShift AI model registry and its database.
- **Storage:** with LVMS the model cache data is deleted, and removal stops if other PVCs use its StorageClass (override with `-e force_lvms_removal=true`). With NFS the data on the export is kept.

What is kept: the cluster, the `openshift-storage` namespace, the internal image registry, and the `ai-workloads` project with its secrets. To remove the project, run `oc delete project ai-workloads`. With the `lvms` backend you can instead run the storage part with `-e delete_ai_namespace=true`.

To reinstall, run `./scripts/deploy.sh` again. After removing `storage` on LVMS the model cache is gone, so the models download their weights again. With NFS the data stays on the export, and with the `storageclass` backend it depends on the StorageClass reclaim policy.
