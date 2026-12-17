<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# vLLM Semantic Router Blueprint Deployment Guide

This Solution Blueprint is a **demo** deployment of the vLLM Semantic Router. For
customization options, router documentation, and guidance on productionizing a
deployment, see the [vLLM Semantic Router product page](https://vllm-sr.ai/),
[GitHub repository](https://github.com/vllm-project/semantic-router) or for another deployment method, the [AMD Enterprise AI documentation](https://enterprise-ai.docs.amd.com/en/latest/platform-infrastructure/advanced-topics/semantic-router.html#semantic-routing-with-vllm-semantic-router).

Solution Blueprints are provided as Helm Charts. The recommended approach to deploy them is
to pipe the output of `helm template` to `kubectl apply -f -`.

## Contents

- [Deployment Mode](#deployment-mode)
- [General Prerequisites](#general-prerequisites)
- [Deployment](#deployment)
- [Advanced Deployment](#advanced-deployment)
- [Opening the Dashboard](#opening-the-dashboard)
- [Appendix: Configuration](#appendix-configuration)
- [Troubleshooting](#troubleshooting)

## Deployment Mode

This blueprint deploys the router in **standalone** mode: the router serves the
OpenAI-compatible API itself and forwards each request to the selected model tier. The
router's **extproc** mode, where it runs as an external processor behind Envoy AI Gateway, is
not part of this blueprint. It is available in the official
[vLLM Semantic Router](https://github.com/vllm-project/semantic-router).

## General Prerequisites

- `kubectl` and Helm 3.16 – 4.2.0 installed on your workstation, with access to the cluster.
- A release name (`name`) and a namespace (`namespace`). The release name must start with a
  letter and stay at 25 characters or fewer: the chart builds resource names and HTTPRoute
  hostnames from `aimsb-vllm-semantic-router-<name>` and truncates them to 52 characters. The
  commands in this guide also assume the release name does not contain `semantic-router`; if it
  does, the router Service is named after the release alone.
- For the default model tiers, a cluster with 3 GPUs and the resources listed in the
  [system requirements](./README.md#system-requirements). Tiers that use
  [existing services](#using-external-existing-aim-services) do not need them.
- A dashboard admin Secret. The dashboard requires an email address and a password of at least
  9 characters. Without it nobody can sign in to the dashboard.
- Optionally, a dashboard JWT signing Secret. Without it the dashboard generates a random
  signing key on every start, and users must sign in again after each restart.
- A dashboard management Secret. The dashboard authenticates to the router's management API with
  this token. Without a Secret of your own, every `helm template` generates a new token, and
  after a deploy the router and the dashboard can hold different tokens: the router then rejects
  the dashboard and users are sent back to the sign-in page.

The commands for creating the namespace and the secrets can be seen below:

```bash
name="my-deployment"
namespace="my-namespace"

# Create the namespace (if it doesn't exist).
kubectl create namespace $namespace --dry-run=client -o yaml | kubectl apply -f -

# Dashboard admin account.
kubectl create secret generic $name-dashboard-admin \
  --from-literal=DASHBOARD_ADMIN_EMAIL=admin@example.com \
  --from-literal=DASHBOARD_ADMIN_PASSWORD=<password-with-at-least-9-characters> \
  -n $namespace

# Dashboard JWT signing key.
kubectl create secret generic $name-dashboard-jwt \
  --from-literal=jwt-secret=$(openssl rand -hex 32) \
  -n $namespace

# Dashboard management token (64 lowercase hexadecimal characters).
kubectl create secret generic $name-dashboard-management \
  --from-literal=token=$(openssl rand -hex 32) \
  -n $namespace
```

The deploy commands in this guide pass these Secrets with:

```bash
  --set "semantic-router.dashboard.envFrom[0].secretRef.name=$name-dashboard-admin" \
  --set "semantic-router.dashboard.jwtSecret.existingSecret=$name-dashboard-jwt" \
  --set "semantic-router.dashboard.managementApi.existingSecret=$name-dashboard-management" \
```

## Deployment

> **Note: scaled-down default.** The default deployment creates no ServiceAccounts, so the router
> and dashboard pods run as the namespace's `default` ServiceAccount. The dashboard can then not
> read the router ConfigMap, and the pages that read or save the router configuration (Recipes,
> Decisions, Signals, Projects, Topology and the Config Editor) show an error. Routing, the
> Playground and the metrics are not affected. To enable those pages, see
> [Enabling RBAC](#enabling-rbac) and [Advanced Deployment](#advanced-deployment). The dashboard
> is also read-only by default: see [Enabling Dashboard Saving](#enabling-dashboard-saving).

### Deploy

```bash
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-vllm-semantic-router \
  --set "semantic-router.dashboard.envFrom[0].secretRef.name=$name-dashboard-admin" \
  --set "semantic-router.dashboard.jwtSecret.existingSecret=$name-dashboard-jwt" \
  --set "semantic-router.dashboard.managementApi.existingSecret=$name-dashboard-management" \
  -n $namespace | kubectl apply -n $namespace -f -
```

### Prompting the Router

Clients call the router Service on port 8899. To try it from your workstation:

```bash
kubectl port-forward svc/$name-semantic-router 8899:8899 -n $namespace
```

In another terminal, list the models the router serves, then send a chat completion. The model
`vllm-sr/auto` is the router's default entrypoint: the router picks the tier by its routing policy.

```bash
curl http://localhost:8899/v1/models

curl -i http://localhost:8899/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"model": "vllm-sr/auto", "messages": [{"role": "user", "content": "Hello!"}]}'
```

The `X-Vsr-Selected-Decision` and `X-Vsr-Selected-Model` response headers name the routing
decision and the model the router selected.

### Testing the Routing Decisions

The following prompts exercise each part of the default routing policy. Send each one to
`vllm-sr/auto` and check the `X-Vsr-Selected-Decision` and `X-Vsr-Selected-Model` headers
against the expected values.

| Prompt | Expected decision | Expected model |
|---|---|---|
| "What is the difference between a contract and a tort?" | `knowledge` | Gemma 4 26B A4B IT (`medium`) |
| "What does the print function do in Python?" | `knowledge` (easy computer science) | Gemma 4 26B A4B IT (`medium`) |
| "Design the architecture for a tic-tac-toe game that handles 1,000 requests per second. Describe the main components, the data flow, how you would store game state and match players, and the trade-offs you would make." | `large-tier` | GPT-OSS 120B (`large`) |
| "Tell me a joke about cats." | `catch-all` | Gemma 4 12B IT (`general`) |
| "How is the weather in Paris in March?" | `catch-all` | Gemma 4 12B IT (`general`) |

You can also send these prompts from the dashboard (see [Opening the Dashboard](#opening-the-dashboard)): open
**Playground**, select `vllm-sr/auto` and send a prompt. The **Routing trace** panel shows the matched signals, the
selected decision and recipe, and the selected model. The Playground works in the default deployment.

Or send a prompt with `curl`, replacing the message text:

```bash
curl -si http://localhost:8899/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"model": "vllm-sr/auto", "messages": [{"role": "user", "content": "What is the difference between a contract and a tort?"}]}' \
  | grep -i '^x-vsr-selected'
```

If a prompt lands on a different decision, look at the router logs for the complexity and domain
signals it produced. A prompt that sounds simple may be rated easy and routed to `knowledge`, and
a prompt in a named subject area may be classified into that subject instead of falling through to `catch-all`.

## Advanced Deployment

This command enables the features below. Each row lists the prerequisite for that feature.

| Enables | Prerequisite |
|---|---|
| The router and dashboard ServiceAccounts, and the RBAC objects that let the dashboard read the routing configuration. | Permission to create `ServiceAccount`, `Role` and `RoleBinding` in `$namespace`, and `ClusterRole` and `ClusterRoleBinding` in the cluster. See [Enabling RBAC](#enabling-rbac) for the checks. |
| An HTTPRoute for the dashboard and one for the router API. | Envoy Gateway installed, which implements the shared `https` Gateway. See [Through an HTTPRoute](#through-an-httproute) for the Gateway requirements. |

```bash
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-vllm-semantic-router \
  --set semantic-router.serviceAccount.create=true \
  --set semantic-router.rbac.create=true \
  --set http_route.enabled=true \
  --set http_route.api.enabled=true \
  --set "semantic-router.dashboard.envFrom[0].secretRef.name=$name-dashboard-admin" \
  --set "semantic-router.dashboard.jwtSecret.existingSecret=$name-dashboard-jwt" \
  --set "semantic-router.dashboard.managementApi.existingSecret=$name-dashboard-management" \
  -n $namespace | kubectl apply -n $namespace -f -
```

Then get the URLs as described in [Through an HTTPRoute](#through-an-httproute).

## Opening the Dashboard

The dashboard is reached with port-forwarding or through an HTTPRoute.

### Through Port Forwarding

Forward the dashboard Service to your workstation:

```bash
kubectl port-forward svc/$name-semantic-router-dashboard 8700:8700 \
  -n $namespace
```

Open <http://localhost:8700> and sign in with the email address and password from the
`dashboard-admin` Secret.

### Through an HTTPRoute

The chart can attach HTTPRoutes to an existing Gateway. The dashboard and the router
API have separate routes, each on its own hostname, and you enable them independently:

| Value | Hostname | Destination |
|---|---|---|
| `http_route.enabled` | `aimsb-vllm-semantic-router-<name>.<domain>` | Dashboard UI |
| `http_route.api.enabled` | `aimsb-vllm-semantic-router-<name>-api.<domain>` | The router Service |

**Prerequisites:**

- Envoy Gateway, with the Gateway API CRDs, and a Gateway named `https` in the `envoy-gateway-system`
  namespace that Envoy Gateway implements. Set `http_route.gateway.name` and
  `http_route.gateway.namespace` if yours differs.
- The Gateway must allow routes from the namespace of the blueprint, and have a listener whose
  hostname covers both hostnames, for example a listener named `https` with the wildcard hostname
  `*.example.com`.

**Enabling the HTTPRoutes:**

Add `--set http_route.enabled=true`, `--set http_route.api.enabled=true`, or both to the deploy
command. For example:

```bash
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-vllm-semantic-router \
  --set "semantic-router.dashboard.envFrom[0].secretRef.name=$name-dashboard-admin" \
  --set "semantic-router.dashboard.jwtSecret.existingSecret=$name-dashboard-jwt" \
  --set "semantic-router.dashboard.managementApi.existingSecret=$name-dashboard-management" \
  --set http_route.enabled=true \
  --set http_route.api.enabled=true \
  -n $namespace | kubectl apply -n $namespace -f -
```

**Obtaining the URLs:**

Use this command to read the domain from the `https` listener of the Gateway, assuming a wildcard
hostname such as `*.example.com`. Change `gateway`, `gateway_namespace` and `listener` if yours
differ:

```bash
gateway=https
gateway_namespace=envoy-gateway-system
listener=https

export domain=$(kubectl get gateway "$gateway" -n "$gateway_namespace" \
  -o jsonpath="{.spec.listeners[?(@.name==\"$listener\")].hostname}" | sed 's/^\*//')

if [ -n "$domain" ]; then
  echo "Dashboard : https://aimsb-vllm-semantic-router-$name$domain/"
  echo "LLM API   : https://aimsb-vllm-semantic-router-$name-api$domain/v1/"
else
  echo "No hostname found on listener $listener of Gateway $gateway_namespace/$gateway" >&2
fi
```

Open the dashboard URL and sign in with the email address and password from the `dashboard-admin`
Secret.

Send LLM requests to the API URL, e.g.:

```bash
curl -s https://aimsb-vllm-semantic-router-$name-api$domain/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"model": "vllm-sr/auto", "messages": [{"role": "user", "content": "Hello!"}]}'
```

## Clean Up

When you are finished, remove the deployed resources. Pass the same values and options you deployed with,
for example `-f values-live-config.yaml` or the RBAC settings, so that every rendered object is deleted:

```bash
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-vllm-semantic-router \
  --set "semantic-router.dashboard.envFrom[0].secretRef.name=$name-dashboard-admin" \
  --set "semantic-router.dashboard.jwtSecret.existingSecret=$name-dashboard-jwt" \
  --set "semantic-router.dashboard.managementApi.existingSecret=$name-dashboard-management" \
  ... \
  -n $namespace | kubectl delete -n $namespace -f -

kubectl delete secret $name-dashboard-admin $name-dashboard-jwt $name-dashboard-management -n $namespace
```

## Appendix: Configuration

### Storage

The blueprint use the [StorageClass](https://kubernetes.io/docs/concepts/storage/storage-classes/)
named `mlstorage`. Confirm that class exists before deploying, or override it. The router models
volume and the dashboard volume leave the class empty, so they use whichever StorageClass the
cluster marks as default.

| Volume | Size | Setting | Class |
|---|---|---|---|
| General model weights | 64Gi | `general.storage.ephemeral.storageClassName` | `mlstorage` |
| Medium model weights | 128Gi | `medium.storage.ephemeral.storageClassName` | `mlstorage` |
| Large model weights | 256Gi | `large.storage.ephemeral.storageClassName` | `mlstorage` |
| Router models | 30Gi | `semantic-router.persistence.storageClassName` | cluster default |
| Dashboard data | 1Gi | `semantic-router.dashboard.persistence.storageClassName` | cluster default |

A tier set to `existingService` creates no model volume. The router and dashboard volumes are
`ReadWriteOnce`.

To use a class named `fast-storage` for all of them, add this to the deploy command:

```bash
storage_class="fast-storage"

helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-vllm-semantic-router \
  --set general.storage.ephemeral.storageClassName=$storage_class \
  --set medium.storage.ephemeral.storageClassName=$storage_class \
  --set large.storage.ephemeral.storageClassName=$storage_class \
  --set semantic-router.persistence.storageClassName=$storage_class \
  --set semantic-router.dashboard.persistence.storageClassName=$storage_class \
  ... \
  -n $namespace | kubectl apply -n $namespace -f -
```

For the router and dashboard volumes, set the value to `"-"` to render an empty `storageClassName`.

### Enabling RBAC

Two switches create these objects. `semantic-router.rbac.create` creates the `Role`, `RoleBinding`,
`ClusterRole` and `ClusterRoleBinding`, and `semantic-router.serviceAccount.create` creates a
`ServiceAccount` for the router and one for the dashboard. The upstream chart defaults both to
`true`; this blueprint sets both to `false`:

| Resource | Scope | Purpose |
|---|---|---|
| `ServiceAccount` (router and dashboard) | namespace | the identity the RBAC objects below are bound to |
| `Role`, `RoleBinding` | namespace | let the router and dashboard read and save the router ConfigMap and its provider-keys Secret (those two objects only) |
| `ClusterRole`, `ClusterRoleBinding` | cluster | permissions for the upstream chart's `IntelligentPool` and `IntelligentRoute` custom resources, which this blueprint does not use |

Without these objects the dashboard cannot read the router ConfigMap, so the pages that read or
save the router configuration (Recipes, Decisions, Signals, Projects, Topology and the Config
Editor) show an error. Routing, the Playground and the metrics still work. To change the routing
without them, change the values
([Changing the Default Routing Policy](#changing-the-default-routing-policy)) and deploy again.

`semantic-router.rbac.create=true` needs `semantic-router.serviceAccount.create=true`: the chart
refuses to render otherwise.

```bash
kubectl auth can-i create serviceaccounts -n $namespace
kubectl auth can-i create roles -n $namespace
kubectl auth can-i create rolebindings -n $namespace
kubectl auth can-i create clusterroles
kubectl auth can-i create clusterrolebindings

helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-vllm-semantic-router \
  --set semantic-router.serviceAccount.create=true \
  --set semantic-router.rbac.create=true \
  ... \
  -n $namespace | kubectl apply -n $namespace -f -
```

### Enabling Dashboard Saving

By default the dashboard is read-only (`semantic-router.dashboard.readonly=true`). Allowing it to
save is not enough for a change to take effect: the router reads its configuration from a ConfigMap
`subPath` mount that Kubernetes never refreshes, and the dashboard refuses further saves until its
own copy is current. This demo blueprint allows for saving in two ways:

- **Option 1:** roll out the router and the dashboard after every save.
- **Option 2:** deploy a sync pod that keeps the router's configuration file current, so a save
  needs no rollout.

#### Option 1: roll out after each save

Setting `semantic-router.dashboard.readonly=false` together with
`semantic-router.serviceAccount.create=true` and `semantic-router.rbac.create=true`. Roll out the router and the dashboard to apply it, and wait for both to finish:

```bash
kubectl rollout restart deployment/$name-semantic-router -n $namespace
kubectl rollout restart deployment/$name-semantic-router-dashboard -n $namespace
kubectl rollout status deployment/$name-semantic-router -n $namespace
kubectl rollout status deployment/$name-semantic-router-dashboard -n $namespace
```

#### Option 2: live config sync

> This is for demonstration purposes only.

To make a save reach the router without a rollout, deploy with an extra values file that does two
things together:

- **Allows saving:** sets `semantic-router.dashboard.readonly=false` and creates the
  ServiceAccounts and RBAC objects the dashboard needs.
- **Adds live config sync:** deploys a small `config-sync` pod that copies the router ConfigMap
  to a file on the router's models volume. The router watches that file and reloads within
  seconds of a save, with no rollout. The same pod keeps the dashboard in step, so you can save
  again and again without restarting anything by hand.

**Prerequisites:**

- The [general prerequisites](#general-prerequisites), and the [RBAC permissions](#enabling-rbac).
- The chart creates a `ServiceAccount`, `Role` and `RoleBinding` for the sync pod in `$namespace`. They grant access to one ConfigMap and one Deployment only.
- Persistent storage for the router's models volume (`semantic-router.persistence.enabled`,
  `true` by default), from the cluster's default StorageClass or the one you set. See
  [Storage](#storage). The volume is
  `ReadWriteOnce`, so the sync pod always runs on the router's node, and by default the dashboard
  does too (see the modes below). That node needs room for them.
- Keep credentials out of the router configuration: the sync copies the ConfigMap content to the
  models volume. Put keys in Secrets and refer to them by name.

**1. Get the values file.**

Copy
[`values-live-config.yaml`](https://github.com/amd-enterprise-ai/solution-blueprints/blob/main/solution-blueprints/vllm-semantic-router/values-live-config.yaml)
from the GitHub repository into your working directory, or create it with this command:

```bash
cat > values-live-config.yaml <<'EOF'
configSync:
  enabled: true
  # mount: saves reach the dashboard without restarting it. restart: see the table below.
  dashboardMode: mount

semantic-router:
  serviceAccount:
    create: true
  rbac:
    create: true
  args:
    - "--secure=false"
    # The config-sync pod keeps this file equal to the router ConfigMap. The router watches it
    # and reloads on change.
    - "--config=/app/models/config-live/config.yaml"
  extraEnv:
    - name: VLLM_SR_CONFIG_BASE_DIR
      value: /app/config
  dashboard:
    readonly: false
EOF
```

**2. Deploy with it.**

Add `-f values-live-config.yaml` to the deploy command. For
example:

```bash
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-vllm-semantic-router \
  -f values-live-config.yaml \
  --set "semantic-router.dashboard.envFrom[0].secretRef.name=$name-dashboard-admin" \
  --set "semantic-router.dashboard.jwtSecret.existingSecret=$name-dashboard-jwt" \
  --set "semantic-router.dashboard.managementApi.existingSecret=$name-dashboard-management" \
  -n $namespace | kubectl apply -n $namespace -f -
```

**3. Check it.**

Open the dashboard again (restart a
running port-forward), save a change, and read the sync log:

```bash
kubectl logs deployment/aimsb-vllm-semantic-router-$name-config-sync -n $namespace
```

The log shows a `patched dashboard` line after the first sync, and a `synced ... (changed)` line
after each save.

**How the dashboard is kept in step.** Set `configSync.dashboardMode` to one of:

| Mode | What happens on a save | Trade-offs |
|---|---|---|
| `mount` (default in the values file) | No restart. The sync pod patches the dashboard Deployment once so it reads the synced file from the models volume. | The dashboard must run on the router's node, and the patch lives outside Helm. A deploy that reverts it is patched again within about 20 seconds, and a GitOps tool that reverts it will fight the sync pod. |
| `restart` | The sync pod restarts the dashboard Deployment about 5 seconds after the last save, so the dashboard reloads its ConfigMap. The UI is unavailable for about 10 to 15 seconds, and a running port-forward breaks. | Nothing on the dashboard Deployment changes except a restart annotation, and it has no node constraint. |

Both dashboard modes need permission for the sync pod to patch the dashboard Deployment (the `Role` is
limited to that one Deployment). With the dashboard disabled
(`semantic-router.dashboard.enabled=false`), the sync only keeps the router's file current.

**Limitations.**

- **Replacing the router pod.** The models volume is `ReadWriteOnce`, so the sync pod (and the
  dashboard in `mount` mode) keeps it attached to its node. If the router pod is replaced (a
  delete, an eviction, a `rollout restart` or an upgrade) and lands on another node, it can get
  stuck on a `Multi-Attach` error. Scale the sync pod to 0 first, replace the router, then scale
  it back to 1. In `mount` mode, scale the dashboard Deployment to 0 and back as well. A
  `ReadWriteMany` StorageClass (`semantic-router.persistence.accessMode=ReadWriteMany`) avoids this.
- **`tools_db.json`.** The router reads it from a `subPath` mount that Kubernetes never
  refreshes. If your configuration uses a tools catalog (`tools_db_path`), a change to
  `tools_db.json` reaches the router only after a restart.

### Using External (Existing) AIM Services

A tier whose `existingService` is set is not deployed. Each tier is independent, so you can
replace one, two or all three. The router calls the endpoint itself.

`existingService` is a host, with an optional port, or an `http://` or `https://` URL whose path
is empty or `/v1`. A name with no port uses port 80, and a bare Service name only resolves in the
same namespace. Use `<service>.<namespace>.svc.cluster.local:<port>` to reach another namespace.
Any other path is left in the hostname.

Set `semantic-router._tierModelIds.<tier>` to the model name the service reports on `/v1/models`
when it differs from the default (`google/gemma-4-12B-it` for `general`,
`google/gemma-4-26B-A4B-it` for `medium` and `openai/gpt-oss-120b` for `large`).
The medium tier turns thinking on with `chat_template_kwargs.enable_thinking`, set in
`semantic-router._tierReasoning.medium`. Replace that block when the medium model uses a
different control. If the model has no such control, set the block to `null` so the tier stays a
pass-through model: `--set semantic-router._tierReasoning.medium=null`. Omitting the key does not
work, because Helm merges your values with the chart defaults and keeps the default block. Helm
prints a `coalesce.go` warning for the `null`; it is harmless.

The router connects to the endpoints itself, so also set
`semantic-router._tierEndpoints.<tier>` to the same string as `<tier>.existingService`. The chart
compares the two as written and refuses to render when they differ, including when one has a
scheme or a `/v1` suffix and the other does not.

```bash
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-vllm-semantic-router \
  --set general.existingService=my-general-aim.my-namespace.svc:8000 \
  --set semantic-router._tierEndpoints.general=my-general-aim.my-namespace.svc:8000 \
  --set semantic-router._tierModelIds.general=<model-name> \
  --set medium.existingService=my-medium-aim.my-namespace.svc:8000 \
  --set semantic-router._tierEndpoints.medium=my-medium-aim.my-namespace.svc:8000 \
  --set semantic-router._tierModelIds.medium=<model-name> \
  --set large.existingService=my-large-aim.my-namespace.svc:8000 \
  --set semantic-router._tierEndpoints.large=my-large-aim.my-namespace.svc:8000 \
  --set semantic-router._tierModelIds.large=<model-name> \
  ... \
  -n $namespace | kubectl apply -n $namespace -f -
```

If the medium model does not use `enable_thinking`, add this line to the command, before the `...` line:

```bash
  --set semantic-router._tierReasoning.medium=null \
```

### Changing the Default Routing Policy

Edit `semantic-router.config.recipes[0].decisions` in a values override file. The decision with
the highest `priority` wins when several match. Helm replaces lists instead of merging them, so
an override of `recipes` replaces the whole default recipe.

Example, `routing.yaml`: send all requests to the large tier:

```yaml
semantic-router:
  config:
    recipes:
      - name: default
        signals:
          domains: []
          complexity: []
          jailbreak: []
          pii: []
        decisions:
          - name: catch-all
            description: "Route everything to the large model."
            priority: 100
            modelRefs:
              - model: large
                use_reasoning: false
            algorithm:
              type: static
```

Add `-f routing.yaml` to the deploy command.

### Re-deploying Without Wiping Dashboard Edits

This applies when [RBAC is enabled](#enabling-rbac).

| You want to | Do this |
|---|---|
| Apply a saved dashboard edit, with no other change | `kubectl rollout restart deployment/$name-semantic-router deployment/$name-semantic-router-dashboard -n $namespace` |
| Redeploy a new chart or values and keep dashboard edits | Deploy with `--is-upgrade --dry-run=server` (below) |

Redeploy with `--is-upgrade` and a server-side dry run, so that Helm reads the live ConfigMap:

```bash
helm template --is-upgrade --dry-run=server $name \
  oci://registry-1.docker.io/amdenterpriseai/aimsb-vllm-semantic-router \
  ... \
  -n $namespace | kubectl apply -n $namespace -f -
```

Without these flags, every deploy resets the router config to your values and drops dashboard edits.

## Troubleshooting

### Nobody Can Sign In to the Dashboard

The dashboard creates its admin account from the `DASHBOARD_ADMIN_EMAIL` and
`DASHBOARD_ADMIN_PASSWORD` variables. Without them, and with `semantic-router.dashboard.allowOpenBootstrap`
at its default `false`, no admin can be created. Pass the admin Secret as in the
[general prerequisites](#general-prerequisites). Setting `allowOpenBootstrap=true` instead lets
the first visitor of the dashboard create the admin account.

### Users Must Sign In Again After a Dashboard Restart

Without a JWT signing Secret the dashboard generates a new signing key on every start. Create the
`$name-dashboard-jwt` Secret and pass it as in the [general prerequisites](#general-prerequisites).

### The Dashboard Sends Users Back to the Sign-In Page After a Deploy

Without a management Secret of your own, every `helm template` generates a new token, and the
router and the dashboard can hold different tokens. Create the `$name-dashboard-management` Secret
and pass it as in the [general prerequisites](#general-prerequisites), then deploy again.

### The Chart Refuses to Render

The chart validates its values before rendering. The error message names the setting. Common
causes:

- `semantic-router.gateway.mode` set to anything other than `standalone`: this blueprint supports
  standalone mode only; extproc mode is available in the official
  [vLLM Semantic Router](https://github.com/vllm-project/semantic-router).
- `TARGET_ENVOY_URL` in `semantic-router.dashboard.extraEnv`: remove it.
- A listener on a port below 1024.
- A tier's `existingService` and `semantic-router._tierEndpoints.<tier>` that are not the same
  string, including one set without the other: see
  [Using External (Existing) AIM Services](#using-external-existing-aim-services).
- `http_route.gateway.name` empty while an HTTPRoute is enabled: see
  [Through an HTTPRoute](#through-an-httproute).
- `semantic-router.rbac.create=true` without `semantic-router.serviceAccount.create=true`: see
  [Enabling RBAC](#enabling-rbac).
- Live config sync (`configSync.enabled`) without `semantic-router.rbac.create=true`, with
  `semantic-router.dashboard.readonly=true`, with `semantic-router.persistence.enabled=false`, or
  with a `configSync.dashboardMode` other than `restart` or `mount`: see
  [Enabling Dashboard Saving](#enabling-dashboard-saving).
- `--config=/app/models/config-live/config.yaml` in `semantic-router.args` without
  `configSync.enabled=true`, or `configSync.enabled=true` without that argument. Deploy with
  `-f values-live-config.yaml` to set both.
- A release name of `release-name`, the Helm default: pass a release name.
- A release name that does not start with a letter.

### The Dashboard Does Not Save Changes

The dashboard is read-only by default. Follow [Enabling Dashboard Saving](#enabling-dashboard-saving).

### A Deploy Failed Partway

Delete the resources that were created with the deploy command, using `kubectl delete`, then deploy again.

### The Router Restarts a Couple of Times on First Start With Live Config Sync

With `-f values-live-config.yaml`, the router can restart a couple of times on first start while it waits for the config-sync pod to write its configuration file; this is expected and it recovers on its own.

### The Router Downloads Models From Hugging Face on First Start

On first start the router downloads its classifier model (about 5.7 GB, `vllm-sr/vela3-fast`) and tokenizers from huggingface.co, so the router pod needs outbound access to it.
