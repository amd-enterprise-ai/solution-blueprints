<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->


# Telecom Assistant Blueprint

The Telecom Assistant is a real-time AI-powered voice support system designed for telecom customer
service. When a user speaks, their voice is streamed via LiveKit to the VoiceAgent, which
transcribes it using the STT model and forwards the resulting text to the LLM. Before generating a
response, the LLM enriches its context by retrieving relevant information from ChromaDB using
semantic embeddings, querying customer-specific data such as billing and account details through the
BSSGateway, and handling technical support and troubleshooting scenarios to assist users in
resolving service-related issues. The system can also accept user-submitted photos and videos,
analyze the provided media, and use the results to guide troubleshooting, diagnose problems, and
recommend appropriate resolution steps. The generated response is then converted back to speech by
the TTS model and streamed to the user in real time. If the conversation results in a support
request, it is automatically registered in LibreDesk. Redis is used for fast session management and
state persistence, as well as caching user media files during active conversations and storing agent
evaluation data for performance monitoring and quality assessment.

## Quick start (Helm)

### Prerequisites
- Run `./install-prerequisites.sh` to install the **STUNner Operator** (requires `cluster-admin` privileges or rights to create `ClusterRole`, `ClusterRoleBinding`, and CRDs). This is needed once per cluster.

Media traffic from the browser to LiveKit is routed through **STUNner**.

### Required: create credentials Secret

Before deploying, create a Kubernetes Secret named `telecom-credentials` in your namespace.

```bash
kubectl create secret generic telecom-credentials \
  --namespace "$namespace" \
  --from-literal=livekit-api-key="$LIVEKIT_API_KEY" \
  --from-literal=livekit-api-secret="$LIVEKIT_API_SECRET" \
  --from-literal=keys.yaml="${LIVEKIT_API_KEY}: ${LIVEKIT_API_SECRET}" \
  --from-literal=libredesk-token="$LIBREDESK_TOKEN"
```

### Required LiveKit WebSocket URL

- Set `mainServices.frontend.env.LIVEKIT_URL` to an externally reachable LiveKit WebSocket URL used by the browser to connect to LiveKit via your Gateway.
- If this value is empty, chart rendering fails.
- The agent service can still use in-cluster LiveKit automatically when `mainServices.agent.env.LIVEKIT_URL` is left empty.

More details on how to derive this URL in a Gateway/HTTPRoute setup are available in `docs/DEPLOYMENT.md` under the **LiveKit WebSocket URL** section.


```bash
cd solution-blueprints/telecom-assistant
helm dependency build

name="my-deployment"
namespace="my-namespace"
frontend_livekit_ws_url="wss://livekit-aimsb-telecom-assistant-${name}$(kubectl get gtw https -n envoy-gateway-system -o jsonpath='{.spec.listeners[?(@.name=="https")].hostname}' | tr -d '*')"

helm template $name . \
  --set "mainServices.frontend.env.LIVEKIT_URL=$frontend_livekit_ws_url" \
  --namespace $namespace \
  | kubectl apply -f - -n $namespace
```

- By default, LLM, STT and TTS are provided by the `llm`, `vlm`, `stt` and `tts` dependencies.
- With **STUNner** integration, media traffic from the browser is routed through the STUNner Gateway. Direct exposure of LiveKit UDP media ports (`50000-60000`) on worker nodes is usually **not required**.
- LiveKit signaling uses NodePort by default; set `livekit.exposure.mode=httpRoute` to publish it through a Gateway.
- Ports/env are in `values.yaml`.
- Credentials (LiveKit keys, LibreDesk token) are loaded from the `telecom-credentials` Kubernetes Secret.

## List of deployable services

| Service         | Description                                                                                                          |
|-----------------|----------------------------------------------------------------------------------------------------------------------|
| **STUNner**     | Kubernetes-native WebRTC media gateway (STUN/TURN) that routes browser media traffic to LiveKit                      |
| BSSGateway      | Handles integration with the BSS (Business Support System), enabling access to customer data and billing information |
| VoiceAgent      | Core service that orchestrates the conversation flow between the user, LLM, STT, and TTS models                      |
| Frontend        | Web-based user interface for interacting with the assistant                                                          |
| Redis           | In-memory data store used for caching and session management                                                         |
| LiveKit         | Real-time audio/video transport layer for streaming voice between the user and the agent (media routed via STUNner)  |
| ChromaDB        | Vector database used for storing and retrieving embeddings for context-aware responses                               |
| Postgres        | Relational database for Libredesk                                                                                    |
| LibreDesk       | Helpdesk integration for creating and managing customer support tickets                                              |
| STT Model       | Speech-to-Text model that transcribes user voice input into text                                                     |
| LLM Model       | Large Language Model responsible for generating responses based on user input and retrieved context                  |
| VLM Model       | Vision-Language Model used for analyzing user-submitted photos and videos during troubleshooting scenarios.          |
| TTS Model       | Text-to-Speech model that converts the LLM response into audio for the user                                          |
| Embedding Model | Generates vector embeddings from text for semantic search and retrieval in ChromaDB                                  |

## Docs and architecture

- Full docs: `docs/README.md`
- Deployment guide: `docs/DEPLOYMENT.md`
- Architecture diagram (light): `docs/architecture-diagram-light-scheme`
- Architecture diagram (dark): `docs/architecture-diagram-dark-scheme`

## Unit tests

The suites in `tests/` render this chart's templates and assert on the resulting manifests.
Nothing is deployed and no cluster is needed. They run with the
[helm-unittest](https://github.com/helm-unittest/helm-unittest) plugin:

```bash
helm plugin install https://github.com/helm-unittest/helm-unittest   # once
```

From a clone of this repository, vendor the subcharts first, since `charts/` is gitignored
and the suites assert on subchart templates:

```bash
helm dependency build
helm unittest .
```

The suites also ship inside the published chart, so you can run them against a release you
have pulled. The subcharts are already vendored in the package, so there is no dependency
build step here:

```bash
helm pull oci://registry-1.docker.io/amdenterpriseai/aimsb-telecom-assistant --untar
helm unittest ./aimsb-telecom-assistant
```

That is worth doing if you change `values.yaml` or a template for your own deployment: the
suites pin the service names and derived URLs the components use to reach each other, so
they will tell you if an override has broken one of those contracts.

## Terms of Use

AMD Solution Blueprints are released under the MIT License. Third-party software and materials are governed by their respective licenses.
