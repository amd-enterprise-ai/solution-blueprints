<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# vLLM Semantic Router

Deploy the vLLM Semantic Router. The router classifies every OpenAI-compatible request by domain, complexity and other signals, then dispatches it to the most suitable model tier. Three AMD Instinct Model (AIM) tiers - general, medium and large - are deployed by default; each can be replaced by any OpenAI-compatible endpoint. The dashboard provides model health, topology preview, routing metrics and an interactive Playground.

## Documentation

- [Overview and quick start](docs/README.md)
- [Deployment and configuration](docs/DEPLOYMENT.md)

## Chart Structure

- `Chart.yaml`: chart metadata, dependencies, and annotations
- `values.yaml`: default configuration
- `templates/`: rendered Kubernetes resources
- `docs/`: canonical user documentation

## Development

For blueprint development guidance, see the [Solution Blueprints development guide](../README.md).
