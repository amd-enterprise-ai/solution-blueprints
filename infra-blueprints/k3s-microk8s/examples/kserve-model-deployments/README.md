<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# KServe Model Deployments

Direct KServe deployments for AMD AIM models on K3S. Use these when you need full control over the deployment spec. For simpler deployments, use [AIM Engine](../aim-engine-model-deployments/) instead.

> **Full Documentation:** See the [K3S Integration and Validation Guide](../../docs/K3S_MICROK8S_INTEGRATION_AND_VALIDATION_GUIDE.md) for complete setup instructions, configuration options, and troubleshooting.

## Available Models

All files use the public AMD Enterprise AI images (`docker.io/amdenterpriseai/*`), so no registry credentials are needed. They are the same models as in [AIM Engine](../aim-engine-model-deployments/).

| File | Model | Size |
|------|-------|------|
| `google-gemma-3-27b.yaml` | Google Gemma 3 27B IT | 27B |
| `mistral-small-3-2-24b.yaml` | Mistral Small 3.2 24B | 24B |
| `meta-llama-3-3-70b.yaml` | Meta Llama 3.3 70B (gated, needs `hf-token`) | 70B |
| `openai-gpt-oss-20b.yaml` | OpenAI GPT-OSS 20B | 20B |
| `openai-gpt-oss-120b.yaml` | OpenAI GPT-OSS 120B | 120B |

Each manifest wraps its `ServingRuntime` and `InferenceService` in a single Kubernetes `List`, so it stays one YAML document (the repository's `check-yaml` hook allows only one document per file). `kubectl apply -f` and `kubectl delete -f` handle the items as separate resources.

## Quick Start

```bash
# 1. Create the shared model cache PVC (all models mount it; deploy-models.sh does this for you)
kubectl apply -f model-cache-pvc.yaml

# 2. Create HuggingFace token (required for gated models like Llama)
kubectl create secret generic hf-token -n blueprints --from-literal=token=<your-token>

# 3. Deploy a model
kubectl apply -f openai-gpt-oss-20b.yaml

# 4. Monitor
kubectl get inferenceservice -n blueprints -w

# 5. Test (add "<node-ip> <isvc-name>-blueprints.local" to /etc/hosts, or pass a Host header)
curl http://openai-gpt-oss-20b-blueprints.local/v1/models
```

## KServe vs AIM Engine

| Feature | KServe Direct | AIM Engine |
|---------|---------------|------------|
| **GPU allocation** | Manual | Automatic |
| **Model caching** | Manual PVC | Managed |
| **Configuration** | Full control | Simplified |
| **Profile selection** | Manual (AIM_PROFILE_ID) | Automatic |

## More Information

- **Deployment methods:** [Section 6 - Configure AI Workloads](../../docs/K3S_MICROK8S_INTEGRATION_AND_VALIDATION_GUIDE.md#6-configure-ai-workloads-for-model-deployment)
- **Troubleshooting:** [Appendix A](../../docs/K3S_MICROK8S_INTEGRATION_AND_VALIDATION_GUIDE.md#a-troubleshooting)
- **AIM Engine deployments:** [../aim-engine-model-deployments/](../aim-engine-model-deployments/)
